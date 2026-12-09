"""Recover printed PDF contents and superscripts in canonical text coordinates."""
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
import re
from statistics import median

from .document_narration import annotation

CONTENTS = re.compile(r'(?i)(?:目录|contents|table of contents)')
LOCATOR = re.compile(r'(?P<gap>\s+|[.…·]{2,})(?P<number>[0-9](?:[ \t]*[0-9]){0,3})\s*$')
PART = re.compile(r'(?i)^(?:part\s*[ivxlcdm0-9]+\b|第[一二三四五六七八九十0-9]+[部分章卷])')
BACK = re.compile(r'(?i)^\s*(?:further reading|sources|notes|references|bibliography|index|资料来源|参考文献|脚注|索引)\s*$')


def title_key(value):
    return ''.join(char for char in value.casefold() if char.isalnum())


def page_lines(document):
    offsets = document['page_offsets']
    text = document['text']
    return [[(lo + m.start(1), m[1]) for m in re.finditer(r'(?m)^[ \t]*(\S[^\n]*?)\s*$', text[lo:hi])]
            for lo, hi in zip(offsets, [*offsets[1:], len(text)])]


def locator(title):
    match = LOCATOR.search(title)
    if not match or not any(char.isalpha() for char in title[:match.start()]):
        return None
    return match, int(''.join(match['number'].split()))


