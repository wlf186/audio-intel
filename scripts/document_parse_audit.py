"""Read-only evidence for document regressions, independent of layout repair rules."""
from __future__ import annotations

import ctypes
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import closing
from itertools import islice
from pathlib import Path

import pypdfium2 as pdf
from pypdfium2 import raw

from audio_intel.document_narration import chunks_for, options_for, skipped_ranges
from audio_intel.document_pdf_lines import key
from audio_intel.document_text import segment
from audio_intel.tts_text import split_text


MARKER = re.compile(r'〔(?:\d{1,4}|[\u3400-\u9fff]{1,4})〕|\[\d{1,4}\]')
DETACHED = re.compile(r'(?:\d{1,4}|〔\d+〕|\d{4}年(?:\d+月|[春夏秋冬])?)')
SPACED = re.compile(r'(?:[\u3400-\u9fff][ \t]+){5}[\u3400-\u9fff]')
PLAIN_DIGITS = str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉', '01234567890123456789')


def _link_labels(doc: pdf.PdfDocument, page: pdf.PdfPage, text: pdf.PdfTextPage) -> Iterator[tuple[str, str]]:
    """Read rectangles directly from PDFium, without relying on the parser's row matching."""
    index = ctypes.c_int()
    link = raw.FPDF_LINK()
    rect = raw.FS_RECTF()
    width = page.get_width()
    while raw.FPDFLink_Enumerate(page, ctypes.byref(index), ctypes.byref(link)):
        dest = raw.FPDFLink_GetDest(doc, link)
        if not dest:
            action = raw.FPDFLink_GetAction(link)
            if action:
                dest = raw.FPDFAction_GetDest(doc, action)
        if not dest or not raw.FPDFLink_GetAnnotRect(link, ctypes.byref(rect)):
            continue
        target = raw.FPDFDest_GetDestPageIndex(doc, dest) + 1
        if not 1 <= target <= len(doc):
            continue
        if rect.right - rect.left < width * .3:
            label = ''.join(text.get_text_bounded(rect.left, rect.bottom, rect.right, rect.top).split())
            if MARKER.fullmatch(label):
                yield 'markers', label
        if rect.right > width * .80:
            # A contents link can enclose both the title and the locator column.
            label = text.get_text_bounded(max(rect.left, width * .80), rect.bottom, rect.right, rect.top)
            if label.strip() == str(target):
                yield 'locators', str(target)


def _row_prefixes(page: pdf.PdfPage, text: pdf.PdfTextPage) -> Iterator[str]:
    """Sample label/body pairs by physical baseline, independently of content-stream order."""
    width = page.get_width()
    for symbol in ('年', '〔'):
        with closing(text.search(symbol)) as search:
            while match := search.get_next():
                x, bottom, _, top = text.get_charbox(match[0])
                if x > width * .23:
                    continue
                row = text.get_text_bounded(0, bottom, width, top).splitlines()
                if len(row) != 2 or not DETACHED.fullmatch(compact(row[0])):
                    continue
                body = key(row[1])
                if len(body) >= 4:
                    yield compact(row[0]) + body[:6]


def _isolated_paths(page: pdf.PdfPage, text: pdf.PdfTextPage) -> bool:
    """Flag a central, text-free band of vector paths even if both versions missed it."""
    width, height = page.get_size()
    paths = page.get_objects([raw.FPDF_PAGEOBJ_PATH], max_depth=0)
    boxes = [box for obj in islice(paths, 1000) if
             (box := obj.get_bounds())[1] > .18 * height and box[3] < .82 * height]
    if not boxes:
        return False
    left, bottom = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, top = max(b[2] for b in boxes), max(b[3] for b in boxes)
    return (right - left > width * .25 and top - bottom > height * .09
            and not text.get_text_bounded(left, bottom, right, top).strip())


def source_evidence(source: Path) -> dict:
    """Retain page numbers and label counts only. Never log link targets or source text."""
    data = {'markers': defaultdict(Counter), 'locators': defaultdict(Counter), 'artwork': set(), 'rows': {}}
    if source.suffix.lower() == '.pdf':
        with pdf.PdfDocument(source) as doc:
            data['pages'] = len(doc)
            for index in range(len(doc)):
                with closing(doc[index]) as page, closing(page.get_textpage()) as text:
                    for kind, label in _link_labels(doc, page, text):
                        data[kind][index+1][label] += 1
                    original = text.get_text_bounded()
                    if len(original) <= 200 and _isolated_paths(page, text):
                        data['artwork'].add(index+1)
                    if original.count('年') >= 3 or original.count('〔') >= 3:
                        pairs = list(_row_prefixes(page, text))
                        if len(pairs) >= 3:
                            data['rows'][index+1] = pairs
    return data


