"""Versioned source annotations and deterministic document narration plans.

Every offset is a Unicode code-point offset in the retained extraction text.
No inferred annotation removes source text. Uncertain numeric content is spoken.
"""
from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_right
from collections.abc import Sequence
from operator import itemgetter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .document_urls import addresses

VERSION = 3
LEGACY_KINDS = ('page_number', 'note_reference', 'note_body')
V2_KINDS = (*LEGACY_KINDS, 'running_header_footer', 'toc_locator')
PREVIOUS_DEFAULT_KINDS = (*V2_KINDS, 'url')
REFERENCE_KINDS = ('bibliography', 'book_index')
KINDS = (*PREVIOUS_DEFAULT_KINDS, *REFERENCE_KINDS)
DEFAULT_KINDS = KINDS
SCRIPT_DIGITS = {'sup': str.maketrans('0123456789', '⁰¹²³⁴⁵⁶⁷⁸⁹'),
                 'sub': str.maketrans('0123456789', '₀₁₂₃₄₅₆₇₈₉')}


class NarrationOverride(BaseModel):
    model_config = ConfigDict(extra='forbid')
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)
    action: Literal['speak', 'skip']


class NarrationOptions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    skip_enabled: bool = True
    skip_kinds: list[Literal['page_number', 'note_reference', 'note_body', 'running_header_footer', 'toc_locator', 'bibliography', 'book_index', 'url']] = Field(default_factory=lambda: list(DEFAULT_KINDS))
    natural_pauses: bool = True
    analysis_revision: str | None = Field(None, max_length=64)
    overrides: list[NarrationOverride] = Field(default_factory=list, max_length=1000)

    @model_validator(mode='after')
    def validate_ranges(self):
        if len(set(self.skip_kinds)) != len(self.skip_kinds):
            raise ValueError('Duplicate narration categories')
        previous = -1
        for item in sorted(self.overrides, key=lambda x: x.start):
            if item.end <= item.start or item.start < previous:
                raise ValueError('Narration overrides must be nonempty and nonoverlapping')
            previous = item.end
        if self.overrides and not self.analysis_revision:
            raise ValueError('Range overrides require analysis_revision')
        self.skip_kinds.sort()
        self.overrides.sort(key=lambda x: x.start)
        return self


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def annotation(start: int, end: int, kind: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {'start': start, 'end': end, 'kind': kind, 'reason': reason, **extra}


def _book_annotations(document: dict[str, Any], annotations: list[dict[str, Any]]) -> None:
    text = document['text']
    headings = document.get('headings', [])
    section_titles = {'references', 'bibliography', 'sources', '参考文献', '资料来源', '参考书目'}
    labels: set[int] = set()
    first_sources = len(text)
    for match in re.finditer(r'(?im)^[ \t]*(references|bibliography|sources|参考文献|资料来源|参考书目|index|索引)[ \t]*$', text):
        if match.start() < len(text) // 3:
            continue
        title = match[1].lower()
        # Only a structural peer can bound a long optional back-matter section.
        heading = next((h for h in headings if h['title'].strip().lower() == title and abs(h['offset']-match.start()) < 8), None)
        end = next((h['offset'] for h in sorted(headings, key=lambda h: h['offset']) if heading and h['offset'] > match.end() and h['level'] <= heading['level']), len(text))
        body = text[match.end():end]
        if title in section_titles:
            entries = re.findall(r'(?m)^[ \t]*(?:\[(\d{1,4})\]|(\d{1,4})\.)[ \t]+\S', body)
            numbers = [int(a or b) for a,b in entries]
            if numbers[:2] == [1,2]:
                labels.update(numbers)
                first_sources = min(first_sources, match.start())
            if heading and (len(numbers) >= 3 or len(re.findall(r'\b(?:19|20)\d\d\b', body)) >= 5):
                annotations.append(annotation(match.start(), end, 'bibliography', 'structured_source_section'))
        elif heading and (len(re.findall(r'(?m)^.{2,100},\s*\d{1,4}\b', body)) >= 5
                          or len(set(re.findall(r'(?m)^[ \t]*([A-Z])[ \t]*$', body))) >= 5
                          and len(re.findall(r'(?m)^.{3,90}$', body)) >= 50):
            annotations.append(annotation(match.start(), end, 'book_index', 'structured_index_section'))
    if labels:
        reference_ends = {a['end'] for a in annotations if a['kind'] == 'note_reference'}
        for match in re.finditer(r'〔(\d{1,4})〕|\[(\d{1,4}(?:[-–,，]\d{1,4})*)\]', text[:first_sources]):
            numbers = [int(n) for n in re.findall(r'\d+',match[0])]
            if not all(n in labels for n in numbers):
                continue
            if re.search(r'[-–]', match[0]) and not all(n in labels for n in range(min(numbers),max(numbers)+1)):
                continue
            before = text[max(0,match.start()-100):match.start()]
            after = text[match.end():match.end()+10]
            if re.search(r'(?:例(?:如)?|示例|标记|数组|区间|下标|such as|for example)\s*$', before, re.I):
                continue
            if match.start() in reference_ends:
                annotations.append(annotation(match.start(), match.end(), 'note_reference', 'adjacent_resolved_reference'))
                reference_ends.add(match.end())
                continue
            # Require prose context for ambiguous ASCII brackets.
            if match[2] and re.search(r'[a-z_][A-Za-z_0-9]*$', before) and not re.search(r'\b[A-Z][a-zA-Z]+$', before):
                continue
            if match[2] and not (re.search(r'[\u3400-\u9fff]',before.split('\n')[-1]) and re.match(r'(?:[，。；、]|\s+的|\s*\[\d)',after) or re.search(r'\[\d+\]\s*$',before) and re.match('[，。]',after)):
                continue
            if match[2] and re.search(r'(?:数组|区间|标记|arr|nodes|\w\.\w+|[=+*/])[^，。\n]{0,22}$',before):
                continue
            annotations.append(annotation(match.start(),match.end(),'note_reference','resolved_source_number'))
            reference_ends.add(match.end())
    for match in re.finditer(r'(?im)^[ \t]*(?:目录|contents|table of contents)[ \t]*$',text):
        # A run of explicit leader-and-page lines within the contents block.
        rows = list(re.finditer(r'(?m)^([^\n]{2,150}?)([.·…]{3,}[ \t]*\d{1,4})[ \t]*$',text[match.end():match.end()+4000]))
        previous = match.end()
        for row in rows:
            start = match.end()+row.start()
            if start-previous > 180 or len(rows)<2:
                break
            annotations.append(annotation(match.end()+row.start(2),match.end()+row.end(2),'toc_locator','contents_leader_and_page'))
            previous = match.end()+row.end()


def finish_analysis(document: dict[str, Any]) -> None:
    """Add conservative text-level evidence to format-specific extraction evidence."""
    text = document['text']
    annotations = document.setdefault('annotations', [])
    # Definitions are explicit, unlike an arbitrary standalone bracketed number.
    definitions = list(re.finditer(r'(?m)^\[\^([^\]\n]+)\]:[^\n]*(?:\n[ \t]+[^\n]+)*', text))
    labels = {m[1] for m in definitions}
    for match in definitions:
        annotations.append(annotation(match.start(), match.end(), 'note_body', 'explicit_note_definition'))
    for match in re.finditer(r'\[\^([^\]\n]+)\](?!:)', text):
        if match[1] in labels:
            annotations.append(annotation(match.start(), match.end(), 'note_reference', 'linked_note_definition'))
    # Citation-shaped suffixes need matching bibliography entries. This excludes
    # arrays, dates, arbitrary [numbers] and numbered lists without references.
    entries = list(re.finditer(r'(?m)^\[(\d{1,3})\][ \t]+\S', text))
    bibliography = {m[1] for m in entries}
    entry_starts = {m.start() for m in entries}
    for match in re.finditer(r'\[(\d{1,3})\]', text):
        prefix = text[max(0, match.start()-8):match.start()].rstrip()
        if match.start() not in entry_starts and match[1] in bibliography and prefix and prefix[-1] in '。！？.!?；;”’」』':
            annotations.append(annotation(match.start(), match.end(), 'note_reference', 'citation_with_bibliography'))
    verified_urls = [(a['start'], a['end']) for a in annotations if a['kind'] == 'url']
    annotations.extend(annotation(start, end, 'url', 'visible_web_address')
                       for start, end, _ in addresses(text, pdf=document.get('source_format') == 'pdf')
                       if not any(a <= start < end <= b for a,b in verified_urls))
    _book_annotations(document, annotations)
    code = document.pop('_epub_code', [])
    if document.get('source_format') == 'epub' and document.get('version', 0) >= 9:
        from .document_epub_links import index_paths
        technical = sorted({tuple(r) for r in document.get('technical_ranges', [])} |
                           set(index_paths(text, annotations, code)))
        if technical:
            document['technical_ranges'] = [list(pair) for pair in technical]
    unique = {(a['start'], a['end'], a['kind']): a for a in sorted(annotations, key=lambda a: 'target_start' in a)
              if 0 <= a['start'] < a['end'] <= len(text)}
    document['annotations'] = sorted(unique.values(), key=lambda a: (a['start'], a['end'], a['kind']))
    if 'boundaries' not in document:
        document['boundaries'] = [{'offset': m.end(), 'kind': 'paragraph'} for m in re.finditer(r'\n[^\S\n]*\n+', text)]
    boundaries = {b['offset']: b['kind'] for b in document['boundaries']}
    for heading in document.get('headings', []):
        boundaries[heading['offset']] = 'chapter'
        if 'line_end' in heading:
            for at in range(heading['offset']+1, heading['line_end']):
                if boundaries.get(at) == 'paragraph':
                    del boundaries[at]
        if 'title_offset' in heading:
            boundaries.setdefault(heading['title_offset'], 'paragraph')
        end = text.find('\n', heading.get('line_end', heading.get('title_offset', heading['offset'])))
        if end >= 0:
            boundaries.setdefault(end + 1, 'paragraph')
    document['boundaries'] = [{'offset': offset, 'kind': kind} for offset, kind in sorted(boundaries.items())]
    document['narration_version'] = VERSION
    evidence = [VERSION, document['text_hash'], document['annotations'], document['boundaries']]
    if document.get('version', 0) >= 7:
        evidence.extend((document['version'], document.get('inline_styles', [])))
    if document.get('technical_ranges'):
        evidence.append(document['technical_ranges'])
    if 'pdf_joins' in document:
        evidence.extend((document['pdf_joins'], document['display_moves']))
    document['analysis_revision'] = digest(evidence)


def options_for(document: dict[str, Any], options: NarrationOptions | None) -> NarrationOptions | None:
    if not document.get('narration_version'):
        if options is not None:
            raise ValueError('Reanalyze this document before using narration options / 请先重新分析文档')
        return None
    defaults = {1: LEGACY_KINDS, 2: V2_KINDS}.get(document['narration_version'], DEFAULT_KINDS)
    value = options or NarrationOptions(skip_kinds=list(defaults))
    if 'url' in value.skip_kinds and document['narration_version'] < 3:
        raise ValueError('Reanalyze the document to skip URLs / 请重新分析文档以跳过网址')
    if value.analysis_revision and value.analysis_revision != document['analysis_revision']:
        raise LookupError('Document analysis changed; preview again / 文档分析已更新，请重新预览')
    if any(item.end > len(document['text']) for item in value.overrides):
        raise ValueError('Narration override exceeds source text')
    return value


def skipped_ranges(document: dict[str, Any], options: NarrationOptions) -> list[tuple[int, int]]:
    events: dict[int, list[int]] = {}
    if options.skip_enabled:
        for low, high in document.get('technical_ranges', []):
            events.setdefault(low, [0, 0, 0])[0] += 1
            events.setdefault(high, [0, 0, 0])[0] -= 1
    for a in document.get('annotations', []) if options.skip_enabled else []:
        if a['kind'] in options.skip_kinds:
            events.setdefault(a['start'], [0, 0, 0])[0] += 1
            events.setdefault(a['end'], [0, 0, 0])[0] -= 1
    for a in options.overrides:
        slot = 1 if a.action == 'speak' else 2
        events.setdefault(a.start, [0, 0, 0])[slot] += 1
        events.setdefault(a.end, [0, 0, 0])[slot] -= 1
    state = [0, 0, 0]; last = 0; ranges: list[tuple[int, int]] = []
    for at, delta in sorted(events.items()):
        if at > last and (state[2] or (state[0] and not state[1])):
            if ranges and ranges[-1][1] == last:
                ranges[-1] = (ranges[-1][0], at)
            else:
                ranges.append((last, at))
        state = [a+b for a,b in zip(state, delta)]; last = at
    return ranges


def spoken_slice(text: str, start: int, end: int, skipped: Sequence[Sequence[int]], *, reflow: bool) -> str:
    parts = []; cursor = start
    # The same sorted ranges serve thousands of small paragraphs.
    first = bisect_right(skipped, start, key=itemgetter(1))
    for i in range(first, len(skipped)):
        low, high = skipped[i]
        if high <= cursor: continue
        if low >= end: break
        parts.append(text[cursor:max(cursor, low)])
        cursor = min(end, high)
    parts.append(text[cursor:end]); value = ''.join(parts)
    if reflow:
        # CJK line wrapping must not insert spaces into words. Latin wrapping
        # keeps a separator, including when page furniture occupied the gap.
        value = re.sub(r'(?<=[\u3400-\u9fff])\s*\n\s*(?=[\u3400-\u9fff])', '', value)
        value = re.sub(r'\s*\n\s*', ' ', value)
    return value.strip()


def chunks_for(document: dict[str, Any], section: dict[str, Any], options: NarrationOptions, split: Any,
               *, skipped: list[tuple[int, int]] | None = None) -> list[dict[str, Any]]:
    if skipped is None:
        skipped = skipped_ranges(document, options)
    start, end = section['start'], section['end']
    boundaries = {}
    if options.natural_pauses:
        for b in document.get('boundaries', []):
            at = b['offset']
            if start < at < end:
                index = bisect_right(skipped, at, key=itemgetter(0)) - 1
                if index < 0 or skipped[index][1] <= at:
                    boundaries[at] = b['kind']
    entry_points = set()
    if document.get('narration_version', 0) >= 3:
        entries = list(re.finditer(r'(?m)^[ \t]*(\d{1,4})[.)、][ \t]+(?=\S)', document['text'][start:end]))
        for left, right in zip(entries, entries[1:]):
            if int(right[1]) == int(left[1]) + 1:
                entry_points.update((start + left.start(), start + right.start()))
    points = sorted({start, end, *boundaries, *entry_points})
    result = []
    source_text = document['text']
    scripts = [a for a in document.get('inline_styles', [])
               if a.get('reason') == 'formula_glyph_baseline' and start <= a['start'] < a['end'] <= end]
    if scripts:
        source = list(source_text[start:end])
        for a in scripts:
            lo, hi = a['start']-start, a['end']-start
            source[lo:hi] = source_text[a['start']:a['end']].translate(SCRIPT_DIGITS[a['kind']])
        spoken_text = source_text[:start] + ''.join(source) + source_text[end:]
    else:
        spoken_text = source_text
    pending_pause = 0
    for low, high in zip(points, points[1:]):
        if low != start:
            pending_pause = max(pending_pause, 700 if boundaries.get(low) == 'chapter' else 350 if options.natural_pauses else 180)
        value = spoken_slice(spoken_text, low, high, skipped, reflow=document.get('source_format') == 'pdf')
        if value and document.get('source_format') == 'pdf' and document.get('narration_version', 0) >= 3:
            source = document['text'][low:high]
            for first, last, canonical in addresses(source, pdf=True):
                wrapped = ' '.join(source[first:last].split())
                if wrapped != canonical:
                    value = value.replace(wrapped, canonical)
        if not value: continue
        for index, chunk in enumerate(split(value)):
            result.append({'text': chunk, 'pause_before_ms': (180 if index else pending_pause) if result else 0,
                           'source_start': low, 'source_end': high})
        pending_pause = 0
    return result


def preview(document: dict[str, Any], mode: str, target: int, max_sections: int,
            options: NarrationOptions | None = None) -> dict[str, Any]:
    from .document_text import BOOK_VERSION, PDF_BOOK_VERSION, segment
    result = segment(document, mode, target, max_sections)
    options = options_for(document, options)
    result.update(analysis_revision=document.get('analysis_revision'), narration_options=options.model_dump() if options else None,
                  analysis_required=options is None,
                  analysis_stale=document.get("source_format") in {"pdf", "epub"}
                  and document.get("version", 0) < (PDF_BOOK_VERSION if document.get("source_format") == "pdf" else BOOK_VERSION))
    if options is None:
        return result
    skipped = skipped_ranges(document, options)
    for section in result['sections']:
        value = spoken_slice(document['text'], section['start'], section['end'], skipped, reflow=False)
        section['spoken_chars'] = len(value)
        section['speakable'] = bool(value)
    result['spoken_chars'] = sum(s['spoken_chars'] for s in result['sections'])
    # A skipped chapter label is not an additional note.
    result['annotation_counts'] = {kind: sum(a['kind'] == kind and a.get('reason') != 'epub_note_heading'
                                             for a in document['annotations']) for kind in KINDS}
    result['preview_revision'] = digest([result['preview_revision'], document['analysis_revision'], options.model_dump()])
    return result


def preview_note_risks(document: dict, result: dict) -> list[dict]:
    """Aggregate remaining evidence without exporting text or persisting it in jobs."""
    risks = document.get('note_risks')
    settings = result.get('narration_options')
    if not risks or not settings or not settings['skip_enabled']:
        return []
    options = NarrationOptions.model_validate(settings)
    # Both explicit directions express user intent. Neither needs a hint.
    excluded = sorted(skipped_ranges(document, options) +
                      [(o.start, o.end) for o in options.overrides if o.action == 'speak'])
    ends = [end for _, end in excluded]
    sections = result['sections']
    stops = [s['end'] for s in sections]
    groups = {}
    for start, end, kind in risks:
        if kind not in options.skip_kinds:
            continue
        cursor = start
        i = bisect_right(ends, cursor)
        while cursor < end:
            if i < len(excluded) and excluded[i][0] <= cursor:
                cursor = excluded[i][1]
                i += 1
                continue
            section = sections[bisect_right(stops, cursor)]
            stop = min(end, section['end'], excluded[i][0] if i < len(excluded) else end)
            key = (section['id'], kind)
            group = groups.setdefault(key, dict(section_id=section['id'], kind=kind,
                                                count=0, chars=0, offset=cursor))
            group['count'] += 1
            group['chars'] += stop - cursor
            cursor = stop
    return list(groups.values())
