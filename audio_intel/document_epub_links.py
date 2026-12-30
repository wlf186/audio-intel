"""Resolve printed EPUB link destinations using only evidence in this import.

Converted books can retain both sides of a link as literal text even though
their new XHTML filenames and IDs bear no relation to those destinations.
All spans here address the unmodified Unicode source.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .document_epub_notes import _NOTES, _number
from .document_narration import annotation

_CHAPTER = re.compile(r'^(?:第\s*([0-9]{1,4}|[一二三四五六七八九十]{1,3})\s*章|(?:chapter\s+)?([0-9]{1,4})(?=[.:、．\s]|$))', re.I)
_AFTERWORD = re.compile(r'^(?:后记|後記|afterword\b)', re.I)
# Restrict matches to short local destinations. Never open or follow a printed link.
_LINK = re.compile(
    r'(?<![A-Za-z0-9_])(?P<label>[0-9]{1,4}|[IVXLCDM]{1,8})(?P<dot>[.．]?)'
    r'[ \t]{0,8}[(（](?P<file>(?:[\w-]{1,48}/){0,3}[\w-]{1,48}\.x?html?)?'
    r'#ch(?P<chapter>[0-9]{1,4})(?P<dash>-?)(?P<kind>en|fn)(?P<number>[1-9][0-9]{0,3})[)）]', re.I | re.ASCII)
_INDEX = re.compile(r'[ \t]?[(（](?:[\w-]{1,48}/){0,3}[\w-]{1,48}\.x?html?#(?:page_\d{1,6}|idx\d{1,6}_\d{1,6})[)）]', re.I | re.ASCII)
_MAIL = re.compile(r'[(（]mailto:([A-Za-z0-9._+%-]{1,64}@[A-Za-z0-9.-]{1,190}\.[a-z]{2,24})[)）]', re.I | re.ASCII)
_DIGEST = re.compile(r'(?im)^[ \t]*(?:(?:源版本|源文件|原文件|source|file)[ \t]*)?sha-?256[ \t]*[：:][ \t]*[a-f0-9]{64}[ \t]*$')
_COLOPHON = re.compile(r'(?:译本说明|制作信息|版权与制作信息|版本信息|colophon|translation notes)', re.I)


def _chapter(title: str) -> int | None:
    match = _CHAPTER.match(title.strip())
    if match:
        return _number(match[1] or match[2])
    if _AFTERWORD.match(title.strip()):
        return 0
    return None


def _label_matches(label: str, number: int) -> bool:
    if label.isdecimal():
        return int(label) == number
    # Comparing the canonical spelling also rejects malformed Roman numerals.
    if number > 3999:
        return False
    roman = ''
    for value, symbol in ((1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'), (100, 'C'),
                          (90, 'XC'), (50, 'L'), (40, 'XL'), (10, 'X'), (9, 'IX'),
                          (5, 'V'), (4, 'IV'), (1, 'I')):
        count, number = divmod(number, value)
        roman += symbol * count
    return label.upper() == roman


@dataclass(frozen=True)
class _Marker:
    start: int
    label_end: int
    end: int
    block_end: int
    valid: bool


def _in_code(code: list[tuple[int, int]], start: int, end: int) -> bool:
    # The HTML parser records only outermost inline code spans, in source order.
    i = bisect_right(code, (end,)) - 1
    return i >= 0 and code[i][1] > start


def recover_printed_links(text: str, structure: list[dict], headings: list[dict],
                          blocks: dict[int, int], annotations: list[dict], code: list[tuple[int, int]],
                          risks: list[tuple[int, int, str]]) -> list[tuple[int, int]]:
    """Pair only unique, agreeing references and definitions. Retain unresolved evidence."""
    technical = []
    heads = sorted(structure, key=lambda h: (h['offset'], h['level']))
    sections = {}
    # A nested title inside Notes belongs to the notes, not to the main text.
    note_level = None
    for h in heads:
        if note_level is not None and h['level'] > note_level:
            continue
        note_level = h['level'] if _NOTES.fullmatch(h['title'].strip()) else None
        if _chapter(h['title']) is not None or h['level'] == 1 or note_level:
            sections[h['offset']] = h['title'].strip()
    offsets = sorted(sections)
    notes = set()
    for i, low in enumerate(offsets):
        title = sections[low]
        if _COLOPHON.fullmatch(title):
            high = offsets[i+1] if i+1 < len(offsets) else len(text)
            technical.extend(m.span() for m in _DIGEST.finditer(text, low, high) if not _in_code(code, *m.span()))
        if _NOTES.fullmatch(title):
            notes.add(low)
    for m in _MAIL.finditer(text):
        before = text[max(0, m.start()-len(m[1])-10):m.start()]
        visible = before.rstrip(' \t')
        start = m.start() - (len(before) - len(visible))
        if (visible.endswith(m[1]) and not re.search(r'[a-zA-Z0-9._+%@-]$', visible[:-len(m[1])])
                and not _in_code(code, start - len(m[1]), m.end())):
            technical.append((start, m.end()))

    if not re.search(r'#ch', text, re.I):
        return technical
    refs = defaultdict(list)
    bodies = defaultdict(list)
    covered = {a['start'] for a in annotations if a['kind'] in ('note_body', 'note_reference')}
    paragraphs = sorted(blocks)
    labels = {h['offset']: h['title'].strip() for h in headings}
    label_offsets = sorted(labels)
    for m in _LINK.finditer(text):
        start = m.start()
        i = bisect_right(offsets, start) - 1
        if i < 0 or start in covered or _in_code(code, *m.span()):
            continue
        section = offsets[i]
        chapter = int(m['chapter'])
        number = int(m['number'])
        kind = m['kind'].lower()
        key = (kind, chapter, number)
        valid = _label_matches(m['label'], number)
        filename = (m['file'] or '').rsplit('/', 1)[-1].split('.')[0].lower()
        if kind == 'en':
            definition = section in notes
            if definition:
                if not re.fullmatch(r'ch[0-9]{1,4}|afterword', filename):
                    continue
                valid &= (int(filename[2:]) if filename.startswith('ch') else 0) == chapter
                j = bisect_right(label_offsets, start) - 1
                if j >= 0 and label_offsets[j] >= section:
                    group = _chapter(labels[label_offsets[j]])
                    valid &= group is None or group == chapter
            elif filename not in ('endnotes', 'notes'):
                continue
            valid &= bool(m['dash']) != definition
        else:
            if filename or section in notes:
                continue
            definition = bool(m['dash'])
        if section not in notes:
            valid &= _chapter(sections[section]) == chapter
        if definition:
            # Only consume a whole, independently delimited note paragraph.
            j = bisect_right(paragraphs, start) - 1
            p = paragraphs[j] if j >= 0 else start
            end = blocks.get(p, m.end())
            valid &= (p >= section and end > m.end() and not text[p:start].strip()
                      and text.find('\n', start, end) < 0
                      and bool(text[m.end():end].strip(' .．\t\n')))
        else:
            end = m.end()
        item = _Marker(start, m.end('dot'), m.end(), end, valid)
        (bodies if definition else refs)[key].append(item)

    confirmed = set()
    for key in refs.keys() | bodies.keys():
        sources, targets = refs[key], bodies[key]
        if (len(sources) != 1 or len(targets) != 1 or not sources[0].valid or not targets[0].valid
                or sources[0].end > targets[0].start):
            risks.extend((r.start, r.end, 'note_reference') for r in sources)
            risks.extend((b.start, max(b.end, b.block_end), 'note_body') for b in targets)
            continue
        ref, body = sources[0], targets[0]
        annotations.append(annotation(ref.start, ref.label_end, 'note_reference', 'epub_printed_reference',
                                      target_start=body.start, target_end=body.block_end))
        annotations.append(annotation(body.start, body.block_end, 'note_body', 'epub_printed_note'))
        # In '1 (destination) . Text', keep the separator attached to the number.
        separator = int(text.startswith(' .', body.end))
        technical.extend([(ref.label_end, ref.end), (body.label_end, body.end + separator)])
        confirmed.add(body.start)

    # Hide chapter labels only if every non-heading paragraph in that notes
    # section is accounted for. A preamble or an incomplete note stays audible.
    if confirmed:
        for i, low in enumerate(offsets):
            if low not in notes:
                continue
            high = offsets[i+1] if i+1 < len(offsets) else len(text)
            titles = []
            found = False
            for line in re.finditer(r'[^\n]+', text[low:high]):
                value = line[0].strip()
                if not value:
                    continue
                pos = low + line.start() + len(line[0]) - len(line[0].lstrip())
                if pos in confirmed:
                    found = True
                elif labels.get(pos) == value and (_NOTES.fullmatch(value) or _chapter(value) is not None):
                    titles.append((pos, pos+len(value)))
                else:
                    break
            else:
                if found:
                    annotations.extend(annotation(p, q, 'note_body', 'epub_note_heading') for p, q in titles)
    return technical


def index_paths(text: str, annotations: list[dict], code: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return [m.span() for entry in annotations if entry['kind'] == 'book_index'
            for m in _INDEX.finditer(text, entry['start'], entry['end']) if not _in_code(code, *m.span())]
