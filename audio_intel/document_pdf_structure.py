"""Recover printed PDF contents and superscripts in canonical text coordinates."""
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from difflib import SequenceMatcher
import re
from statistics import median

from .document_narration import annotation

CONTENTS = re.compile(r'(?i)(?:目录|contents|table of contents)')
LOCATOR = re.compile(r'(?P<gap>\s+|[.…·]{2,})(?P<number>[0-9](?:[ \t]*[0-9]){0,3})\s*$')
PART = re.compile(r'(?i)^(?:part\s*[ivxlcdm0-9]+\b|第[一二三四五六七八九十0-9]+[部分章卷])')
CHAPTER_LABEL = re.compile(r'(?i)^chapter\s+(?:\d+|[ivxlcdm]+)\s*[:.]\s*(\S.+)$')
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
        if selected and not active:
            break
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


def linked_contents_locators(reader, contents, lines, layouts, offsets):
    """Use the row hyperlink to distinguish title digits from the locator column."""
    if not contents:
        return
    last = max(contents)
    page_ids = {p.indirect_reference.idnum: i for i, p in enumerate(reader.pages) if p.indirect_reference}
    for index, (ordered, _) in contents.items():
        if ordered:
            continue
        links = [(rect, _target(dest, reader, page_ids)) for rect, dest in local_links(reader.pages[index])]
        links = [(rect, target) for rect, target in links if target is not None and target > last]
        if len(links) < 3:
            continue
        for at, label in lines[index]:
            match = re.search(r'(?:[ \t]{3,}|(?:[.…·][ \t]*){2,})(?:[0-9]{1,4}|[ivxlcdm]{1,8})$', label, re.I)
            if not match or not any(ch.isalpha() for ch in label[:match.start()]):
                continue
            rows = [r for r in layouts[index] if at <= offsets[index]+r['start'] < at+len(label)]
            targets = {target for rect, target in links
                       if any(min(rect[1], rect[3])-2 <= r['y'] <= max(rect[1], rect[3])+2 for r in rows)}
            if len(targets) == 1:
                yield annotation(at+match.start(), at+match.end(), 'toc_locator', 'linked_contents_locator',
                                 page=index+1)


def chapter_destination(label, target, lines, last_toc):
    """Allow minor OCR differences when the printed locator already narrows the page."""
    match = CHAPTER_LABEL.fullmatch(label)
    if match is None:
        return None
    key = title_key(match[1])
    if len(key) < 12:
        return None
    matches = []
    for index in range(max(last_toc+1, target-2), min(len(lines), target+3)):
        rows = lines[index][:5]
        for j, (at, value) in enumerate(rows[:3]):
            if not re.fullmatch(r'chapter[ivxlcdm0-9]+', title_key(value)):
                continue
            words = ''
            for _, value in rows[j+1:]:
                words += title_key(value)
                if SequenceMatcher(None, key, words, autojunk=False).ratio() >= .91:
                    matches.append(at)
                    break
    return matches[0] if len(set(matches)) == 1 else None


def recover_contents(document, layouts, reader):
    lines = page_lines(document)
    toc = contents_pages(lines, layouts, reader)
    physical = document['page_offsets']
    if not toc:
        return
    last_toc = max(toc)
    front_stop = next((i for i in range(last_toc + 1, min(len(lines), last_toc + 8))
                       if any(re.fullmatch(r'(?i)overview|list of illustrations', label) for _, label in lines[i][:3])), None)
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
                at_body = chapter_destination(label, target, lines, last_toc)
                if at_body is not None:
                    found.append((at_body, label, 1))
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
                if len(target) == 1 and (front_stop is None or next(iter(target)) < front_stop or
                                         len(lines[next(iter(target))]) <= 5):
                    found.append((min(next(iter(target.values()))), label, 1))

    accepted = {at: (label, level) for at, label, level in sorted(found, key=lambda item: -item[2])}
    if len(accepted) >= 3:
        verified = [{'offset': at, 'title': label[:200], 'level': level, 'basis': 'toc'}
                    for at, (label, level) in sorted(accepted.items())]
        titles = {title_key(h['title']) for h in verified}
        added = [h for h in document['headings'] if h.get('layout_verified')
                 and h['offset'] not in accepted and title_key(h['title']) not in titles]
        document['headings'] = sorted([*verified, *added], key=lambda h: h['offset'])
    else:
        document['warnings'].append('Printed directory could not be fully resolved / 印刷目录部分条目无法可靠定位')


