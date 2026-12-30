"""Lossless reading paragraphs, shared by the PDF and video reading view."""
from __future__ import annotations

import unicodedata
from bisect import bisect_right
from typing import Any


REVIEW_METHOD_LABELS = {
    'independent_model': ('模型独立复核', 'Independent model review'),
    'local_check': ('本地规则检查', 'Local rule check'),
    'source_restored': ('保留原文', 'Source wording retained'),
}
RESTORATION_REASONS = {
    'deadline': ('复核时间不足', 'Review time limit'),
    'call_budget': ('复核调用额度不足', 'Review call limit'),
    'missing_verdict': ('未取得有效复核结论', 'No valid review verdict'),
    'uncertain': ('候选改写存疑', 'Uncertain candidate wording'),
    'fact': ('候选改写有事实差异', 'Factual difference in candidate'),
}


def review_method_label(paragraph: dict) -> tuple[str, str] | None:
    method = paragraph.get('review_method')
    label = REVIEW_METHOD_LABELS.get(method)
    if method == 'source_restored':
        zh, en = REVIEW_METHOD_LABELS[method]
        if paragraph.get('independent_model') is True:
            zh, en = '模型独立复核 · 保留原文', 'Independent model review · Source wording retained'
        if reason := RESTORATION_REASONS.get(paragraph.get('restoration_reason')):
            return f'{zh}（{reason[0]}）', f'{en} ({reason[1]})'
        return zh, en
    return label


def insight_label(summary: dict) -> str:
    return {'model_keywords': '关键词 / Keywords', 'source_excerpt': '原文要点 / Source excerpt'}.get(summary.get('generation_method'), '')


def group_insight_lines(summary: dict) -> list[str]:
    """Render every retained fine insight, including its delivery-method label."""
    from .utils import timecode
    lines = []
    for index, item in enumerate([summary, *summary.get('subgroups', [])]):
        if item.get('state') != 'ready':
            continue
        title = ('小结 / Summary' if index == 0 else
                 f"分段小结 / Segment summary [{timecode(item['start'])} – {timecode(item['end'])}]")
        method = insight_label(item)
        lines.append(title + (f' · {method}' if method else '') + '：' + ' '.join(item.get('sentences', [])))
    return lines