def compact(text: str) -> str:
    return ''.join(text.split())


def page_ranges(d: dict) -> Iterator[tuple[int, int]]:
    offsets = d.get('page_offsets') or [0]
    for i, start in enumerate(offsets):
        yield start, offsets[i+1] if i+1 < len(offsets) else len(d['text'])


def _suspect_columns(text: str) -> bool:
    run = 0
    for line in text.splitlines():
        run = run + 1 if DETACHED.fullmatch(compact(line)) else 0
        if run >= 3:
            return True
    return False


def _check_layout(d: dict, images: list[dict], evidence: dict, skipped: list, risks: dict) -> None:
    by_page = {bisect_right(d['page_offsets'], a['offset']) for a in images}
    risks['missing_artwork'].update(evidence['artwork'] - by_page)
    # A page number or citation can contain the same digits as a missed locator.
    locators = defaultdict(Counter)
    for item in d.get('annotations', []):
        if item['kind'] == 'toc_locator':
            page = bisect_right(d['page_offsets'], item['start'])
            locators[page][compact(d['text'][item['start']:item['end']])] += 1
    cursor = 0
    for page, (start, end) in enumerate(page_ranges(d), 1):
        text = d['text'][start:end]
        if _suspect_columns(text):
            risks['detached_labels'].add(page)
        if re.search('[⺀-⻿]', text):
            risks['radicals'].add(page)
        if SPACED.search(text):
            risks['spaced_han'].add(page)
        if pairs := evidence.get('rows', {}).get(page):
            normalized = key(text)
            if any(prefix not in normalized for prefix in pairs):
                risks['label_body_mismatch'].add(page)
        while cursor < len(skipped) and skipped[cursor][1] <= start:
            cursor += 1
        suppressed = Counter()
        for i in range(cursor, len(skipped)):
            a, b = skipped[i]
            if a >= end:
                break
            value = d['text'][max(a, start):min(b, end)]
            suppressed.update(MARKER.findall(value))
            suppressed.update(re.findall(r'\d{1,4}', value))
        if evidence['markers'].get(page, Counter()) - suppressed:
            risks['unresolved_linked_markers'].add(page)
        if evidence['locators'].get(page, Counter()) - (locators.get(page, Counter()) & suppressed):
            risks['unresolved_linked_locators'].add(page)


def summary(d: dict, images: list[dict], evidence: dict) -> dict:
    sections = segment(d)['sections']
    options = options_for(d, None)
    sizes = Counter()
    risks = defaultdict(set)
    errors = []
    numeric = 0
    if options:
        skipped = skipped_ranges(d, options)
        offsets = d.get('page_offsets') or [0]
        for section in sections:
            start, end = section['start'], section['end']
            chunks = chunks_for(d, section, options, split_text)
            for chunk in chunks:
                sizes[len(chunk['text'])] += 1
                if re.fullmatch(r'[〔〕\d\s]+', chunk['text']):
                    numeric += 1
                    risks['numeric_chunks'].add(bisect_right(offsets, chunk['source_start']))
            # Compare actual speech order to the retained text less explicit skip ranges.
            # Formula scripts may intentionally turn a normal digit into a raised one.
            expected = []
            cursor = start
            for a, b in skipped:
                if a >= end:
                    break
                if b > cursor:
                    expected.append(d['text'][cursor:max(cursor, a)])
                    cursor = min(b, end)
            expected.append(d['text'][cursor:end])
            spoken = compact(''.join(c['text'] for c in chunks))
            if spoken.translate(PLAIN_DIGITS) != compact(''.join(expected)).translate(PLAIN_DIGITS):
                errors.append(f"speech_order_section_{section['index']}")
        if 'pages' in evidence:
            if len(d.get('page_offsets', [])) != evidence['pages']:
                errors.append('source_page_count')
            _check_layout(d, images, evidence, skipped, risks)
    return dict(version=d.get('version'), chars=len(d['text']), headings=len(d['headings']), sections=len(sections),
                paragraphs=len(d.get('boundaries', [])), chunks=sum(sizes.values()), single=sizes[1],
                annotations=Counter(a['kind'] for a in d.get('annotations', [])), images=len(images),
                styles=len(d.get('inline_styles', [])), warnings=len(d['warnings']), numeric_chunks=numeric,
                risk_pages={key: sorted(pages) for key, pages in risks.items() if pages}, errors=errors)
