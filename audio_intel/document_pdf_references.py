"""Resolve PDF endnotes against a bounded source section in canonical offsets."""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from statistics import mean

from .document_narration import annotation
from .document_pdf_lines import key
from .document_pdf_structure import local_links, _target

_SOURCES = re.compile(r'(?:(?:选文|引文|资料|文献)?出处(?:与说明|说明)?|参考文献|参考书目|资料来源|references|sources|bibliography)')
_MARK = re.compile(r'〔(?P<label>\d{1,4}|[\u3400-\u9fff]{1,6})〕')
_ENTRY = re.compile(r'(?m)^[ \t]*〔(\d{1,4})〕[ \t]*(?=[^\s〕])')
# A named reference must point to a matching named entry, not a word in prose.
_NAMED = re.compile(r'(?m)^([\u3400-\u9fff]{1,6})[ \t\u2003]+(?=\S)')


def _targets(reader, pages, offsets, matches):
    """Project a printed reference onto its local link. Never visit external URLs."""
    from pypdf.errors import PdfReadError

    ids = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages) if p.indirect_reference}
    by_page = defaultdict(list)
    for m in matches:
        by_page[bisect_right(offsets, m.start())-1].append(m)
    for index, marks in by_page.items():
        try:
            links = [(tuple(map(float, rect)), _target(dest, reader, ids))
                     for rect, dest in local_links(reader.pages[index])]
        except (PdfReadError, AttributeError, IndexError, KeyError, TypeError, ValueError):
            for match in marks:
                yield match.start(), None
            continue
        if not links:
            continue
        rows = pages[index]
        starts = [r['start'] for r in rows]
        for match in marks:
            low, high = match.start()-offsets[index], match.end()-offsets[index]
            first, last = bisect_left(starts, low), bisect_left(starts, high)
            runs = rows[first:last]
            if not runs or runs[0]['start'] != low or runs[-1]['end'] != high:
                continue
            x, y = (mean(row[k] for row in runs) for k in ('x', 'y'))
            hits = [target for (x0, y0, x1, y1), target in links
                    if min(x0, x1) <= x <= max(x0, x1) and min(y0, y1)-1 <= y <= max(y0, y1)+1]
            if hits:
                yield match.start(), hits[0] if len(hits) == 1 else None


def resolve_references(document, pages, reader):
    text, offsets = document['text'], document['page_offsets']
    if '〔' not in text:
        return
    headings = sorted(document['headings'], key=lambda h: h['offset'])
    annotations = document['annotations']
    for i, heading in enumerate(headings):
        start = heading['offset']
        if start < len(text)//2 or not _SOURCES.fullmatch(key(heading['title'])):
            continue
        first_line = text.find('\n', start)
        if first_line < 0 or key(text[start:first_line]) != key(heading['title']):
            continue
        end = next((h['offset'] for h in headings[i+1:] if h['level'] <= heading['level']), len(text))
        entries = list(_ENTRY.finditer(text, first_line, end))
        if len(entries) < 3:
            if len(_MARK.findall(text, first_line, end)) >= 3:
                number = bisect_right(offsets, start)
                document['warnings'].append(f'Page {number}: check source section / 出处列表结构不明确，请核对')
            continue
        numbers = [int(m[1]) for m in entries]
        consecutive = numbers == list(range(1, len(numbers)+1))
        definitions = defaultdict(list)
        for m in [*entries, *_NAMED.finditer(text, first_line, end)]:
            definitions[m[1]].append((bisect_right(offsets, m.start())-1, m.start(), text.find('\n', m.end(), end)))
        candidates = list(_MARK.finditer(text, 0, start))
        links = dict(_targets(reader, pages, offsets, candidates))
        references = []
        unresolved = set()
        for m in candidates:
            label = m['label']
            if label not in definitions:
                if label.isdecimal() or m.start() in links:
                    unresolved.add(bisect_right(offsets, m.start()))
                continue
            found = definitions[label]
            linked = m.start() in links
            if linked:
                found = [v for v in found if v[0] == links[m.start()]]
            # Without a hyperlink, require a complete sequence of numeric definitions
            # and a sentence-final reference. Preserve examples, arrays and labels.
            if len(found) != 1 or not linked and not (
                    consecutive and label.isdecimal() and
                    re.search(r'[。！？.!?；;][”’」』]?(?:〔\d{1,4}〕)*$', text[max(0, m.start()-64):m.start()])):
                unresolved.add(bisect_right(offsets, m.start()))
                continue
            _, low, high = found[0]
            references.append(annotation(m.start(), m.end(), 'note_reference',
                                         'linked_source_entry' if linked else 'numbered_source_entry',
                                         page=bisect_right(offsets, m.start()), target_start=low,
                                         target_end=high if high >= 0 else end))
        # No whole-section omission on the strength of an appendix title alone.
        linked = {a['target_start'] for a in references if a['reason'] == 'linked_source_entry'}
        if len(linked) >= 3 or consecutive and len({a['target_start'] for a in references}) >= 3:
            annotations.append(annotation(start, end, 'bibliography', 'resolved_endnote_section'))
            annotations.extend(references)
        else:
            unresolved.add(bisect_right(offsets, start))
        for number in sorted(unresolved):
            document['warnings'].append(f'Page {number}: unresolved source markers / 出处标记未能可靠关联，请核对')
        break


def warn_unresolved_references(document):
    """Report unclassified citation runs even when no source title was recognized."""
    from .document_narration import NarrationOptions, skipped_ranges

    offsets = document['page_offsets']
    unresolved = defaultdict(set)
    skipped = iter(skipped_ranges(document, NarrationOptions()))
    a, b = next(skipped, (0, 0))
    for m in _MARK.finditer(document['text']):
        if not m['label'].isdecimal():
            continue
        while b and b <= m.start():
            a, b = next(skipped, (0, 0))
        if not a <= m.start() < b:
            unresolved[bisect_right(offsets, m.start())].add(m['label'])
    for number, labels in unresolved.items():
        if len(labels) >= 3:
            document['warnings'].append(f'Page {number}: unclassified references / 多个疑似引注仍会朗读，请核对')
