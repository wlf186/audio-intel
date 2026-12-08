"""PDF layout evidence mapped back to retained pypdf extraction offsets."""
from __future__ import annotations

import re
import statistics
from typing import Any

from .document_narration import annotation


def page_text(page: Any) -> tuple[str, list[dict[str, Any]]]:
    fragments = []
    def visit(text, cm, tm, font, size):
        if text.strip():
            # Apply the text origin through the current transformation matrix.
            x = tm[4]*cm[0] + tm[5]*cm[2] + cm[4]
            y = tm[4]*cm[1] + tm[5]*cm[3] + cm[5]
            fragments.append({'text': text.replace('\r', ''), 'x': x, 'y': y,
                              'size': abs(size)*(cm[0]**2+cm[1]**2)**.5,
                              'font': str(font.get('/BaseFont', '')) if font else ''})
    text = (page.extract_text(visitor_text=visit) or '').replace('\r', '')
    if page.rotation or float(page.mediabox.height) <= 0:
        return text, []  # Keep uncertain rotated geometry readable, never guess exclusions.
    cursor = 0; lines = []
    for item in fragments:
        value = item['text'].strip()
        at = text.find(value, cursor)
        if at < 0: continue  # Unmappable geometry must never exclude text.
        cursor = at + len(value)
        lines.append({**item, 'start': at, 'end': cursor, 'text': value,
                      'height': float(page.mediabox.height), 'bottom': float(page.mediabox.bottom)})
    return text, lines


MARKER = re.compile(r'(?:\d{1,3}[.．)、]|[•◦●▪‣])')
LOCATOR = re.compile(r'(?:\d(?:[ \t]*\d){0,3}|[IVXLCDMivxlcdm123]{2,8})')


def _same_line(left, right) -> bool:
    return abs(left['y'] - right['y']) <= max(1, min(left['size'], right['size']) * .18)


def _render_rows(groups, original):
    parts = []
    rows = []
    length = 0
    for group in groups:
        previous = None
        for row in group:
            if previous is not None:
                gap = original[previous['end']:row['start']] if previous['end'] <= row['start'] else ''
                if not gap or not gap.isspace() or '\n' in gap:
                    gap = ' '
                parts.append(gap)
                length += len(gap)
            value = row['text']
            rows.append({**row, 'start': length, 'end': length + len(value)})
            parts.append(value)
            length += len(value)
            previous = row
        parts.append('\n')
        length += 1
    return ''.join(parts), rows