_LAYOUT_MARKS = frozenset('\u0002\u00ad\u200b\ufeff\ufffe\ufe0e\ufe0f')
_REFERENCE_PUNCTUATION = frozenset('.!?。！？’”\'"…,)）]】')
_REFERENCE_NUMBER = re.compile(r'(?<![0-9])[0-9]{1,4}(?![0-9])')
_FORMULA_END = re.compile(r'[=+×÷^√∑∫]\w{0,6}$')


def _reference_chars(text):
    """Return comparable characters, retaining their offsets in the input."""
    breaks = {m.start() for m in re.finditer(r'-[ \t]*\r?\n(?=[ \t]*[A-Za-z])', text)}
    return [(i, c) for i, c in enumerate(text) if i not in breaks and c not in _LAYOUT_MARKS and not c.isspace()]


def _reference_offset(raw_text, start, end, canonical):
    for radius in (18, 12, 8, 5):
        lo, hi = max(0, start-radius), min(len(raw_text), end+radius)
        key = raw_text[lo:hi]
        if len(key) < end-start+4:
            continue
        pos = canonical.find(key)
        if pos >= 0 and canonical.find(key, pos+1) < 0:
            return pos+start-lo
    return None


def _glyph_geometry(glyphs, chars):
    from ctypes import byref, c_double
    from functools import lru_cache

    from pypdfium2 import raw

    @lru_cache(maxsize=None)
    def glyph(k):
        ix = raw.FPDFText_GetCharIndexFromTextIndex(glyphs, chars[k][0])
        x, y, matrix = c_double(), c_double(), raw.FS_MATRIX()
        if (ix < 0 or not raw.FPDFText_GetCharOrigin(glyphs, ix, byref(x), byref(y))
                or not raw.FPDFText_GetMatrix(glyphs, ix, matrix)):
            return None
        em = raw.FPDFText_GetFontSize(glyphs, ix) * (matrix.c**2 + matrix.d**2)**.5
        left, _, right, _ = glyphs.get_charbox(ix)
        return x.value, y.value, em, left, right

    return glyph


def _raised_reference_glyphs(glyphs, text, compact, chars):
    from bisect import bisect_left

    glyph = _glyph_geometry(glyphs, chars)
    offsets = [at for at, _ in chars]
    for match in _REFERENCE_NUMBER.finditer(text):
        start = bisect_left(offsets, match.start())
        end = start + len(match[0])
        if not start or _FORMULA_END.search(compact[max(0, start-9):start]):
            continue
        preceding = glyph(start-1)
        if not preceding or preceding[2] <= 0:
            continue
        baseline, em, right = preceding[1], preceding[2], preceding[4]
        nums = [glyph(k) for k in range(start, end)]
        if (any(g is None or not .16*em <= g[1]-baseline <= .85*em or not 0 < g[2] < .85*em
                for g in nums) or not -.13*em <= nums[0][3]-right <= .8*em):
            continue
        yield start, end, int(match[0]), compact[start-1] in _REFERENCE_PUNCTUATION