def contents_pages(lines, layouts, reader=None):
    """Follow a front-matter contents run with a consistent pattern or local links."""
    selected = {}
    active = False
    for i, rows in enumerate(lines[:min(48, max(6, len(lines) // 4))]):
        if not rows:
            if active:
                break
            continue
        explicit = any(CONTENTS.fullmatch(text.strip()) for _, text in rows[:5])
        if not (explicit or active):
            continue
        locators = [(at, value, item) for at, value in rows if (item := locator(value))]
        nums = [item[1] for _, _, item in locators]
        ordered = len(nums) >= 3 and len(nums) * 2 > len(rows) and nums == sorted(nums)
        linked = reader is not None and len(local_links(reader.pages[i])) >= 3
        positioned = sum(bool(row.get('locator')) for row in layouts[i]) >= 3
        chapter_list = explicit and sum(bool(re.match(r'(?i)^chapter\s+\w+[ .:]', v)) for _, v in rows) >= 3
        if explicit or ordered or linked or positioned:
            selected[i] = (ordered, locators)
        active = ordered or linked or positioned or chapter_list or explicit and bool(nums)
    return selected


def _link_annotations(page):
    from pypdf.generic import ArrayObject, DictionaryObject
    annotations = page.get('/Annots')
    links = annotations.get_object() if annotations is not None else None
    if isinstance(links, ArrayObject):
        for ref in links:
            item = ref.get_object()
            if isinstance(item, DictionaryObject) and item.get('/Subtype') == '/Link':
                yield item


def local_links(page):
    from pypdf.generic import ArrayObject
    found = []
    for item in _link_annotations(page):
        action = item['/A'] if '/A' in item else {}
        dest = item.get('/Dest')
        if dest is None and action.get('/S') == '/GoTo':
            dest = action.get('/D')
        rect = item.get('/Rect')
        if dest is not None and isinstance(rect, ArrayObject) and len(rect) == 4:
            found.append((rect, dest))
    return found


def _target(dest, reader, page_ids):
    from pypdf.generic import ArrayObject, IndirectObject
    if isinstance(dest, str):
        target = reader.named_destinations.get(dest)
        return reader.get_destination_page_number(target) if target else None
    if isinstance(dest, ArrayObject) and dest and isinstance(dest[0], IndirectObject):
        return page_ids.get(dest[0].idnum)
    return None


def recover_contents(document, layouts, reader):
    lines = page_lines(document)
    toc = contents_pages(lines, layouts, reader)
    physical = document['page_offsets']
    if not toc:
        return
    last_toc = max(toc)
    if any(h['basis'] == 'toc' for h in document['headings']):
        return

    keys = set()
    for i in toc:
        for _, label in lines[i]:
            known_locator = locator(label)
            keys.add(title_key(label[:known_locator[0].start()] if known_locator else label))
        keys.update(title_key(row['text']) for row in layouts[i])
    # Index exact normalized headings, including adjacent lines on the same page.
    destinations = defaultdict(dict)
    for index in range(last_toc + 1, len(lines)):
        rows = lines[index]
        for j, (at, _) in enumerate(rows):
            words = ''
            for _, value in rows[j:j+4]:
                words += title_key(value)
                if len(words) > 160:
                    break
                if words in keys:
                    destinations[words].setdefault(index, set()).add(at)
    entries = []
    linked = []
    deltas = Counter()
    page_ids = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages) if p.indirect_reference}
    for i in toc:
        page = reader.pages[i]
        offsets = {at: value for at, value in lines[i]}
        for rect, dest in local_links(page):
            target = _target(dest, reader, page_ids)
            if target is None or not last_toc < target < len(lines):
                continue
            bottom, top = sorted((float(rect[1]), float(rect[3])))
            rows = [r for r in layouts[i] if bottom - 1 <= r['y'] <= top + 1]
            labels = set()
            for row in rows:
                start = document['text'].rfind('\n', physical[i], physical[i] + row['start']) + 1
                at = max(physical[i], start)
                value = offsets.get(at) or row['text']
                number = locator(value)
                label = value[:number[0].start()].rstrip(' .·…') if number else value.strip()
                if label:
                    labels.add(label)
            matches = [(label, destinations[title_key(label)].get(target, set())) for label in labels]
            yes = [(label, min(ats)) for label, ats in matches if len(ats) == 1]
            if len(yes) == 1:
                label, at = yes[0]
                linked.append((at, label, 1))
        for at, value in lines[i]:
            number = locator(value)
            if not number:
                continue
            match, label_number = number
            label = value[:match.start()].rstrip(' .·…')
            targets = destinations.get(title_key(label), {})
            entries.append((i, at, label, label_number, targets))
            if len(targets) == 1:
                page_index = next(iter(targets))
                deltas[page_index + 1 - label_number] += 1

    best = deltas.most_common(2)
    found = list(linked)
    if best and best[0][1] >= 3 and (len(best) == 1 or best[0][1] > best[1][1]):
        delta = best[0][0]
        labels = reader.page_labels
        for i, at, label, number, targets in entries:
            target = number + delta - 1
            if '/PageLabels' in reader.root_object:
                matches = [idx for idx in targets if labels[idx] == str(number)]
                if len(matches) == 1:
                    target = matches[0]
            possible = targets.get(target, set())
            if len(possible) != 1:
                continue
            row = next((r for r in layouts[i] if abs(physical[i] + r['start'] - at) <= 2), None)
            gutter = min((r['x'] for r in layouts[i] if r['text'].strip() and not r.get('locator')), default=0)
            level = 2 if row and row['x'] - gutter > float(reader.pages[i].mediabox.width) * .026 else 1
            if re.match(r'(?i)^chapter\s+(?:[ivxlcdm]+|[0-9]+)\b', label):
                level = 1
            found.append((min(possible), label, level))
    # Part title pages can omit locators. Match the entire divider, including
    # the adjacent title lines, and only accept a unique matching body page.
    for i in toc:
        for _, label in lines[i]:
            if PART.match(label) and not locator(label):
                target = destinations.get(title_key(label), {})
                if len(target) == 1:
                    found.append((min(next(iter(target.values()))), label, 1))

    accepted = {at: (label, level) for at, label, level in sorted(found, key=lambda item: -item[2])}
    if len(accepted) >= 3:
        document['headings'] = [{'offset': at, 'title': label[:200], 'level': level, 'basis': 'toc'}
                                for at, (label, level) in sorted(accepted.items())]
    else:
        document['warnings'].append('Printed directory could not be fully resolved / 印刷目录部分条目无法可靠定位')


def superscript_references(document, pdf):
    """Bare PDF digits need both smaller, raised glyphs and a matching source number."""
    from pypdfium2 import PdfiumError, raw

    text = document['text']
    for title in re.finditer(r'(?im)^[ \t]*(?:sources|notes and references|资料来源)[ \t]*$', text):
        if title.start() < len(text) // 2:
            continue
        numbers = [int(n) for n in re.findall(r'(?m)^[ \t]*(\d{1,4})[.)]?[ \t]+\S', text[title.end():])]
        labels = set(numbers)
        if numbers[:2] == [1, 2] and len(labels) >= 3:
            break
    else:
        return
    offsets = document['page_offsets']
    for index, at in enumerate(offsets):
        if at >= title.start():
            break
        page_end = offsets[index+1] if index+1 < len(offsets) else title.start()
        page_text = text[at:min(page_end, title.start())]
        candidates = [m for m in re.finditer(r'(?<=[.!?。！？’”])[ \t]*(?P<label>[0-9]{1,4})(?!\w|\.\d)', page_text)
                      if int(m['label']) in labels]
        if not candidates:
            continue
        try:
            with closing(pdf[index]) as page, closing(page.get_textpage()) as glyphs:
                raw_text = glyphs.get_text_range()
                matches = list(re.finditer(r'\S', raw_text))
                compact = ''.join(m[0] for m in matches)
                for m in candidates:
                    before = page_text[max(0, m.start()-36):m.start()]
                    if re.search(r'\d[.,]$', before):
                        continue
                    context = ''.join(before.split())[-18:]
                    if len(context) < 4:
                        continue
                    needle = context + m['label']
                    pos = compact.find(needle)
                    if pos < 0 or compact.find(needle, pos+1) >= 0:
                        continue
                    origin = pos + len(context)
                    def box(k):
                        char = raw.FPDFText_GetCharIndexFromTextIndex(glyphs, matches[k].start())
                        return glyphs.get_charbox(char) if char >= 0 else (0, 0, 0, 0)
                    normal = [box(k) for k in range(origin-5 if len(context) >= 5 else pos, origin)
                              if compact[k].isalpha()]
                    vert = [box(k) for k in range(origin, origin+len(m['label']))]
                    if len(normal) < 2:
                        continue
                    height = median(b[3]-b[1] for b in normal)
                    baseline = median(b[1] for b in normal)
                    if (height > 0 and vert[0][0] - box(origin-1)[2] < .8*height and
                            all(0 < b[3]-b[1] < .89*height and b[1] > baseline+.21*height for b in vert)):
                        document['annotations'].append(annotation(at+m.start('label'), at+m.end('label'), 'note_reference',
                                                                  'raised_digits_with_source', page=index+1))
        except (PdfiumError, ValueError, IndexError):
            continue


def reject_furniture_headings(document, layouts):
    """Remove fallback headings in proven running heads or in book back matter."""
    headings = document['headings']
    if not headings or headings[0]['basis'] != 'heading':
        return
    offsets = document['page_offsets']
    text = document['text']
    last = next((m.start() for m in re.finditer(r'(?m)^.*$', text)
                 if m.start() > len(text)*.7 and BACK.fullmatch(m[0])), len(text))
    rows = {}
    for index, layout in enumerate(layouts):
        for r in layout:
            relative = (r['y']-r['bottom']) / r['height']
            if 0 <= relative < .11 or .89 < relative <= 1:
                rows[offsets[index]+r['start']] = r
    furniture = [a for a in document['annotations'] if a['kind'] == 'running_header_footer']
    rejected = set()
    repeated = defaultdict(set)
    for h in headings:
        at = h['offset']
        partial = PART.match(h['title'])
        row = rows.get(at)
        if partial and row and re.search(r'\d{2,4}[gIl]?$', h['title']):
            repeated[title_key(partial[0])].add(bisect_right(offsets, at))
    for h in headings:
        at = h['offset']
        partial = PART.match(h['title'])
        if partial and at in rows and len(repeated[title_key(partial[0])]) >= 3 and re.search(r'\d{2,4}[gIl]?$', h['title']):
            document['annotations'].append(annotation(at, at+len(h['title']), 'running_header_footer', 'repeated_chapter_margin'))
            rejected.add(at)
    valid = [h for h in headings if h['offset'] < last and h['offset'] not in rejected
             and not any(a['start'] <= h['offset'] < a['end'] for a in furniture)]
    # If a chapter begins on a confirmed divider, earlier occurrences of that
    # same chapter number are directory material, even with a noisy OCR label.
    dividers = {}
    for h in valid:
        if re.fullmatch(r'第[一二三四五六七八九十0-9]+章', h['title']):
            index = bisect_right(offsets, h['offset'])-1
            fragment = layouts[index]
            if 2 <= len(fragment) <= 6 and any(.24 < (r['y']-r['bottom'])/r['height'] < .83
                                               and offsets[index]+r['start'] == h['offset'] for r in fragment):
                dividers.setdefault(h['title'], h['offset'])
    document['headings'] = [h for h in valid if not (m := PART.match(h['title'])) or
                            h['offset'] >= dividers.get(m[0], 0)]
    if not document['headings']:
        document['warnings'].append('No reliable body chapter boundaries / 未能可靠定位正文标题，将按字数分段')


def linked_web_addresses(document, reader):
    """Use a matching printed URI to recover continuations that look like prose."""
    from .document_urls import addresses

    pages = document['page_offsets']
    text = document['text']
    for index, (lo, hi) in enumerate(zip(pages, [*pages[1:], len(text)])):
        uris = set()
        for item in _link_annotations(reader.pages[index]):
            action = item['/A'] if '/A' in item else {}
            uri = action.get('/URI') if action.get('/S') == '/URI' else None
            if isinstance(uri, str) and 12 <= len(uri) <= 1024 and re.match(r'https?://', uri, re.I):
                uris.add(uri)
        if not uris:
            continue
        body = text[lo:hi]
        for a, _, part in addresses(body, pdf=True):
            for uri in uris:
                if not uri.startswith(part) or len(part) == len(uri):
                    continue
                pattern = r'[ \t\n]*'.join(map(re.escape, uri))
                match = re.match(pattern, body[a:a+len(uri)+64])
                if match:
                    document['annotations'].append(annotation(lo+a, lo+a+match.end(), 'url', 'matching_pdf_uri'))
                    break


def numbered_sections(document, layouts):
    """Recognize a continuous run only with a distinct recurring heading style."""
    if document['headings']:
        return
    groups = defaultdict(list)
    offsets = document['page_offsets']
    for index, lines in enumerate(page_lines(document)):
        styled = {row['start']: row for row in layouts[index]}
        typical = median((row['size'] for row in styled.values())) if styled else 0
        for offset, label in lines:
            match = re.fullmatch(r'([1-9][0-9]?)\.[ \t]+([\w][^。！？\n]{0,55})', label)
            row = styled.get(offset-offsets[index])
            if not (match and row and row['size'] > 1.12*typical and re.search(r'(?i)bold|heavy|black', row['font'])):
                continue
            if row['text'].rstrip() not in (match[1]+'.', label):
                continue
            groups[row['font'].split('+')[-1], round(row['size'], 1)].append((int(match[1]), offset, label))
    sequences = [markers for markers in groups.values()
                 if len(markers) >= 4 and [n for n, _, _ in markers] == list(range(1, len(markers)+1))]
    if len(sequences) == 1:
        document['headings'] = [dict(offset=offset, title=label, level=1, basis='heading')
                                for _, offset, label in sequences[0]]
        for match in re.finditer(r'(?im)^[ \t]*(参考文献|bibliography|references)[ \t]*$', document['text']):
            if match.start() > sequences[0][-1][1]:
                document['headings'].append(dict(offset=match.start(1), title=match[1], level=1, basis='heading'))
                break


def linked_pdf_notes(document, reader, pdf):
    """Resolve note blocks with matching forward and return links in the source."""
    from pypdfium2 import PdfiumError

    lines = page_lines(document)
    text = document['text']
    offsets = document['page_offsets']
    start = next((i for i, rows in enumerate(lines) if i > len(lines)//2 and
                  any(re.fullmatch(r'(?i)(?:footnotes?|脚注)', v) for _, v in rows[:6])), None)
    if start is None:
        return
    page_ids = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages) if p.indirect_reference}

    def marker_at(index, rect, *, definition=False):
        x0,x1 = sorted((float(rect[0]), float(rect[2])))
        y0,y1 = sorted((float(rect[1]), float(rect[3])))
        try:
            with closing(pdf[index]) as page, closing(page.get_textpage()) as glyphs:
                symbol = re.search(r'[*†‡]', glyphs.get_text_bounded(x0-1, y0-1, x1+1, y1+1))
                if not symbol:
                    return None
                row = glyphs.get_text_bounded(0, y0-1, page.get_width(), y1+1)
        except (PdfiumError, ValueError, IndexError):
            return None
        key = title_key(row)
        if len(key) < 4:
            return None
        marks = [at + m.start() for at,value in lines[index] if key in title_key(value) or title_key(value) in key
                 for m in re.finditer(re.escape(symbol[0]), value)
                 if not definition or m.start() == 0]
        return marks[0] if len(marks) == 1 else None

    by_page = {}
    for index in range(start, len(lines)):
        peers = [(rect, _target(dest, reader, page_ids)) for rect,dest in local_links(reader.pages[index])]
        definitions = []
        for rect, back in peers:
            if back is None or back >= start:
                continue
            mark = marker_at(index, rect, definition=True)
            if mark is None:
                continue
            if back not in by_page:
                by_page[back] = local_links(reader.pages[back])
            forward = [marker_at(back, ref) for ref,dest in by_page[back] if _target(dest, reader, page_ids) == index]
            candidates = [value for value in forward if value is not None]
            definitions.append((mark, candidates[0] if len(candidates) == 1 else None))
        starts = sorted({at for at,v in lines[index] if re.match(r'^(?:[*†‡]|第.{1,6}章脚注)', v)})
        page_end = offsets[index+1] if index+1 < len(offsets) else len(text)
        for mark, ref in definitions:
            end = next((at for at in starts if at > mark), page_end)
            while end > mark and text[end-1].isspace():
                end -= 1
            document['annotations'].append(annotation(mark, end, 'note_body', 'linked_pdf_footnote'))
            if ref is not None:
                document['annotations'].append(annotation(ref, ref+1, 'note_reference', 'linked_pdf_footnote'))
