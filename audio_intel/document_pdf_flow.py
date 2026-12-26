"""PDF v10 glyph reconciliation and shared paragraph geometry."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
import re
from statistics import median
import unicodedata

from .document_pdf_lines import RADICALS, key, normalize

_RADICAL = re.compile('[⺀-⻿]')
_SPACED = re.compile(r'(?:[\u3400-\u9fff] +){4}[\u3400-\u9fff]')
_CJK = r'[\u3400-\u9fff，。、？！：；“”‘’《》]'
_GAP = re.compile(fr'(?<={_CJK}) +(?={_CJK})')


def repair_glyphs(pdf, index, text, rows, warnings):
    """Correct uniquely matched lines before assigning global offsets."""
    from pypdfium2 import PdfiumError

    probe = normalize(re.sub('[⼀-⿟]', lambda m: unicodedata.normalize('NFKC', m[0]), text))
    if not _RADICAL.search(probe) and not _SPACED.search(probe):
        return text, rows
    candidates = defaultdict(list)
    if pdf is not None:
        try:
            with closing(pdf[index]) as page, closing(page.get_textpage()) as glyphs:
                for line in glyphs.get_text_bounded().splitlines():
                    candidates[key(line)].append(line)
        except (PdfiumError, ValueError, IndexError):
            pass
    removed = []
    chars = list(probe)
    uncertain = False
    for match in re.finditer(r'[^\n]+', probe):
        value = match[0]
        spaced = _SPACED.search(value)
        if not (spaced or _RADICAL.search(value)):
            continue
        alternatives = candidates.get(key(value), [])
        if len(alternatives) != 1:
            uncertain = True
            continue
        other = ''.join(alternatives[0].split())
        if len(other) != len(''.join(value.split())) or not re.search(r'[\u3400-\u9fff]', value):
            uncertain = True
            continue
        for (pos, c), original in zip(((p, c) for p, c in enumerate(value) if not c.isspace()), other):
            if _RADICAL.fullmatch(c):
                if c.translate(RADICALS) == original and original != c:
                    chars[match.start()+pos] = original
                else:
                    uncertain = True
        if spaced and not re.search(r'[=≤≥{};|]|\t', value):
            for gap in _GAP.finditer(value.translate(RADICALS)):
                removed.extend(range(match.start()+gap.start(), match.start()+gap.end()))
    if uncertain:
        warnings.append(f'Page {index+1}: check character spacing or radicals / 请核对汉字间距或偏旁')
    for at in removed:
        chars[at] = ''
    corrected = ''.join(chars)
    if corrected == text:
        return text, rows
    mapped = []
    for row in rows:
        a, b = (row[k] - bisect_left(removed, row[k]) for k in ('start', 'end'))
        mapped.append({**row, 'start': a, 'end': b, 'text': corrected[a:b]})
    return corrected, mapped


_ISOLATED = re.compile(r'(?m)^(?:(?:〔\d{1,4}〕|\d{1,4}(?: *年(?: *\d+ *月)?)?)[ \t]*\n){3,}')
_END = re.compile(r'[。！？.!?；;][”’」』]*(?:〔[^〕\n]{1,6}〕)+$')
_NON_PROSE = re.compile(r'[=≤≥{};|]|\t|^(?:[•▪◦]|\d+[.)、]\s)')
_HAN = re.compile(r'[\u3400-\u9fff]')
_CREDIT = re.compile(r'《[^》\n]+》|\d{4}\s*年|\s·\s|访谈|谈话|转载|刊载')


def _lines(value, runs, offset):
    """Keep raised marks in their text line without moving their original boxes."""
    cursor = 0
    for match in re.finditer(r'[^\n]+', value):
        first = cursor
        while cursor < len(runs) and runs[cursor]['start'] < match.end():
            cursor += 1
        pieces = runs[first:cursor]
        if not pieces or not match[0].strip():
            continue
        row = pieces[0]
        yield dict(start=offset+match.start(), end=offset+match.end(), value=match[0].rstrip(),
                   size=median(r['size'] for r in pieces), x=row['x'], y=row['y'], entry=row.get('entry'))


def _wrap(a, b, cross):
    if not (re.search(r'[\u3400-\u9fff，、]$', a['value']) and _HAN.match(b['value'])):
        return False
    em = max(a['size'], b['size'])
    return (em > 0 and abs(a['size']-b['size']) < em*.08 and abs(a['x']-b['x']) <= em
            and (cross or em < a['y']-b['y'] < 2.1*em)
            and not _NON_PROSE.search(a['value']) and not _NON_PROSE.search(b['value']))


def resolve_flow(document, pages):
    """Store soft wraps separately from text. Raw view and offsets stay lossless."""
    text, offsets = document['text'], document['page_offsets']
    margins = {a['start']: a for a in document['annotations']
               if a['kind'] in ('page_number', 'running_header_footer')}
    headings = {h['offset'] for h in document['headings']}
    cuts = {b['offset']: b['kind'] for b in document['boundaries']}
    joins, moves = [], []
    previous = None
    for index, (lo, hi, runs) in enumerate(zip(offsets, [*offsets[1:], len(text)], pages)):
        value = text[lo:hi]
        if _ISOLATED.search(value):
            document['warnings'].append(f'Page {index+1}: isolated labels or numbers / 连续编号或日期可能与正文分离')
        lines = [r for r in _lines(value, runs, lo) if r['start'] not in margins]
        if not lines:
            previous = None
            continue
        for pos, row in enumerate(lines):
            at = row['start']
            if previous and at not in headings and not row['entry']:
                a, b = previous, row
                cross = pos == 0
                gap = text[a['end']:at]
                same_page = gap.strip(' \t') == '\n'
                # Font differences alone are not paragraph evidence (OCR layers
                # often assign wildly different sizes to adjacent prose lines).
                credit = a if a['size'] < b['size'] else b
                em = max(a['size'], b['size'])
                if cross and (_END.search(a['value']) or
                              index == 1 and offsets[1] < 180 and not _wrap(a, b, True)):
                    cuts.setdefault(at, 'paragraph')
                elif (not cross and same_page and .5*em <= credit['size'] < .84*em
                      and a['y']-b['y'] > 1.9*em and min(len(a['value']), len(b['value'])) > 2
                      and len(credit['value']) <= 60 and _HAN.search(credit['value']) and _CREDIT.search(credit['value'])):
                    cuts.setdefault(at, 'paragraph')
                elif index == 0 and len(lines) <= 6 and a['y']-b['y'] > 3*em:
                    cuts.setdefault(at, 'paragraph')
                elif not cross and same_page and len(a['value']) >= 12 and _wrap(a, b, False):
                    if (len(lines) <= 8 or pos == 1) and cuts.get(at) == 'paragraph' and a['size'] == b['size']:
                        del cuts[at]
                    if at not in cuts:
                        joins.append(a['end']+gap.index('\n'))
                elif cross and at not in cuts and _wrap(a, b, True):
                    start = a['end'] + len(gap) - len(gap.lstrip())
                    item = margins.get(start)
                    if item and item['end'] <= at and not text[item['end']:at].strip():
                        joins.extend(k for k in range(a['end'], at) if text[k] == '\n')
                        moves.append((item, at))
            previous = row
    document['pdf_joins'] = joins
    ordered = sorted(cuts)
    document['boundaries'] = [dict(offset=at, kind=cuts[at]) for at in ordered]
    document['display_moves'] = [
        dict(item, destination=ordered[j] if (j := bisect_right(ordered, at)) < len(ordered) else len(text))
        for item, at in moves]
