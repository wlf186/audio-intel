"""Conservative PDF line reconstruction. Keep individual glyphs for image and script analysis."""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from itertools import groupby
from typing import Any

Row = dict[str, Any]
RADICALS = str.maketrans('⻓⻢⺟⻅⻛⻋⻆⻔⻘⻩⻜⺠⻚⻣⻬⻝⻰⻉⻥⻙⻤⻦', '长马母见风车角门青黄飞民页骨齐食龙贝鱼韦鬼鸟')
HAN = r'[\u3400-\u9fff]'
DATE = re.compile(r'\d{4}年(?:\d{1,2}月(?:\d{1,2}日)?|[春夏秋冬])?')
NUMBER = re.compile(r'\d{1,4}(?:[-‒–—]\d{1,4})?')


def normalize(text: str) -> str:
    # Never normalize entire strings with NFKC (scripts, units and ligatures).
    return re.sub(fr'(?<={HAN})[⺀-⻿]|[⺀-⻿](?={HAN})|(?<={HAN} )[⺀-⻿](?= {HAN})',
                  lambda m: m[0].translate(RADICALS), text)


def key(value: str) -> str:
    return ''.join(value.split()).translate(RADICALS).replace('戶', '户').casefold()


def visual_lines(text: str, rows: list[Row]) -> list[Row]:
    """Group contiguous runs only. A baseline alone cannot distinguish two columns."""
    lines = []
    for row in rows:
        if lines:
            prev = lines[-1]
            gap = text[prev['end']:row['start']]
            if (prev['end'] <= row['start'] and not gap.strip() and '\n' not in gap
                    and abs(prev['y'] - row['y']) <= max(1, min(prev['size'], row['size']) * .18)
                    and 0 <= row['x']-prev['last_x'] <= (prev['last_count']+3)*prev['last_size']):
                prev.update(end=row['end'], last_x=row['x'], last_count=len(row['text']), last_size=row['size'])
                continue
        lines.append(dict(row, last_x=row['x'], last_count=len(row['text']), last_size=row['size']))
    for line in lines:
        line['text'] = text[line['start']:line['end']]
    return lines


def _column_cells(text: str, rows: list[Row], page: Any, *, legacy: bool) -> list[Row]:
    if not rows or page.rotation or float(page.mediabox.width) <= 0:
        return []
    cells = []
    for _, group in groupby(rows, key=lambda r: text.rfind('\n', 0, r['start'])):
        pieces = list(group)
        first = pieces[0]
        value = text[first['start']:pieces[-1]['end']]
        # Attach small raised glyphs to their line for pairing only. Do not
        # flatten their actual coordinates (needed by note and formula analysis).
        size = first['size']
        reliable = ('\n' not in value and all(a['x'] <= b['x'] for a,b in zip(pieces, pieces[1:]))
                    and all(abs(r['y']-first['y']) <= max(1, size*.18)
                            or not legacy and r['size'] <= size*.8 and 0 < r['y']-first['y'] <= size*.7
                            for r in pieces))
        if legacy and not reliable:
            return []
        cells.append(dict(first, text=value, pieces=pieces, end=pieces[-1]['end'], reliable=reliable))
    if len(cells) < 6 or ''.join(text.split()) != ''.join(''.join(c['text'].split()) for c in cells):
        return []
    width = float(page.mediabox.width)
    for cell in cells:
        cell['left'] = (cell['x'] - float(page.mediabox.left)) / width
        cell['label'] = unicodedata.normalize('NFKC', ''.join(cell['text'].split()))
    return cells