def repair_order(text, rows, page, *, contents_continues=False, column_bounds=None):
    """Reorder only independently corroborated PDF layouts."""
    if not rows:
        return text, rows, False, False
    # The visitor can report approximate or unmappable positions. Require a
    # complete map before moving content or rebuilding lines.
    covered = ''.join(''.join(row['text'].split()) for row in rows)
    if covered != ''.join(text.split()) or any('\n' in row['text'] for row in rows):
        return text, rows, False, False
    normalized = []
    for row in rows:
        value = row['text']
        if row['font'].removeprefix('/').split('+')[-1] == 'OpenSymbol':
            value = value.replace('\uf0b7', '•')
        normalized.append({**row, 'text': value})
    if any(a['text'] != b['text'] for a, b in zip(rows, normalized)):
        for a, b in zip(rows, normalized):
            if a['text'] != b['text']:
                text = text[:a['start']] + b['text'] + text[a['end']:]
    rows = normalized
    width = float(page.mediabox.width)
    if width <= 0:
        return text, rows, False, False
    left_edge = float(page.mediabox.left)
    x = lambda row: (row['x'] - left_edge) / width

    title = any(row['text'].strip().lower() in {'contents', 'table of contents', '目录'}
                and row['y'] > row['bottom'] + row['height'] * .75 for row in rows)
    locators = [row for row in rows if x(row) > .70 and LOCATOR.fullmatch(row['text'])]
    if (title or contents_continues) and len(locators) >= 6:
        bodies = [row for row in rows if x(row) < .68 and len(row['text']) >= 4]
        paired = {row['start'] for row in locators if sum(_same_line(row, body) for body in bodies) == 1}
        if len(paired) >= .75 * len(locators):
            groups = _baseline_groups([{**row, 'locator': row['start'] in paired} for row in rows])
            value, mapped = _render_rows(groups, text)
            return value, mapped, True, False

    markers = [row for row in rows if MARKER.fullmatch(row['text'])]
    candidates = {}
    for row in markers:
        if text[text.rfind('\n', 0, row['start']) + 1:row['start']].strip():
            continue
        if text[row['end']:text.find('\n', row['end']) if '\n' in text[row['end']:] else len(text)].strip():
            continue
        same = [body for body in rows if len(body['text']) >= 2 and _same_line(row, body)
                and not MARKER.fullmatch(body['text'])
                and .38 * row['size'] <= body['x'] - row['x'] <= 2.8 * row['size']
                and .75 <= body['size'] / max(row['size'], 1) <= 1.3]
        if same:
            body = min(same, key=lambda item: item['x'])
            if body['start'] < row['start']:
                single = (row['text'] in {'•', '◦'} and len(same) == 1 and row['size'] > 0
                          and abs(row['y'] - body['y']) <= .5
                          and .9 <= body['size'] / row['size'] <= 1.1
                          and not text[text.rfind('\n', 0, body['start']) + 1:body['start']].strip())
                candidates.setdefault(body['start'], []).append((row, single))
    pairs = {at: options[0] for at, options in candidates.items() if len(options) == 1}
    # A consistent left gutter separates actual lists from symbols in diagrams.
    pairs = {at: row for at, (row, single) in pairs.items()
             if single or sum(abs(row['x'] - peer['x']) <= max(2, row['size'] * .2)
                              for peer, _ in pairs.values()) >= 2}
    if pairs:
        removed = {row['start'] for row in pairs.values()}
        edits = []
        for at, row in pairs.items():
            line_start = text.rfind('\n', 0, row['start']) + 1
            line_end = text.find('\n', row['end'])
            edits.extend(((line_start, len(text) if line_end < 0 else line_end + 1, '', None),
                          (at, at, row['text'] + ' ', row)))
        text, rows = _edit_rows(text, rows, edits, removed)

    columns = _column_groups(rows, x, column_bounds) if column_bounds else None
    if columns:
        text, rows = _render_rows(columns, text)
    return text, rows, False, bool(markers and not pairs and len(markers) >= 3)


def _edit_rows(text, rows, edits, removed):
    parts = []
    changes = []
    inserted = []
    cursor = shift = 0
    for start, end, value, row in sorted(edits):
        parts.extend((text[cursor:start], value))
        if row:
            inserted.append({**row, 'start': start + shift, 'end': start + shift + len(row['text'])})
        shift += len(value) - (end - start)
        changes.append((end, shift))
        cursor = end
    parts.append(text[cursor:])
    from bisect import bisect_right
    edges = [edge for edge, _ in changes]
    for row in rows:
        if row['start'] in removed:
            continue
        pos = bisect_right(edges, row['start'])
        delta = changes[pos - 1][1] if pos else 0
        inserted.append({**row, 'start': row['start'] + delta, 'end': row['end'] + delta})
    return ''.join(parts), sorted(inserted, key=lambda row: row['start'])


def _baseline_groups(rows):
    groups = []
    for row in sorted(rows, key=lambda row: -row['y']):
        if groups and _same_line(groups[-1][0], row):
            groups[-1].append(row)
        else:
            groups.append([row])
    return [sorted(group, key=lambda row: row['x']) for group in groups]