def math_scripts(document, pdf):
    """Keep scripts only when a formula and a matching glyph baseline corroborate them."""
    from bisect import bisect_left
    from pypdfium2 import PdfiumError

    formula = re.compile(r'[=≤≥≡≈]\s*[-+−]?(?:\d|[A-Za-z]{1,3}(?=[\d( +*/−^-]))')
    scripts = re.compile(r'(?<![A-Za-z])[A-Za-z]{1,3}(\d{1,3})(?![A-Za-z\d])')
    text = document['text']
    offsets = document['page_offsets']
    styles = document.setdefault('inline_styles', [])
    for i, (low, high) in enumerate(zip(offsets, [*offsets[1:], len(text)])):
        source = text[low:high]
        if not formula.search(source):
            continue
        source_map = _reference_chars(source)
        canonical = ''.join(char for _, char in source_map)
        try:
            with closing(pdf[i]) as page, closing(page.get_textpage()) as glyphs:
                raw = glyphs.get_text_range()
                chars = _reference_chars(raw)
                compact = ''.join(c for _, c in chars)
                raw_offsets = [at for at, _ in chars]
                glyph = _glyph_geometry(glyphs, chars)
                for match in scripts.finditer(raw):
                    start = bisect_left(raw_offsets, match.start(1))
                    end = start + len(match[1])
                    previous = glyph(start-1) if start else None
                    numbers = [glyph(k) for k in range(start, end)]
                    if not previous or any(g is None for g in numbers):
                        continue
                    _, baseline, size, _, right = previous
                    displacement = (numbers[0][1]-baseline)/max(1, size)
                    if (not .16 <= abs(displacement) <= .85 or
                            not -.15*size <= numbers[0][3]-right <= .55*size or
                            any(not 0 < g[2] < .85*size or abs(g[1]-numbers[0][1]) > .1*size for g in numbers)):
                        continue
                    at = _reference_offset(compact, start, end, canonical)
                    if at is None:
                        continue
                    a, b = source_map[at][0], source_map[at+end-start-1][0]+1
                    line_start = source.rfind('\n', 0, a)+1
                    line_end = source.find('\n', b)
                    line_end = len(source) if line_end < 0 else line_end
                    # The glyph stream can insert a break after every script.
                    # The canonical line often retains the entire equation.
                    if source[a:b] == match[1] and formula.search(source, line_start, line_end):
                        styles.append(annotation(low+a, low+b, 'sup' if displacement > 0 else 'sub',
                                                 'formula_glyph_baseline'))
        except (PdfiumError, ValueError, IndexError):
            continue


def superscript_references(document, pdf):
    """Corroborate small, raised glyphs with reference numbering and exact source offsets."""
    from pypdfium2 import PdfiumError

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
    offered = {}
    for index, at in enumerate(offsets):
        if at >= title.start():
            break
        page_end = offsets[index+1] if index+1 < len(offsets) else title.start()
        page_text = text[at:min(page_end, title.start())]
        if not re.search(r'[0-9]', page_text):
            continue
        source = _reference_chars(page_text)
        canonical = ''.join(c for _, c in source)
        try:
            with closing(pdf[index]) as page, closing(page.get_textpage()) as glyphs:
                raw_text = glyphs.get_text_range()
                chars = _reference_chars(raw_text)
                compact = ''.join(c for _, c in chars)
                for start, end, number, punctuated in _raised_reference_glyphs(glyphs, raw_text, compact, chars):
                    if number not in labels:
                        continue
                    pos = _reference_offset(compact, start, end, canonical)
                    if pos is None:
                        continue
                    low = source[pos][0]
                    high = source[pos+end-start-1][0]+1
                    if not re.fullmatch(r'[0-9]+', page_text[low:high]):
                        continue
                    offered[at+low] = (at+high, index+1, number, punctuated)
        except (PdfiumError, ValueError, IndexError):
            continue
    confirmed = {number: at for at, (_,_,number,punctuated) in offered.items() if punctuated}
    for at, (end, page, number, punctuated) in sorted(offered.items()):
        if not punctuated:
            left, right = confirmed.get(number-1), confirmed.get(number+1)
            if not (number not in confirmed and (
                    left is not None and right is not None and left < at < right
                    or number == 1 and right is not None and at < right
                    or number == max(labels) and left is not None and left < at)):
                continue
        document['annotations'].append(annotation(at, end, 'note_reference', 'raised_digits_with_source', page=page))