def join_text(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    # Preserve existing whitespace; insert a space between Latin-script words.
    space = not left[-1].isspace() and not right[0].isspace() and (
        ord(left[-1]) < 0x3000 and ord(right[0]) < 0x3000
        and right[0] not in ',.!?:;)]}'
    )
    return left + (' ' if space else '') + right


def paragraphs(segments: list[dict[str, Any]], *, include_sources: bool = False) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for segment in segments:
        if not segment.get('text'):
            continue
        if (output and output[-1]['speaker'] == segment.get('speaker')
                and output[-1].get('speaker_label') == segment.get('speaker_label')):
            current = output[-1]
            current['text'] = join_text(current['text'], segment['text'])
            current['end'] = max(current['end'], segment['end'])
            current['segment_ids'].append(segment['id'])
        else:
            output.append({key: segment.get(key) for key in ('speaker', 'speaker_label', 'start', 'end', 'text')})
            output[-1]['segment_ids'] = [segment['id']]
        if include_sources:
            output[-1].setdefault('sources', []).append({
                'segment_id': segment['id'], 'text': segment['text'],
                'start_offset': segment.get('_start_offset', 0),
                'end_offset': segment.get('_end_offset', len(segment['text'])),
                'start': segment['start'], 'end': segment['end'],
            })
    return output


def formatted_positions(text: str, words: list[dict]) -> list[int]:
    """Map formatting-equivalent tokens to original offsets, never fuzzy content."""
    def retained(value: str) -> list[int]:
        return [i for i, ch in enumerate(value) if not (
            ch.isspace() or unicodedata.category(ch).startswith('P')
            or (unicodedata.category(ch) == 'Sc' and (
                i + 1 < len(value) and value[i + 1].isdigit()
                or i > 0 and value[i - 1].isdigit())))]
    indices = retained(text)
    tokens = [''.join(value[i] for i in retained(value)) for value in
              (str(word.get('text') or '') for word in words)]
    if not indices or not tokens or not all(tokens) or ''.join(text[i] for i in indices) != ''.join(tokens):
        return []
    positions, cursor = [], 0
    for token in tokens:
        positions.append(indices[cursor])
        cursor += len(token)
    return positions


def scene_transcripts(result: dict[str, Any], *, include_sources: bool = False,
                      source_assignment_version: int = 2) -> list[dict[str, Any]]:
    scenes = result.get('video', {}).get('scenes', [])
    buckets: list[list[dict[str, Any]]] = [[] for _ in scenes]
    if not scenes:
        return []

    ends = [scene['end'] for scene in scenes]

    def owner(start: float, end: float) -> int:
        first = min(bisect_right(ends, start), len(scenes) - 1)
        best, overlap = first, -1.0
        for index in range(first, len(scenes)):
            scene = scenes[index]
            if scene['start'] > end:
                break
            candidate = max(0.0, min(end, scene['end']) - max(start, scene['start']))
            if candidate > overlap:
                best, overlap = index, candidate
        return best

    def punctuation_only(value: str) -> bool:
        return all(character.isspace() or unicodedata.category(character).startswith('P') for character in value)

    for segment in result.get('segments', []):
        words = segment.get('words') or []
        text = segment['text']
        # Split only when the alignment covers the exact text. Otherwise preserve
        # the whole segment. Unaligned punctuation stays beside its original words.
        positions: list[int] = []
        cursor = 0
        for word in words:
            token = str(word.get('text') or '')
            found = text.find(token, cursor) if token else -1
            if found < 0 or not punctuation_only(text[cursor:found]):
                positions = []
                break
            positions.append(found)
            cursor = found + len(token)
        can_split = bool(positions) and punctuation_only(text[cursor:])
        if not can_split and source_assignment_version >= 2:
            positions = formatted_positions(text, words)
            can_split = bool(positions)
        if not can_split:
            buckets[owner(segment['start'], segment['end'])].append(segment)
            continue
        positions[0] = 0
        positions.append(len(text))
        for i, word in enumerate(words):
            index = owner(word['start'], word['end'])
            part = {**segment, 'start': word['start'], 'end': word['end'], 'text': text[positions[i]:positions[i + 1]], '_start_offset': positions[i], '_end_offset': positions[i + 1]}
            # Recombine aligned words without inventing inter-word whitespace.
            target = buckets[index]
            if target and target[-1]['id'] == segment['id']:
                target[-1] = {**target[-1], 'text': target[-1]['text'] + part['text'], 'end': part['end'], '_end_offset': part['_end_offset']}
            else:
                target.append(part)
    return [{**scene, 'paragraphs': paragraphs(bucket, include_sources=include_sources)} for scene, bucket in zip(scenes, buckets)]


def presentation_sections(sections: list[dict]) -> list[dict]:
    """Presentation only: preserve identities, suppress empty blocks, number pictures."""
    number = 0
    output = []
    for section in sections:
        if section.get('image'):
            number += 1
        if (section.get('image') or section.get('paragraphs') or section.get('linked_paragraphs')
                or (section.get('title_summary') or {}).get('title')):
            related = next((p['start'] for other in sections if other is not section
                            for p in other.get('paragraphs', [])
                            if not section.get('paragraphs') and section.get('start', 0) < p['end']
                            and section.get('end', 0) > p['start']), None) if section.get('image') and not section.get('paragraphs') else None
            output.append({**section, 'frame_number': number if section.get('image') else None,
                           'related_start': related})
    numbers = {section['id']: section['frame_number'] for section in output}
    for section in output:
        section['linked_paragraphs'] = [
            {**link, 'frame_number': numbers.get(sections[link['scene_number'] - 1]['id'])}
            for link in section.get('linked_paragraphs', [])]
    return output


def reading_sections(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Reading drafts retain paired paragraphs instead of lossless re-merging."""
    if not result.get('_optimized'):
        return scene_transcripts(result) if result.get('video') else [{'paragraphs': paragraphs(result.get('segments', []))}]
    scenes = [{**scene, 'paragraphs': []} for scene in result.get('video', {}).get('scenes', [])]
    if not scenes:
        return [{'paragraphs': result.get('segments', [])}]
    for paragraph in result.get('segments', []):
        references = paragraph.get('scene_ids', []) if result.get('optimization_policy', 0) >= 6 else []
        owner = next((i for i, scene in enumerate(scenes) if scene['id'] in references), None)
        if owner is None:
            owner = max(range(len(scenes)), key=lambda i: max(0, min(paragraph['end'], scenes[i]['end']) - max(paragraph['start'], scenes[i]['start'])))
        scenes[owner]['paragraphs'].append(paragraph)
        for i, scene in enumerate(scenes):
            if i != owner and scene['id'] in references:
                scene.setdefault('linked_paragraphs', []).append({'start': paragraph['start'], 'scene_number': owner + 1})
    return scenes


def comparison_source_text(paragraph: dict[str, Any]) -> str:
    """Render preserved source rows without inventing word alignment to the draft."""
    from .utils import timecode
    sources = paragraph.get('sources') or []
    if not sources:
        return paragraph['original_text']
    return '\n'.join(f"[{timecode(source['start'])} – {timecode(source['end'])}] {source['text']}" for source in sources)