def _column_groups(rows, x, column_bounds):
    def prose(row):
        value = row['text']
        return len(value) >= 16 and sum(char.isalpha() for char in value) / len(value) >= .56

    def body_row(row):
        return .12 < (row['y'] - row['bottom']) / row['height'] < .93

    left = [r for r in rows if .03 < x(r) < .31 and body_row(r) and prose(r)]
    right = [r for r in rows if .45 < x(r) < .67 and body_row(r) and prose(r)]
    if min(len(left), len(right)) < 6:
        return None
    left_margin = statistics.median(x(row) for row in left)
    right_margin = statistics.median(x(row) for row in right)
    # Require sustained prose in both columns over the same vertical band.
    size = statistics.median(r['size'] for r in left + right)
    overlap = min(max(r['y'] for r in left), max(r['y'] for r in right)) - max(min(r['y'] for r in left), min(r['y'] for r in right))
    if overlap < 6 * size:
        return None
    split = right_margin - .045
    low = min(r['y'] for r in left + right) - size
    high = max(r['y'] for r in left + right) + size
    body = [r for r in rows if low <= r['y'] <= high and body_row(r)]
    lhs = [r for r in body if x(r) < split]
    rhs = [r for r in body if x(r) >= split]
    alternating = sum((x(a) < split) != (x(b) < split) for a,b in zip(body, body[1:]))
    if not lhs or not rhs or alternating < 5 or any(left_margin + .17 < x(r) < split for r in lhs):
        return None
    boxes = column_bounds(body)
    if len(boxes) != len(body):
        return None
    gutter = min(boxes[r['start']][0] for r in rhs) - size*.3
    spanning = [r for r in lhs if boxes[r['start']][2] >= gutter]
    if spanning:
        # Full-width footnotes below both columns are a separate block.
        floor = min(r['y'] for r in rhs) - size
        if any(row['y'] >= floor for row in spanning):
            return None
        lhs = [r for r in lhs if r not in spanning]
    inside = {r['start'] for r in lhs + rhs}
    outside = [r for r in rows if r['start'] not in inside]
    middle = (low + high) / 2
    return (_baseline_groups([r for r in outside if r['y'] > middle])
            + _baseline_groups(lhs) + _baseline_groups(rhs)
            + _baseline_groups([r for r in outside if r['y'] <= middle]))