def warn_unlinked_chapter_notes(document):
    if any(a['kind'] == 'note_reference' for a in document['annotations']):
        return
    text = document['text']
    for title in re.compile(r'(?im)^[ \t]*no[ \t]*tes[ \t]*$').finditer(text, len(text)//2):
        tail = text[title.end():title.end()+12000]
        starts = re.findall(r'(?m)^1[. \t]+[^\d\n][^\n]*\n(?:(?!^1[. \t]).*\n){0,8}?^2[. \t]+[^\d\n]', tail)
        if len(starts) >= 2:
            document['warnings'].append('Chapter endnote links need review / 分章尾注的正文引用需核对')
            break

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


def recover_layout_headings(document, layouts, reader):
    """Recognize consistent chapter openings even when the PDF has no outline."""
    if any(h['basis'] == 'toc' for h in document['headings']):
        return
    lines = page_lines(document)
    contents = contents_pages(lines, layouts, reader)
    first_body = max(contents, default=-1)+1
    chapter = re.compile(r'(?i)chapter\s+([0-9]+|[ivxlcdm]+)(?:\s*[:.]\s*.*)?$')
    openings = {}
    essays = []
    for i in range(first_body, len(lines)):
        geometry = {r['start']: r for r in layouts[i]}
        page_start = document['page_offsets'][i]
        for pos, (at, label) in enumerate(lines[i][:5]):
            row = geometry.get(at-page_start)
            if row is None or len(lines[i]) <= pos+2:
                continue
            y = (row['y']-row['bottom']) / row['height']
            if not .58 < y < .98:
                continue
            if (match := chapter.fullmatch(label)) and len(label) <= 120:
                if not label.endswith((':', '.')) or len(lines[i][pos+1][1].split()) <= 6:
                    openings.setdefault(match[1].casefold(), []).append((at, label))
            if pos == 0 and re.fullmatch(r'\d{1,2}', label) and .82 < y < .93:
                (_, author), (title_at, title) = lines[i][1:3]
                title_row = geometry.get(title_at-page_start)
                if (title_row and 2 <= len(author.split()) <= 6 and 3 <= len(title) <= 90
                        and not author.endswith(('.', ':')) and not title.endswith(('.', ',', ';'))
                        and .06 < (row['y']-title_row['y']) / row['height'] < .23):
                    previous = title_row
                    for more_at, continuation in lines[i][3:7]:
                        more = geometry.get(more_at-page_start)
                        gap = (previous['y']-more['y'])/row['height'] if more else 0
                        if (len(title)+len(continuation) >= 120 or len(continuation) > 48
                                or not .01 <= gap <= (.055 if title.endswith(':') else .033)):
                            break
                        title += ' '+continuation
                        previous = more
                    essays.append((int(label), title_at, title))
    found = [items[0] for items in openings.values() if len(items) == 1]
    sequence = []
    for number, at, title in essays:
        prior = sequence[-1][0] if sequence else 0
        if number == prior+1 or (len(sequence) >= 4 and prior < number <= prior+3):
            sequence.append((number, at, title))
    if len(sequence) >= 4:
        found.extend((at, title) for _, at, title in sequence)
    if len(found) < 3:
        return
    validated = {at: dict(offset=at, title=title, level=1, basis='heading', layout_verified=True) for at, title in found}
    for h in document['headings']:
        if h['offset'] not in validated and not re.match(r'(?i)^chapter\s+(?:\d+|[ivxlcdm]+)\b', h['title']):
            validated[h['offset']] = h
    document['headings'] = sorted(validated.values(), key=lambda h: h['offset'])
    document['warnings'] = [w for w in document['warnings'] if not w.startswith('No reliable body chapter boundaries')]


def warn_printed_page_gaps(document, layouts):
    """Report jumps bracketed by consistent printed page numbers on both sides."""
    pages = {}
    for index, rows in enumerate(layouts):
        numbers = set()
        for row in rows:
            value = row['text'].strip()
            if (row['y']-row['bottom']) / row['height'] >= .09:
                continue
            match = re.fullmatch(r'(?:(\d{1,4})\s+\D.{5,}|\D.{5,}\s+(\d{1,4})|(\d{1,4}))', value)
            if match:
                numbers.add(int(next(n for n in match.groups() if n is not None)))
        if len(numbers) == 1:
            pages[index] = numbers.pop()
    for index, number in pages.items():
        following = pages.get(index+1)
        if (following is None or following <= number+4 or following > 2*number
                or sum(pages.get(index-i) == number-i for i in range(1, 5)) < 2
                or sum(pages.get(index+1+i) == following+i for i in range(1, 5)) < 2):
            continue
        document['warnings'].append(f"Printed page numbers jump from {number} to {following} at PDF pages "
                                    f"{index+1}–{index+2} / 原件印刷页码跳号，请核对原件")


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
        if not key:
            return None
        marks = [at + m.start() for at,value in lines[index]
                 if (key == title_key(value) or len(key) >= 4 and (key in title_key(value) or title_key(value) in key))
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
