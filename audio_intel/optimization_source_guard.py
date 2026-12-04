"""Narrow Chinese claim checks for source-bound edits and derived insights."""
from __future__ import annotations

import re


# Only compare the same named measure. A different measure in the next clause
# can legitimately move in the opposite direction.
DIRECTION = re.compile(
    r'(?P<metric>准确率|错误率|成功率|失败率|通过率|召回率|覆盖率|利用率|成本|价格|速度|温度|效率|性能)'
    r'(?:将会|必须|至少|应该|需要|有所|会|将|要|在|有|应|能|再|明显|继续|持续|保持)*'
    r'(?P<negative>不再|没有|不会|不应|不能|不|未)?'
    r'(?P<change>上升|上涨|提高|升高|提升|增加|下降|下跌|降低|减少)'
)
UP = {'上升', '上涨', '提高', '升高', '提升', '增加'}
CLAUSE_BREAK = re.compile(r'[，,。！？!?；;\n]+')
NUMBER = r'[零〇一二两三四五六七八九十百千万亿\d]+'
AMOUNT = re.compile(NUMBER + r'(?:页|份|次|天|个|套|项)')
SUGGEST = re.compile(r'要不|不妨|是不是|要不要|可不可以|是否')
PROHIBIT = re.compile(r'禁止|不准|不得|不能只|必须只')
HEDGE = re.compile(r'应该|可能|也许|好像|大概|据说|听说|传闻|据称|不确定|不清楚|估计|或许|预计|推测|吧')
HEARSAY = re.compile(r'据说|听说|传闻|据称')
ACTOR = re.compile(r'(?:公司|团队|机构|学校|厂商|部门|企业)')
FUTURE = re.compile(r'(?:就|也)?(?:将|会)(?:再|来|去)?(?P<verb>过来|到达|抵达|返回|回来|出发|参加|前往|出席)')
GAP = re.compile('(' + NUMBER + r'就能)\s*[，,。；;]')
DEVELOP = re.compile(r'开发|研发|研制|制作|搞的')


def direction_sign(match: re.Match) -> tuple[bool, bool]:
    return match['change'] in UP, bool(match['negative'])


def conflict(source: str, draft: str) -> tuple[str, str, str] | None:
    """Find concrete evidence of a scoped reversal or newly completed claim.

    Return exact quotes for diagnostics. Absence of a match gives no positive
    judgment about the candidate and must never substitute for model review.
    """
    if source == draft:
        return None
    origin = list(DIRECTION.finditer(source))
    for after in DIRECTION.finditer(draft):
        before = [m for m in origin if m['metric'] == after['metric']]
        if len({direction_sign(m) for m in before}) == 1:
            old_up, old_neg = direction_sign(before[0])
            new_up, new_neg = direction_sign(after)
            if old_up != new_up and not old_neg and not new_neg or old_up == new_up and old_neg != new_neg:
                return before[0][0], after[0], '同一指标的方向或否定含义发生变化'

    clauses = [s for s in CLAUSE_BREAK.split(source) if s]
    for edited in filter(None, CLAUSE_BREAK.split(draft)):
        if PROHIBIT.search(edited):
            for amount in AMOUNT.findall(edited):
                related = [s for s in clauses if amount in s]
                if related and any(SUGGEST.search(s) for s in related) and not any(PROHIBIT.search(s) for s in related):
                    return next(s for s in related if SUGGEST.search(s)), edited, '含数量的建议或疑问被改为禁止'
        if HEDGE.search(edited):
            continue
        for verb in FUTURE.finditer(edited):
            related = [s for s in clauses if any(m['verb'] == verb['verb'] for m in FUTURE.finditer(s))]
            if related and all(HEDGE.search(s) for s in related):
                return related[0], edited, '同一预计行程被改为确定行程'
        if DEVELOP.search(edited):
            for actor in ACTOR.findall(edited):
                related = [s for s in clauses if actor in s and DEVELOP.search(s)]
                if related and all(HEARSAY.search(s) for s in related):
                    return related[0], edited, '来源为传闻的开发方被改为确定归属'

    for unfinished in GAP.finditer(source):
        completion = re.search(re.escape(unfinished[1]) + r'[\u3400-\u9fff]{2,12}', draft)
        if completion and completion[0] not in source:
            return unfinished[0], completion[0], '将数值后的未完成表述与后文动作连成事实'
    return None