def analyze(document: dict[str, Any], pages: list[list[dict[str, Any]]]) -> None:
    annotations = []; boundaries = []
    candidates = []
    offsets = document['page_offsets']
    text = document['text']
    for index, lines in enumerate(pages):
        for row in lines:
            if row.get('locator'):
                annotations.append(annotation(offsets[index]+row['start'], offsets[index]+row['end'],
                                              'toc_locator', 'aligned_contents_locator', page=index+1))
        for row in lines:
            at = offsets[index] + row['start']
            line_start = text.rfind('\n', 0, at) + 1
            line_end = text.find('\n', at)
            line = text[line_start:line_end if line_end >= 0 else len(text)].strip()
            vertical = (row['y'] - row['bottom']) / row['height']
            others = [r for r in lines if r is not row and not re.fullmatch(r'\d+', r['text'])]
            typical_size = statistics.median([r['size'] for r in others]) if others else 0
            separated = bool(others) and min(abs(r['y']-row['y']) for r in others) > 2*typical_size
            if 0 <= vertical <= 1 and (row['size'] < typical_size*.9 or separated) and line == row['text'] and re.fullmatch(r'\d{1,5}', line) and (vertical < .12 or vertical > .88):
                candidates.append((index, row, int(line) - index))
    # Three nearby pages corroborate a numbering run in the same page-edge band.
    for index, row, delta in candidates:
        peers = [(p, r) for p, r, d in candidates if d == delta and abs(p-index) <= 3
                 and abs((r['y']-r['bottom'])/r['height']-(row['y']-row['bottom'])/row['height']) < .025]
        if len({p for p, r in peers}) >= 3:
            annotations.append(annotation(offsets[index]+row['start'], offsets[index]+row['end'],
                                          'page_number', 'repeated_page_edge_sequence', page=index+1))
    # Repeated isolated margin lines, allowing alternating left/right pages.
    groups = {}
    protected = {h['offset'] for h in document.get('headings', [])
                 if text.startswith(h['title'], h['offset'])}
    for index, lines in enumerate(pages):
        margin_lines = {}
        for row in lines:
            vertical = (row['y'] - row['bottom']) / row['height']
            if not (0 <= vertical < .1 or .9 < vertical <= 1):
                continue
            at = offsets[index] + row['start']
            start = max(offsets[index], text.rfind('\n', offsets[index], at) + 1)
            finish = text.find('\n', at)
            if finish <= at or finish-start > 110:
                continue
            margin_lines.setdefault((start, finish), []).append(row)
        for (at, finish), fragments in margin_lines.items():
            row = fragments[0]
            vertical = (row['y'] - row['bottom']) / row['height']
            value = text[at:finish].strip()
            at += len(text[at:finish]) - len(text[at:finish].lstrip())
            if len(value) < 4 or any(abs(f['y']-row['y']) > 1 for f in fragments):
                continue
            # Require the complete printed line to map to the same baseline.
            if ''.join(value.split()) != ''.join(''.join(f['text'].split()) for f in fragments):
                continue
            # Numeric variants must track physical page numbering. Repeated
            # recipe quantities, exercise labels and numbered steps do not.
            number = re.match(r'^(\d{1,5})\s+[|·–-]?\s*(.+)$', value)
            trailing = re.match(r'^(.+?)\s+[|·–-]?\s*(\d{1,5})$', value)
            label, delta = value, None
            if number:
                label, delta = number[2], int(number[1])-index
            elif trailing:
                label, delta = trailing[1], int(trailing[2])-index
            if len(label) < 4:
                continue
            if delta is None:
                surrounding = [abs(f['y']-row['y']) for f in lines if abs(f['y']-row['y']) > 1]
                if not surrounding or min(surrounding) < 1.5 * row['size'] or len(value) < 12:
                    continue
            groups.setdefault((label, delta, round(vertical * 80), round(row['size'])), []).append((index, at, at+len(value)))
    for rows in groups.values():
        indices = {index for index, _, _ in rows}
        for index, start, end in rows:
            if index and start not in protected and sum(i in indices for i in range(index-4,index+5)) >= 3:
                annotations.append(annotation(start, end, 'running_header_footer', 'repeated_margin_line', page=index+1))
    # Printed contents often have no leaders. Follow consecutive pages only
    # while a majority of rows carry nondecreasing terminal page numbers.
    in_contents = False
    headings = document.get('headings', [])
    contents_pages = set()
    for index, start in enumerate(offsets):
        end = offsets[index+1] if index+1 < len(offsets) else len(text)
        body = text[start:end]
        explicit = re.search(r'(?im)^[ \t]*(?:目录|contents|table of contents)[ \t]*$', body)
        if not (in_contents or explicit):
            continue
        entries = list(re.finditer(r'(?m)^([^\n]{2,120}?)[ \t]+(\d{1,4})[ \t]*$', body))
        # OCR may split a page number (e.g. "43 7"). Keep such a
        # row intact instead of discarding the evidence from the whole page.
        entries = [row for row in entries if not re.search(r"\d[ \t]*$", row[1])]
        numbers = [int(entry[2]) for entry in entries]
        lines_count = sum(bool(line.strip()) for line in body.splitlines())
        in_contents = len(numbers) >= 3 and len(numbers)*2 > lines_count and numbers == sorted(numbers)
        chapter_list = explicit and len(re.findall(r'(?im)^chapter [ivxlcdm]+[ :]',body)) >= 3
        if in_contents or chapter_list:
            contents_pages.add(index)
        if in_contents:
            annotations.extend(annotation(start+row.start(2), start+row.end(2), 'toc_locator',
                                          'ordered_contents_page_numbers', page=index+1) for row in entries)
    if contents_pages:
        from bisect import bisect_right
        document['headings'] = [h for h in headings if h.get('basis') != 'heading'
                                or bisect_right(offsets,h['offset'])-1 not in contents_pages]
    furniture = {(a['start'], a['end']) for a in annotations}
    previous = None
    for index, lines in enumerate(pages):
        body = [r for r in lines if (offsets[index]+r['start'], offsets[index]+r['end']) not in furniture]
        typical_size = statistics.median([r['size'] for r in body]) if body else 0
        notes = []
        for pos, row in enumerate(body):
            at = offsets[index] + row['start']
            marker = re.match(r'^(\[\d{1,3}\]|[①-⑳]|\d{1,3}[.)、]?)\s+', row['text'])
            if not marker or row['size'] >= typical_size*.85 or (row['y']-row['bottom'])/row['height'] >= .25:
                continue
            preceding = text[offsets[index]:at]
            if re.search(r'参考文献|资料来源|References|Bibliography', preceding, re.I):
                continue
            label = marker[1].rstrip('.)、')
            references = []
            if label.startswith('[') or label in '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳':
                references = [(offsets[index]+m.start(), offsets[index]+m.end())
                              for m in re.finditer(r'(?<![A-Za-z0-9_])'+re.escape(label), preceding)]
            else:
                # Bare numeric references require superscript geometry as well as
                # a matching small-print footer definition. Do not strip digits
                # simply because they also occur at the start of a note.
                for ref in body[:pos]:
                    if ref['text'] != label or ref['size'] >= typical_size*.8:
                        continue
                    if any(other['size'] >= typical_size*.9 and .15*typical_size < ref['y']-other['y'] < typical_size
                           for other in body[:pos] if other is not ref):
                        references.append((offsets[index]+ref['start'], offsets[index]+ref['end']))
            if not references:
                continue
            end = row['end']
            for following in body[pos+1:]:
                if following['size'] >= typical_size*.85 or re.match(r'^(?:\[\d+\]|[①-⑳]|\d+[.)、]?)\s+', following['text']):
                    break
                end = following['end']
            notes.append((row['start'], end))
            annotations.append(annotation(at, offsets[index]+end, 'note_body', 'linked_small_footer_note', page=index+1))
            annotations.extend(annotation(low, high, 'note_reference', 'linked_footer_note', page=index+1) for low, high in references)
        # Footnotes are not part of the paragraph/page-continuation geometry.
        body = [r for r in body if not any(low <= r['start'] < high for low, high in notes)]
        gaps = [abs(a['y']-b['y']) for a, b in zip(body, body[1:])
                if abs(a['size']-b['size']) < .5 and abs(a['y']-b['y']) > 1]
        typical = statistics.median(sorted(gaps)[:max(1, len(gaps)*2//3)]) if gaps else 0
        for pos, row in enumerate(body):
            at = offsets[index]+row['start']
            if pos:
                gap = abs(row['y']-body[pos-1]['y'])
                if (typical and gap > typical*1.35) or row['size'] > typical_size*1.25:
                    boundaries.append({'offset': at, 'kind': 'paragraph'})
            elif previous and re.search(r'[。！？.!?；;][”’」』]*\s*(?:\[\d+\])?$', previous['text']):
                boundaries.append({'offset': at, 'kind': 'paragraph'})
        if body:
            previous = body[-1]
    document['annotations'] = annotations
    document['boundaries'] = boundaries
    # Bookmarks often point only to a page. Resolve a unique title within it so
    # a mid-page chapter does not move the preceding paragraph into that chapter.
    text = document['text']
    for heading in document.get('headings', []):
        if heading.get('basis') != 'toc':
            continue
        start = heading['offset']; index = offsets.index(start)
        end = offsets[index+1] if index+1 < len(offsets) else len(text)
        matches = list(re.finditer(re.escape(heading['title']), text[start:end]))
        if len(matches) == 1:
            heading['offset'] = start+matches[0].start()
