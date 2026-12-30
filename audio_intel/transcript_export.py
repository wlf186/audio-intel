"""Pure, offline transcript exports; never rewrite persistent task artifacts."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import html
import json
import math
import re
import unicodedata
from typing import Any, Literal

from pydantic import PrivateAttr, BaseModel, ConfigDict, Field, field_validator, model_validator

from .asr_speakers import display_id, speaker_identity, speaker_label
from .transcript import RESTORATION_REASONS, REVIEW_METHOD_LABELS
from .utils import timecode

MIME_TYPES = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "html": "text/html", "json": "application/json", "txt": "text/plain", "srt": "application/x-subrip", "vtt": "text/vtt"}


class Replacement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=8000, description="区分大小写的字面原词 / Case-sensitive literal source")
    target: str = Field(max_length=8000, description="替换词，可为空 / Replacement, may be empty")

    @field_validator("source")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Replacement source cannot be blank")
        return value


class TranscriptExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["html", "docx", "json", "txt", "srt", "vtt"] = "html"
    guide_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    guide_view: Literal["full", "overview"] | None = None
    organization: Literal["chronological", "topic"] = "chronological"
    merge_repeated_topics: bool | None = None
    text_version: Literal["original", "optimized", "comparison"] = "original"
    optimization_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    redact: bool = Field(True, description="缩写姓名、遮盖备注并替换正文 / Abbreviate names, mask notes and replace transcript keywords")
    _names: dict[str, str] = PrivateAttr(default_factory=dict)
    replacements: list[Replacement] = Field(default_factory=list, max_length=100)

    @field_validator("format", mode="before")
    @classmethod
    def retired_pdf(cls, value):
        if value == "pdf":
            raise ValueError("Use format=html, then print to PDF")
        return value

    @model_validator(mode="after")
    def unique(self):
        if bool(self.guide_id) != bool(self.guide_view) or (self.guide_id and (
                self.text_version != 'original' or self.organization != 'chronological' or self.format not in ('html', 'docx'))):
            raise ValueError('Guide exports require guide_id, guide_view and chronological HTML or Word')
        if self.text_version != 'original':
            if not self.optimization_id:
                raise ValueError('optimization_id is required for optimized exports')
            allowed = ('html', 'docx') if self.text_version == 'comparison' else ('html', 'docx', 'txt')
            if self.format not in allowed:
                raise ValueError('This format requires the original transcript')
        elif self.optimization_id and self.organization != 'topic':
            raise ValueError('optimization_id requires an optimized text_version')
        if self.organization == 'topic' and (self.format not in ('html', 'docx') or not self.optimization_id):
            raise ValueError('Topic organization requires HTML/Word and optimization_id')
        if len({rule.source for rule in self.replacements}) != len(self.replacements):
            raise ValueError("Duplicate replacement source")
        return self


def initials(name: str, fallback: str) -> str:
    from pypinyin import Style, lazy_pinyin
    from .person_order import _SURNAMES
    name = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", name))
    name = "".join(c for c in name if not unicodedata.combining(c))
    if re.fullmatch(r"Speaker[ _]\d+", name, re.IGNORECASE):
        return name
    parts = re.findall(r"[\u3400-\u9fff]|[^\W\d_]+", name, re.UNICODE)
    output = []
    compound = {"尉迟": "YC", "长孙": "ZS", "万俟": "MQ"}
    for surname, letters in compound.items():
        if name.startswith(surname):
            output.extend(letters)
            parts = parts[len(surname):]
            break
    for index, part in enumerate(parts):
        if len(part) == 1 and "\u3400" <= part <= "\u9fff":
            letter = _SURNAMES[part][0] if not output and index == 0 and part in _SURNAMES else lazy_pinyin(part, style=Style.FIRST_LETTER)[0]
        else:
            letter = part[0]
        if re.fullmatch(r"[A-Za-z]", letter):
            output.append(letter.upper())
    return "".join(output) or fallback


def mask_note(note: str | None) -> str | None:
    if not note:
        return None
    hidden = math.ceil(len(note) / 2)
    prefix = (len(note) - hidden) // 2
    return note[:prefix] + "*" * hidden + note[prefix + hidden:]


class LiteralReplacer:
    def __init__(self, rules: list[Replacement], names: dict[str, str] | None = None):
        self.targets = {rule.source: rule.target for rule in rules}
        alternatives = [(source, re.escape(source), None) for source in self.targets]
        latin_word = r"[A-Za-z0-9_\u00c0-\u02af\u0300-\u036f\u1e00-\u1eff]"
        for name, target in (names or {}).items():
            pattern = re.escape(name)
            if any("LATIN" in unicodedata.name(char, "") for char in name):
                pattern = rf"(?<!{latin_word})(?i:{pattern})(?!{latin_word})"
            alternatives.append((name, f"({pattern})", target))
        alternatives.sort(key=lambda entry: -len(entry[0]))
        self.name_targets = [target for _, _, target in alternatives if target is not None]
        self.pattern = re.compile("|".join(pattern for _, pattern, _ in alternatives)) if alternatives else None

    def replacement(self, match: re.Match) -> str:
        if match.lastindex:
            return self.name_targets[match.lastindex - 1]
        return self.targets[match.group()]

    def text(self, text: str) -> str:
        return self.pattern.sub(self.replacement, text) if self.pattern else text

    def words(self, words: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
        clean = [{key: word[key] for key in ("text", "start", "end", "speaker") if key in word} for word in words]
        if not clean or not self.pattern:
            return clean
        positions = []
        cursor = 0
        for word in clean:
            value = str(word.get("text", ""))
            start = text.find(value, cursor) if value else cursor
            if start < 0:
                # Historical aligners may omit spaces from their token text.
                text = "".join(str(item.get("text", "")) for item in clean)
                positions = []
                cursor = 0
                for item in clean:
                    end = cursor + len(str(item.get("text", "")))
                    positions.append((cursor, end))
                    cursor = end
                break
            end = start + len(value)
            positions.append((start, end))
            cursor = end
        spans = []
        word_index = 0
        for match in self.pattern.finditer(text):
            while word_index < len(positions) and positions[word_index][1] <= match.start():
                word_index += 1
            if word_index == len(positions) or positions[word_index][0] >= match.end():
                continue
            first = word_index
            while word_index + 1 < len(positions) and positions[word_index + 1][0] < match.end():
                word_index += 1
            if spans and first == spans[-1][1]:
                spans[-1][2].append(match)
                spans[-1] = (spans[-1][0], word_index, spans[-1][2])
            else:
                spans.append((first, word_index, [match]))
        output, cursor = [], 0
        for first, last, matches in spans:
            output.extend(clean[cursor:first])
            item = dict(clean[first])
            offset = positions[first][0]
            parts = []
            for match in matches:
                parts.extend((text[offset:match.start()], self.replacement(match)))
                offset = match.end()
            parts.append(text[offset:positions[last][1]])
            item["text"] = "".join(parts)
            item["end"] = clean[last].get("end", item.get("end"))
            output.append(item)
            cursor = last + 1
        output.extend(clean[cursor:])
        return output


def export_result(result: dict[str, Any], policy: TranscriptExportRequest) -> dict[str, Any]:
    if not policy.redact:
        return deepcopy(result)
    replacer = LiteralReplacer(policy.replacements, policy._names)
    # Unknown historical metadata can contain source text, identities or file paths.
    safe_fields = ("_optimized", "text_version", "optimization_policy", "review_notice", "language", "duration", "timestamp_precision", "diarization_mode", "model", "model_name", "model_revision", "compute_device", "compute_device_name", "precision", "quantized")
    exported = {key: deepcopy(result[key]) for key in safe_fields if key in result}
    if result.get('reading_outline'):
        outline = deepcopy(result['reading_outline'])
        for item in [*outline['groups'], *outline.get('merged_groups', []), *outline['items']]:
            for key in ('title', 'summary'):
                if key in item: item[key] = replacer.text(item[key])
        exported['reading_outline'] = outline
    if result.get('topics'):
        exported['topics'] = [{**topic, 'title': replacer.text(topic['title']), 'summary': replacer.text(topic['summary'])} for topic in result['topics']]
    if result.get('optimization_packet_version') == 1:
        exported['optimization_packet_version'] = 1
    identities = list(result.get("speakers", []))
    known = {speaker["id"] for speaker in identities}
    for segment in result.get("segments", []):
        identifier = segment.get("speaker", "Speaker_0")
        if identifier is not None and identifier not in known:
            identities.append({"id": identifier, "name": segment.get("speaker_label") or identifier})
            known.add(identifier)
    # Use export-local IDs so a person spanning clusters remains one identity
    # without exposing the library identifier or changing the task snapshot.
    local_ids: dict[str, str] = {}
    for segment in result.get("segments", []):
        match = segment.get("voiceprint_match")
        if not match or not match.get("person_id"):
            continue
        key = display_id(segment)
        if key not in local_ids:
            identifier = f"Matched_{len(local_ids)}"
            while identifier in known:
                identifier += "_"
            known.add(identifier)
            local_ids[key] = identifier
            identities.append(dict(id=identifier, name=match["name"], note=match.get("note")))

    def export_id(row):
        return local_ids.get(display_id(row), row.get("speaker")) if row.get("voiceprint_match") else row.get("speaker")

    names = [initials(speaker_identity(speaker)[0], f"S-{i + 1}") for i, speaker in enumerate(identities)]
    counts, numbers, labels, speakers = Counter(names), Counter(), {}, []
    for speaker, short in zip(identities, names):
        if counts[short] > 1:
            numbers[short] += 1
            name = f"{short}-{numbers[short]}"
        else:
            name = short
        note = mask_note(speaker_identity(speaker)[1])
        label = speaker_label(name, note)
        labels[speaker["id"]] = label
        speakers.append({"id": speaker["id"], "name": name, "note": note, "label": label})
    if result.get('chapter_directory') or result.get('guide_sections'):
        # Chapter prose can quote speaker labels inline across several turns.
        chapter_names = dict(policy._names)
        for segment in result.get('segments', []):
            match = segment.get('voiceprint_match')
            if match:
                for value in (segment.get('speaker_label'), match.get('name')):
                    if value:
                        chapter_names.setdefault(value, labels.get(export_id(segment), 'Speaker'))
        for speaker in identities:
            for name in (speaker.get('label'), speaker.get('name'), speaker_identity(speaker)[0]):
                if name:
                    chapter_names.setdefault(name, labels[speaker['id']])
        replacer = LiteralReplacer(policy.replacements, chapter_names)
        if result.get('guide_sections'):
            exported['guide_sections'] = [{'anchor': g['anchor'], 'method': g.get('method'), 'start': g['start'], 'level': g.get('level', 1), 'title': replacer.text(g['title']), 'summary': replacer.text(g['summary'])} for g in result['guide_sections']]
            exported['guide_view'] = result['guide_view']
    if result.get('chapter_directory'):
        exported['chapter_topics'] = [{**t, 'title': replacer.text(t['title'])} for t in result.get('chapter_topics', [])]
        exported['chapter_directory'] = [{**c, 'title': replacer.text(c['title'])} for c in result['chapter_directory']]
    segments = []
    for segment in result.get("segments", []):
        item = {key: deepcopy(segment[key]) for key in ("id", "start", "end", "speaker", "timestamp_precision") if key in segment}
        if segment.get("voiceprint_match"):
            item["speaker"] = export_id(segment)
        original = str(segment.get("text", ""))
        item.update(text=replacer.text(original), speaker_label=labels.get(item.get("speaker"), "Speaker"))
        if "original_text" in segment:
            item["original_text"] = replacer.text(segment["original_text"])
            if 'original_turns' in segment:
                item['original_turns'] = [dict(text=replacer.text(s['text']), speaker_label=labels.get(s.get('speaker'), 'Speaker'))
                                          for s in segment['original_turns']]
            if segment.get('review_status') == 'needs_review':
                item['review_status'] = 'needs_review'
        if segment.get('review_status') == 'needs_review':
            item['review_status'] = 'needs_review'
        if segment.get('review_note'):
            item['review_note'] = replacer.text(segment['review_note'])
        if segment.get('review_method') in REVIEW_METHOD_LABELS:
            item['review_method'] = segment['review_method']
            if segment.get('independent_model') is True:
                item['independent_model'] = True
            if segment.get('restoration_reason') in RESTORATION_REASONS:
                item['restoration_reason'] = segment['restoration_reason']
        if segment.get('group_summary'):
            summary = segment['group_summary']
            item['group_summary'] = {'state': summary['state'], 'sentences': [replacer.text(text) for text in summary.get('sentences', [])]}
            if summary.get('generation_method') in ('model', 'model_repair', 'model_keywords', 'source_excerpt'):
                item['group_summary']['generation_method'] = summary['generation_method']
            if summary.get('subgroups'):
                item['group_summary']['subgroups'] = [{
                    **{key: detail[key] for key in ('id', 'start', 'end', 'state')},
                    'sentences': [replacer.text(text) for text in detail.get('sentences', [])],
                    'generation_method': detail.get('generation_method')}
                    for detail in summary['subgroups']]
        for key in ('scene_ids', 'segment_ids', 'merged_source_count', 'generation_method', 'review_outcome', 'reading_block_id', 'omitted'):
            if key in segment:
                item[key] = deepcopy(segment[key])
        if 'sources' in segment:
            item['sources'] = [{**{key: source[key] for key in ('segment_id', 'start', 'end')},
                                'text': replacer.text(source['text'])} for source in segment['sources']]
        if "words" in segment:
            item["words"] = replacer.words(segment["words"], original)
            if segment.get("voiceprint_match"):
                for word in item["words"]:
                    if "speaker" in word:
                        word["speaker"] = item["speaker"]
        segments.append(item)
    exported.update(text=replacer.text(str(result.get("text", ""))), speakers=speakers, segments=segments)
    if result.get("video"):
        video = result["video"]
        exported["video"] = {key: deepcopy(video[key]) for key in ("revision", "duration", "time_origin", "roi", "export_hidden_scene_ids") if key in video}
        for key in ("scenes", "original_scenes"):
            if key in video:
                exported["video"][key] = [{field: deepcopy(scene[field]) for field in ("id", "start", "end", "frame_time", "image") if field in scene} for scene in video[key]]
                for original, scene in zip(video[key], exported['video'][key]):
                    if original.get('title_summary'):
                        summary = original['title_summary']
                        scene['title_summary'] = {'state': summary['state'], 'title': replacer.text(summary['title']) if summary.get('title') else None}
                        if summary.get('generation_method') in ('model', 'model_repair', 'model_keywords', 'source_excerpt'):
                            scene['title_summary']['generation_method'] = summary['generation_method']
    return exported


def format_transcript(result: dict[str, Any], format: str) -> str:
    segments = result.get("segments", [])
    if format == "json":
        payload = {key: value for key, value in result.items() if key != "artifacts"}
        if isinstance(payload.get("voiceprint_library"), dict):
            payload["voiceprint_library"] = {k: v for k, v in payload["voiceprint_library"].items() if k != "coverage"}
        return json.dumps(payload, ensure_ascii=False, indent=2)
    if format == "txt":
        from .transcript import group_insight_lines
        lines = [result['review_notice']] if result.get('review_notice') else []
        for x in segments:
            lines.append(('【待核对 / Needs review】' if x.get('review_status') == 'needs_review' else '') +
                     ('【基础整理 / Basic cleanup】' if x.get('generation_method') in ('basic_cleanup', 'mixed') else '') +
                     f"[{timecode(x['start'])} - {timecode(x['end'])}] {x['speaker_label']}: {x['text']}")
            if result.get('optimization_packet_version') == 1:
                lines.extend(group_insight_lines(x.get('group_summary') or {}))
        return "\n".join(lines)
    if format == "srt":
        return "\n\n".join(f"{i}\n{timecode(x['start'], ',')} --> {timecode(x['end'], ',')}\n{x['speaker_label']}: {x['text']}" for i, x in enumerate(segments, 1))
    if format == "vtt":
        return "WEBVTT\n\n" + "\n\n".join(f"{timecode(x['start'])} --> {timecode(x['end'])}\n<v {html.escape(x['speaker_label'], quote=False)}>{html.escape(x['text'], quote=False)}" for x in segments)
    raise ValueError("Unsupported transcript format")


def optimized_export_result(job: dict, policy: TranscriptExportRequest) -> dict:
    from . import optimization_engine as engine, optimization_store as store
    from fastapi import HTTPException
    run = store.get(policy.optimization_id or '')
    if run['job_id'] != job['id']:
        raise HTTPException(404, 'Optimization not found')
    if not run['published'] or run['state'] != 'succeeded':
        raise HTTPException(409, '请等待优化稿完成 / A completed draft is required')
    try:
        draft = engine.reading_result(job['result'], run['id'], complete=True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    result = deepcopy(job['result'])
    from . import optimization_topics
    if run.get('topic_state', 'not_requested') != 'not_requested':
        result['topics'] = (optimization_topics.read(run['id']).get('result') or {}).get('topics', [])
    version = draft.get('prompt_version', run['config'].get('prompt_version', 1))
    result.update(_optimized=True, text_version=policy.text_version, optimization_policy=version)
    if run['config'].get('packet_version'):
        result['optimization_packet_version'] = run['config']['packet_version']
    if result.get('video'):
        titles = {scene['id']: scene.get('title_summary') for scene in draft.get('scenes', [])}
        for scene in result['video'].get('scenes', []):
            scene['title_summary'] = titles.get(scene['id'])
    if version >= 6:
        review_state = draft.get('review_state')
        notices = []
        if review_state != 'completed':
            notices.append('自动复核尚未完成 / Automatic review is not complete')
        if draft.get('uncertain_units'):
            notices.append(f"{draft['uncertain_units']} 组复核未确定 / groups remain uncertain")
        if draft.get('unavailable_units'):
            notices.append(f"{draft['unavailable_units']} 组未能复核 / groups could not be reviewed")
        if draft.get('basic_cleanup_units'):
            notices.append(f"{draft['basic_cleanup_units']} 组包含基础整理 / groups include basic cleanup")
        result['review_notice'] = '；'.join(notices)
    from .transcript import join_text
    chapter_sources = {s['id']: s for s in result['segments']} if draft.get('reading_plan_version') == 3 else {}
    result['segments'] = []
    for paragraph in draft['paragraphs']:
        if paragraph['omitted'] and policy.text_version == 'optimized':
            continue
        item = {key: paragraph[key] for key in ('speaker', 'speaker_label', 'start', 'end', 'text')}
        if paragraph.get('group_summary'):
            item['group_summary'] = deepcopy(paragraph['group_summary'])
        item['id'] = paragraph['ordinal']
        details = paragraph.get('review_details') or {}
        if details.get('method') in REVIEW_METHOD_LABELS:
            item['review_method'] = details['method']
            if details['method'] == 'source_restored' and details.get('independent_model') is True:
                item['independent_model'] = True
            if details.get('restoration_reason') in RESTORATION_REASONS:
                item['restoration_reason'] = details['restoration_reason']
        if paragraph.get('candidate_text') is not None and details.get('method') != 'source_restored':
            item['text'] = paragraph['candidate_text']
        if version >= 6:
            for key in ('scene_ids', 'segment_ids', 'merged_source_count', 'generation_method', 'review_outcome', 'reading_block_id'):
                if key in paragraph:
                    item[key] = deepcopy(paragraph[key])
        if paragraph['review_status'] == 'needs_review':
            item['review_status'] = 'needs_review'
            if policy.text_version == 'comparison' and paragraph.get('review_details'):
                notes = '；'.join(issue['reason'] for issue in paragraph['review_details'].get('issues', []))
                if notes:
                    item['review_note'] = notes
        if paragraph['omitted']:
            item['omitted'] = True
            item['text'] = '已省略纯占位语 / Filler omitted'
        if policy.text_version == 'comparison':
            item['original_text'] = paragraph['original_text']
            if chapter_sources:
                turns = []
                previous = None
                for ref in paragraph['sources']:
                    segment = chapter_sources[ref['segment_id']]
                    speaker = segment.get('speaker')
                    if (turns and turns[-1]['speaker'] == speaker
                            and turns[-1]['speaker_label'] == segment.get('speaker_label')):
                        if previous and previous['segment_id'] == ref['segment_id'] and previous['end_offset'] == ref['start_offset']:
                            turns[-1]['text'] += ref['text']
                        else:
                            turns[-1]['text'] = join_text(turns[-1]['text'], ref['text'])
                    else:
                        turns.append(dict(text=ref['text'], speaker=speaker, speaker_label=segment.get('speaker_label')))
                    previous = ref
                item['original_turns'] = turns
            item['review_status'] = paragraph['review_status']
            if version >= 6:
                item['sources'] = deepcopy(paragraph.get('sources', []))
                if paragraph.get('review_outcome') in ('uncertain', 'unavailable'):
                    item['review_note'] = '自动复核未确定 / Automatic review is inconclusive'
        result['segments'].append(item)
    result['text'] = '\n'.join(p['text'] for p in result['segments'])
    result.pop('artifacts', None)
    if draft.get('reading_plan_version') == 3:
        result['chapter_topics'] = draft['topics']
        ordinals = {p['id']: p['ordinal'] for p in draft['paragraphs']}
        result['chapter_directory'] = [{**c, 'paragraph_ids': [ordinals[k] for k in c['paragraph_ids']]} for c in draft['chapters']]
    elif policy.organization == 'topic':
        attach_outline(result, job, run, policy)
    return export_result(result, policy)


def attach_outline(result: dict, job: dict, run: dict, policy: TranscriptExportRequest) -> None:
    from . import optimization_topics, optimization_summaries as insights, optimization_store as store
    from .reading_outline import build
    from fastapi import HTTPException
    catalogue = optimization_topics.read(run['id'])['result']
    if catalogue is None: raise HTTPException(409, '请先识别议题 / Generate topics first')
    summaries = insights.read(run['id'])
    titles = summaries['scenes']
    if run['config'].get('reading_plan_ready') and policy.merge_repeated_topics is not None:
        from .reading_plan import outline
        result['reading_outline'] = outline(job['result'], catalogue, store.snapshot(run['id'])[1], summaries.get('blocks', {}))
        result['reading_outline']['merge_repeated_topics'] = policy.merge_repeated_topics
    else:
        result['reading_outline'] = build(job['result'], catalogue, titles)
    for scene in result.get('video', {}).get('scenes', []):
        scene['title_summary'] = titles.get(scene['id'])


def original_topic_export(job: dict, policy: TranscriptExportRequest) -> dict:
    from . import optimization_store as store, optimization_engine as engine
    from fastapi import HTTPException
    run = store.get(policy.optimization_id or '')
    if run['job_id'] != job['id']: raise HTTPException(404, 'Optimization not found')
    if not run['published'] or engine.source_hash(job['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
        raise HTTPException(409, 'Source changed or draft is incomplete')
    result = deepcopy(job['result'])
    if run['config'].get('reading_plan_version') == 3:
        manuscript = engine.reading_result(result, run['id'])
        raw = {s['id']: s for s in result['segments']}
        paragraphs = {p['id']: p for p in manuscript['paragraphs']}
        segments, chapters = [], []
        for chapter in manuscript['chapters']:
            first = len(segments)
            for key in chapter['paragraph_ids']:
                for ref in paragraphs[key]['sources']:
                    segment = {**raw[ref['segment_id']], 'id': len(segments), 'text': ref['text'],
                               'start': ref['start'], 'end': ref['end']}
                    segment.pop('words', None)
                    segments.append(segment)
            chapters.append({**chapter, 'paragraph_ids': list(range(first, len(segments)))})
        result.update(segments=segments, chapter_directory=chapters, chapter_topics=manuscript['topics'])
        return export_result(result, policy)
    attach_outline(result, job, run, policy)
    if result['reading_outline']['version'] == 2:
        raw = {s['id']: s for s in result['segments']}
        result['segments'] = []
        for block in result['reading_outline']['items']:
            for ref in block['source_refs']:
                segment = deepcopy(raw[ref['segment_id']])
                segment.update(text=segment['text'][ref['start_offset']:ref['end_offset']], start=ref['start'], end=ref['end'], reading_block_id=block['id'])
                segment.pop('words', None)
                result['segments'].append(segment)
    return export_result(result, policy)
