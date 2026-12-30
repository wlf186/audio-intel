"""Recover flattened EPUB endnotes without modifying canonical text."""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict

from .document_narration import annotation

_NOTES = re.compile(r'注释|脚注|尾注|(?:end|foot)?notes?', re.I)
_CHAPTER = re.compile(r'^(?:第([0-9]{1,4}|[一二三四五六七八九十]{1,3})章|(?:chapter\s+)?([0-9]{1,4})[.:、．\s])', re.I)
_ROW = re.compile(r'([1-9][0-9]{0,3})[.)、．]?\s+(.+)', re.S)
_MARK = re.compile(r'[。！？][”’」』）)]*[ \t]*([1-9][0-9]{0,3})(?!\d)')
# Do not turn a measurement, date, enumerator or expression into a citation.
_VALUE = re.compile(r'(?:[.,，]\d|[.、:：%％+\-×÷=/~～—]|年|月|日|号|世纪|岁|万|亿|千|百|'
                    r'元|美元|小时|分钟|秒|公里|米|公斤|克|公分|吨|倍|分之|点|章|节|页|天|周|家|枚|只|头|座|辆|人(?!类)|次|个(?!性化)|项|种|件|本|位|名|[a-zA-Z])')


def _number(value: str) -> int:
    if value.isdecimal():
        return int(value)
    digits = '零一二三四五六七八九'
    left, tens, right = value.partition('十')
    if tens and len(left) <= 1 and len(right) <= 1 and (not right or right in digits):
        return 10 * (digits.index(left) if left else 1) + (digits.index(right) if right else 0)
    return digits.index(value) if len(value) == 1 and value in digits else -1


def _candidates(text: str, start: int, end: int, numbers: set[int]) -> list[tuple[int, int, int]]:
    matches = []
    for m in _MARK.finditer(text, start, end):
        number = int(m[1])
        if number not in numbers:
            continue
        tail = text[m.end():min(end, m.end()+24)].lstrip(' \t')
        if not _VALUE.match(tail) and not re.match(r'[。，；！？)）]', tail):
            matches.append((number, *m.span(1)))
    return matches


def recover(text: str, headings: list[dict], items: dict, links: dict, anchors: dict,
            annotations: list[dict], printed: set[int]) -> list[tuple[int, int, str]]:
    """Use explicit links first. Infer plain markers only for complete, unique runs."""
    heads = sorted(headings, key=lambda h: h['offset'])
    starts = sorted(items)
    known = sorted(a["start"] for a in annotations if a["kind"] == "note_body")
    chapters = defaultdict(list)
    groups = defaultdict(list)
    risks = []
    linked = defaultdict(list)
    for at, (target, label, end) in links.items():
        dest = anchors.get(target)
        if dest is not None and at < dest:
            linked[dest].append((at, end, label))

    def body(low: int, high: int, *, heading: bool = False) -> None:
        reason = 'epub_note_heading' if heading else 'epub_note_item'
        annotations.append(annotation(low, high, 'note_body', reason))

    def pair(lo: int, hi: int, row: tuple[int, int]) -> None:
        annotations.append(annotation(lo, hi, 'note_reference', 'epub_item_reference',
                                      target_start=row[0], target_end=row[1]))

    # Bound a notes section by its structural peer, including any nested headings.
    limit = 0
    for i, h in enumerate(heads):
        low = h['offset']
        if low < limit:
            continue
        title = h['title'].strip()
        if not _NOTES.fullmatch(title):
            match = _CHAPTER.match(title)
            if match:
                chapters[_number(match[1] or match[2])].append(
                    (low, heads[i+1]['offset'] if i+1 < len(heads) else len(text)))
            continue
        limit = next((heads[j]['offset'] for j in range(i+1, len(heads))
                      if heads[j]['level'] <= h['level'] and heads[j]['offset'] > low), len(text))
        rows = starts[bisect_left(starts, low):bisect_left(starts, limit)]
        if not rows:
            if bisect_left(known, limit) > bisect_left(known, low):
                continue
            # An unstyled run is evidence for a hint, never enough to remove prose.
            numbered = list(re.finditer(r'(?m)^[ \t]*([1-9][0-9]{0,3})[.)、．]?[ \t]+\S[^\n]*', text[low:limit]))
            if any(int(a[1])+1 == int(b[1]) for a, b in zip(numbered, numbered[1:])):
                risks.extend((low+m.start(), low+m.end(), 'note_body') for m in numbered
                             if low+m.start(1) not in printed)
            continue
        values = [text[p:items[p]].strip() for p in rows]
        matches = [None if p in printed else _ROW.fullmatch(value) for p, value in zip(rows, values)]
        current = None
        accepted = set()
        local_groups = []
        for j, p in enumerate(rows):
            row = p, items[p]
            refs = [(a, b) for a, b, label in linked.get(p, [])
                    if a < low and re.match(re.escape(label)+r'(?:\s|[.)、])', values[j])]
            if refs:
                for a, b in refs:
                    pair(a, b, row)
                body(*row)
                accepted.add(row)
                continue
            m = matches[j]
            if not m:
                current = None
                continue
            number = int(m[1])
            following = matches[j+1] if j+1 < len(matches) else None
            if (number in chapters and following and following[1] == '1'
                    and len(m[2]) <= 80 and not re.search(r'[。，；,;!?]', m[2])):
                current = []
                groups[number].append(current)
                local_groups.append(current)
                current.append((0, row))
            elif current is not None:
                current.append((number, row))
        # Only suppress a heading when all other content is accounted for.
        for group in local_groups:
            if len(group) < 2 or any(n != k for k, (n, _) in enumerate(group)):
                continue
            for n, row in group:
                body(*row, heading=n == 0)
                accepted.add(row)
        prefix = text[low:rows[0]].strip()
        if len(accepted) == len(rows) and prefix == title:
            body(low, rows[0], heading=True)
        elif any(a and b and int(a[1])+1 == int(b[1]) for a, b in zip(matches, matches[1:])) or accepted:
            risks.extend((p, items[p], 'note_body') for p in rows if p not in printed and (p, items[p]) not in accepted)

    corroborated = any(len(runs) == 1 and len(runs[0]) >= 3
                       and all(n == k for k, (n, _) in enumerate(runs[0]))
                       for runs in groups.values())
    for chapter, runs in groups.items():
        if len(chapters[chapter]) != 1 or len(runs) != 1:
            continue
        entries = runs[0][1:]
        labels = [n for n, _ in entries]
        if not labels:
            continue
        candidates = [entry for entry in _candidates(text, *chapters[chapter][0], set(labels))
                      if entry[1] not in printed]
        # A lone number needs corroboration from another chapter with a full run.
        if (labels != list(range(1, len(entries)+1)) or [m[0] for m in candidates] != labels
                or (len(labels) == 1 and not corroborated)):
            risks.extend((a, b, 'note_reference') for _, a, b in candidates)
            continue
        for (_, a, b), (_, row) in zip(candidates, entries):
            pair(a, b, row)
    return risks