def pair_columns(text: str, rows: list[Row], page: Any, continues: bool) -> tuple | None:
    """Move a detached label column only if every label has a unique body line."""
    from .document_pdf import _baseline_groups

    cells = _column_cells(text, rows, page, legacy=True)
    if not cells:
        return None
    # Continuation is only a hint. A timeline can immediately follow the TOC.
    right_numbers = sum(c['left'] > .70 and c['label'].isdecimal() for c in cells)
    toc = (continues and right_numbers >= 6) or any(c['label'].lower() in {'目录', 'contents', 'tableofcontents'}
                           and c['y'] > c['bottom'] + .75*c['height'] for c in cells)
    pairs = []
    for line in _baseline_groups(cells):
        if len(line) != 2:
            continue
        label, body = reversed(line) if toc else line
        if not ((label['left'] > .70 and body['left'] < .6) if toc else
                (label['left'] < .3 and .02 < body['left']-label['left'] < .36)):
            continue
        if (NUMBER.fullmatch(label['label']) or DATE.fullmatch(label['label'])) and len(body['text']) >= 2:
            pairs.append((label, body))
    candidates = [c for c in cells if (c['left'] > .70 if toc else c['left'] < .3)
                  and (NUMBER.fullmatch(c['label']) or DATE.fullmatch(c['label']))]
    if len(pairs) < (6 if toc else 3):
        if len(candidates) >= 3 and len(pairs) >= 2:
            return text, rows, False, True
        return None
    labels, bodies = zip(*pairs)
    # The column is painted separately, not interleaved prose or a drawing.
    indices = {c['start']: i for i, c in enumerate(cells)}
    positions = [indices[c['start']] for c in labels]
    if len(candidates) != len(labels):
        return text, rows, False, True
    if (positions != list(range(positions[0], positions[0]+len(labels)))
            or [b['start'] for b in bodies] != sorted(b['start'] for b in bodies)
            or not (labels[-1]['end'] <= bodies[0]['start'] or bodies[-1]['end'] <= labels[0]['start'])):
        return text, rows, False, True
    values = [c['label'] for c in labels]
    numeric = all(v.isdecimal() for v in values)
    dates = all(DATE.fullmatch(v) for v in values)
    ranges = all(NUMBER.fullmatch(v) for v in values) and not numeric
    if toc:
        valid = numeric and list(map(int, values)) == sorted(map(int, values))
    else:
        valid = dates or ranges or (numeric and all(int(b)==int(a)+1 for a,b in zip(values, values[1:])))
    lane = labels if toc else bodies
    left, right = (bodies, labels) if toc else (labels, bodies)
    if (not valid or any(a['pieces'][-1]['x'] >= b['x'] for a, b in zip(left, right))
            or max(r['left'] for r in lane)-min(r['left'] for r in lane) > .045
            or any(not any(ch.isalpha() for ch in b['text']) for b in bodies)):
        return text, rows, False, True

    role = 'locator' if toc else 'source_range' if ranges else 'entry'
    return _render_pairs(text, rows, cells, {b['start']: (a, role) for a,b in pairs}, toc, legacy=True)


def _render_pairs(text: str, rows: list[Row], cells: list[Row], by_body: dict[int, tuple[Row, str]],
                  toc: bool, *, legacy: bool = False, warning: bool = False) -> tuple:
    """Move whole source slices. Preserve internal whitespace and every glyph offset."""
    removed = {a['start'] for a, _ in by_body.values()}
    navigation = any(role == 'locator' for _, role in by_body.values())
    parts, mapped = [], []
    length = 0
    for cell in cells:
        if cell['start'] in removed:
            continue
        partner, role = by_body.get(cell['start'], (None, None))
        ordered = [cell] if not partner else ([cell, partner] if role == 'locator' else [partner, cell])
        for index, item in enumerate(ordered):
            if length:
                parts.append(' ' if index else '\n')
                length += 1
            for i, row in enumerate(item['pieces']):
                shift = length-item['start']
                moved = dict(row, start=row['start']+shift, end=row['end']+shift)
                if role == 'locator' and item is partner:
                    if legacy:
                        moved['locator'] = True
                    else:
                        moved['locator_part'] = True
                        if i == 0:
                            moved.update(locator=True, locator_length=len(item['text']))
                if index == i == 0 and (partner or navigation):
                    moved['entry'] = True
                    if role in ('source_range', 'source_label'):
                        moved[role] = True
                mapped.append(moved)
            parts.append(item['text'])
            length += len(item['text'])
    rebuilt = ''.join(parts)+'\n'
    if len(mapped) != len(rows) or any(rebuilt[r['start']:r['end']] != r['text'] for r in mapped):
        return text, rows, False, True
    return rebuilt, mapped, toc, warning


def _column_kind(cell: Row) -> str | None:
    value = cell['label']
    if cell['left'] > .70 and re.fullmatch(r'[0-9]{1,4}', value):
        return 'locator'
    if cell['left'] < .3:
        if NUMBER.fullmatch(value):
            return 'number'
        if DATE.fullmatch(value):
            return 'date'
        if re.fullmatch(r'〔\d{1,4}〕|\[\d{1,4}\]', value):
            return 'source_label'
    return None


def _linked_locators(labels: list[Row], page: Any, reader: Any, index: int) -> bool:
    """Nonsequential locators need independent evidence for each printed number."""
    from pypdf.errors import PdfReadError

    from .document_pdf_structure import _target, local_links

    if reader is None:
        return False
    printed = {int(c['label'])-1 for c in labels}
    if index in printed or min(printed) < 0 or max(printed) >= len(reader.pages):
        return False
    try:
        # Resolve only candidate pages. A long book can have several indices.
        page_ids = {ref.idnum: i for i in printed if (ref := reader.pages[i].indirect_reference)}
        targets = [(tuple(map(float, rect)), _target(dest, reader, page_ids)) for rect, dest in local_links(page)]
    except (PdfReadError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        # A malformed optional link cannot authorize suppressing the number.
        return False
    for label in labels:
        x = (label['x'] + label['pieces'][-1]['x']) / 2
        y = label['y'] + .35 * label['size']
        matches = {target for rect, target in targets
                   if min(rect[0], rect[2]) <= x <= max(rect[0], rect[2])
                   and min(rect[1], rect[3]) <= y <= max(rect[1], rect[3])}
        if matches != {int(label['label']) - 1}:
            return False
    return True


def pair_columns_v10(text: str, rows: list[Row], page: Any, continues: bool, *,
                     reader: Any, index: int) -> tuple | None:
    """Pair detached runs independently. Pairing a left label never silences it."""
    from .document_pdf import _baseline_groups

    cells = _column_cells(text, rows, page, legacy=False)
    runs = [(kind, list(group)) for kind, group in groupby(cells, _column_kind) if kind]
    if not any(len(labels) >= 3 for _, labels in runs):
        return None
    # Require one unambiguous peer per label on a shared baseline. Unrelated
    # unreliable lines must not invalidate every other region on this page.
    peers = {}
    for line in _baseline_groups(cells):
        if len(line) == 2 and all(c['reliable'] for c in line):
            left, right = line
            if left['pieces'][-1]['x'] < right['x']:
                if right['left'] > .70 and left['left'] < .6:
                    peers[right['start']] = left
                elif .02 < right['left']-left['left'] < .36:
                    peers[left['start']] = right
    explicit = any(c['label'].lower() in {'目录', 'contents', 'tableofcontents'}
                   and c['y'] > c['bottom'] + .75*c['height'] for c in cells)
    by_body = {}
    toc = warning = False
    for kind, labels in runs:
        if len(labels) < 3:
            continue
        bodies = [peers[a['start']] for a in labels if a['start'] in peers]
        if len(bodies) != len(labels):
            warning = True
            continue
        lane = labels if kind == 'locator' else bodies
        if (max(c['left'] for c in lane) - min(c['left'] for c in lane) > .045
                or not (labels[-1]['end'] <= bodies[0]['start'] or bodies[-1]['end'] <= labels[0]['start'])
                or any(a['start'] >= b['start'] or a['y'] <= b['y'] for a, b in zip(bodies, bodies[1:]))
                or any(len(c['text']) < 2 or not any(ch.isalpha() for ch in c['text']) for c in bodies)):
            warning = True
            continue
        values = [c['label'] for c in labels]
        role = kind
        if kind == 'locator':
            numbers = list(map(int, values))
            ordered = (explicit or continues) and len(labels) >= 6 and numbers == sorted(numbers)
            if not ordered and not _linked_locators(labels, page, reader, index):
                warning = True
                continue
            toc |= ordered
        elif kind == 'number' and not all(v.isdecimal() for v in values):
            role = 'source_range'
        elif kind in ('number', 'source_label'):
            numbers = [int(v if kind == 'number' else v[1:-1]) for v in values]
            if any(b != a+1 for a, b in zip(numbers, numbers[1:])):
                warning = True
                continue
        by_body.update({b['start']: (a, role) for a, b in zip(labels, bodies)})
    if not by_body:
        return text, rows, False, warning
    return _render_pairs(text, rows, cells, by_body, toc, warning=warning)


def verify_structure(document: dict, pages: list[list[Row]]) -> None:

    text = document['text']
    offsets = document['page_offsets']
    headings = document['headings']
    ranges = [base+r['start'] for base, rows in zip(offsets, pages) for r in rows if r.get('source_range')]
    for h in headings:
        if h['basis'] != 'toc':
            continue
        at = h['offset']
        page = bisect_right(offsets, at)
        prefix = text[offsets[page-1]:at]
        if h['level'] == 1 and re.fullmatch(r'第[一二三四五六七八九十0-9]+部分', key(prefix)):
            h['title_offset'] = at
            h['offset'] = offsets[page-1]
        if ranges and at > len(text)//2 and re.fullmatch(r'(?:选文|引文|资料|文献)?出处(?:与说明|说明)?', key(h['title'])):
            end = min((a['offset'] for a in headings if a['offset'] > at and a['level'] <= h['level']), default=len(text))
            title_end = text.find('\n', at)
            if (key(text[at:title_end]) == key(h['title'])
                    and sum(at < v < end for v in ranges) >= 6):
                document['annotations'].append(dict(start=at, end=end, kind='bibliography', reason='source_page_ranges'))
    counts = {}
    for h in headings:
        if h['basis'] == 'toc':
            counts[h['offset']] = counts.get(h['offset'], 0)+1
    warnings = document['warnings']
    for at, n in counts.items():
        if n > 1:
            warnings.append(f'Page {bisect_right(offsets, at)}: ambiguous bookmarks / 书签定位有待核对')
    cuts = {b['offset'] for b in document['boundaries']}
    suspicious = {x for x in cuts if x+1 in cuts and x+2 in cuts and x > 0
                  and '\n' not in text[x-1:x+3]}
    for page in sorted({bisect_right(offsets, x) for x in suspicious}):
        warnings.append(f'Page {page}: fragmented narration / 疑似逐字朗读')
