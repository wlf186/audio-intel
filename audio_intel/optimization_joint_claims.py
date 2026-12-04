"""Conservative source checks on independently reviewed Chinese reformulations."""
from __future__ import annotations

import re
import unicodedata

from . import optimization_summary_policy as numbers


PARTS = re.compile(r'[^，,。！？!?；;\n]+[？?]?')
ASK = re.compile(r'[？?]|是否|有无|有没有|可否|能否|能不能|可不可以|是不是')
ABILITY = re.compile(r'能否|能不能|可否|可不可以|能够|可以|能(?=[\u3400-\u9fff])')
SCAFFOLD = re.compile(r'请(?:确认|问)(?:一下)?|是不是|是吧|是否|有无|能否|可否|可不可以|能不能|能够|可以|能|'
                      r'已经|了[吗么]?|[吗么呢吧呀啊]|[\W_]+')
DATE = re.compile(r'(?P<week>这|本|上|下)个?(?:周|星期|礼拜)(?P<day>[一二三四五六日天])')
DENIED_DATE = re.compile(r'(?:不是|并非|绝非|而非|不在|排除)\s*$')
SCHEDULE = re.compile(r'若|如果|假如|倘若|定在|定于|安排在|改到|改在|预计|计划|将于')
COUNT = re.compile(r'(?P<prefix>大约|大概|约|近)?(?P<number>' + numbers.NUMBER.pattern
                   + r')(?P<approx>多|余|来)?(?P<unit>公斤|公里|分钟|小时|条|件|份|页|名|台|套|辆|次|岁)')


def question_change(source: str, candidate: str) -> str | None:
    original, edited = PARTS.findall(source), PARTS.findall(candidate)
    original_statements = {SCAFFOLD.sub('', s) for s in original if not ASK.search(s)}
    for old in original:
        if not ASK.search(old):
            continue
        core = SCAFFOLD.sub('', old)
        if len(core) < 4 or core in original_statements:
            continue
        matched = [s for s in edited if SCAFFOLD.sub('', s) == core]
        if len(matched) != 1:
            continue
        new = matched[0]
        if not ASK.search(new):
            return '核对后恢复原问句，候选将同一命题改为陈述'
        if not ABILITY.search(old) and ABILITY.search(new):
            return '核对后恢复原问句，询问现状被改为询问是否可行'
    return None


def excluded_date(source: str, candidate: str) -> str | None:
    def mentions(text):
        for m in DATE.finditer(text):
            identity = ('这' if m['week'] == '本' else m['week'], '日' if m['day'] == '天' else m['day'])
            before = text[max(0, m.start() - 12):m.start()]
            yield identity, bool(DENIED_DATE.search(before)), bool(SCHEDULE.search(before))

    dates = list(mentions(source))
    only_denied = {key for key, deny, _ in dates if deny} - {key for key, deny, _ in dates if not deny}
    if any(key in only_denied and not deny and scheduled for key, deny, scheduled in mentions(candidate)):
        return '候选以来源明确排除的日期作为计划或条件'
    return None


def lost_precision(source: str, candidate: str) -> str | None:
    def counts(text):
        for m in COUNT.finditer(text):
            n = numbers.number_value(m['number'])
            if n.isdecimal() and len(n) <= 12:
                yield int(n), m['unit'], bool(m['prefix'] or m['approx'])
    source_counts, edited_counts = set(counts(source)), set(counts(candidate))
    old_approx = {(n, unit) for n, unit, approx in source_counts if approx}
    remaining = {(n, unit) for n, unit, _ in edited_counts}
    for n, unit, approx in edited_counts:
        if not approx or (n, unit) in old_approx or n < 10 or n % 10:
            continue
        # Only a visibly rounded count in the same unit, with an omitted exact
        # value in its numeric range. Other quantities in the paragraph can stay.
        scale = 10 ** (len(str(n)) - len(str(n).rstrip('0')))
        if any(u == unit and not was_approx and n <= v < n + scale and (v, u) not in remaining
               for v, u, was_approx in source_counts):
            return '候选将同单位的明确数量改成了约数'
    return None


# Only explicit question targets, including indirect equivalents in the edited
# text. A date or participant mentioned elsewhere is not itself a question.
QUESTION_TARGETS = (
    ('地点', re.compile(r'在哪(?:里|儿|(?=[呢啊呀？?。]|$))|在哪里|到哪里|到哪儿|何处|哪个(?:地方|地点|城市|会场|房间)'),
     re.compile(r'在哪(?:里|儿|(?=[呢啊呀？?。]|$))|何处|哪里|哪儿|哪个(?:地方|地点|城市|会场|房间)|(?:问|询问|确认|核实)(?:会议|开会|举办|活动)?(?:地点|地址)|(?:地点|地址)(?:是[？?]|呢|是什么)')),
    ('时间', re.compile(r'什么时候|何时|哪一天|哪天|几[点时]'),
     re.compile(r'什么时候|何时|哪一天|哪天|几[点时]|(?:确认|问|询问|核实)[\u3400-\u9fff]{0,4}时间|(?:明天|今天|周[一二三四五六日])还是(?:后天|明天|周[一二三四五六日])')),
    ('人员', re.compile(r'谁来|是谁|由谁|谁负责|哪个人'),
     re.compile(r'谁|何人|哪位|哪个人|(?:确认|询问|核实)(?:负责人|人员|人选)')),
)
ORPHAN_PLURAL = re.compile(r'^\s*们(?=[\u3400-\u9fff])')
ADDED_SPEAKER = re.compile(r'^\s*(?:我|咱|你|他|她|它)们')


LOCATION_QUESTION = re.compile(r'(?P<subject>[\u3400-\u9fffA-Za-z0-9]{1,24}?)(?:是)?在哪(?:里|儿)?[呢呀啊]?[?？]$')


def collapsed_location_answer(source: str, candidate: str) -> bool:
    """Permit omission of an immediately, explicitly answered duplicate question.

    Require the identical named subject in the next affirmative location answer
    and the same remaining utterance in its original order. A supplied guess,
    new participant or different answer cannot satisfy that contract.
    """
    parts = PARTS.findall(source)
    kept = []
    removed = False
    for index, part in enumerate(parts):
        question = LOCATION_QUESTION.fullmatch(part.strip())
        if question and index + 1 < len(parts):
            answer = parts[index + 1].strip()
            prefix = re.escape(question['subject'])
            if (re.fullmatch(prefix + r'(?:就)?在[\u3400-\u9fffA-Za-z0-9]{1,30}', answer)
                    and not re.search(r'可能|也许|大概|好像|听说|不确定|还是|或者|不在|未必|据说', answer)):
                removed = True
                continue
        kept.append(part)
    def canonical(sequence):
        return [unicodedata.normalize('NFKC', piece).strip().replace('这儿','这里').replace('那儿','那里')
                for piece in sequence]
    return removed and canonical(kept) == canonical(PARTS.findall(candidate))


def source_window_concern(source: str, candidate: str) -> str | None:
    """Veto local ownership guesses and deleted targets of explicit questions."""
    if source == candidate:
        return None
    if ORPHAN_PLURAL.search(source) and ADDED_SPEAKER.search(candidate):
        return '原句以残缺的“们”起头，候选补入了未经本句确认的主体'
    for target, question, equivalent in QUESTION_TARGETS:
        if not any(question.search(part) for part in PARTS.findall(source) if part.endswith(('?', '？'))):
            continue
        if equivalent.search(candidate) or (target == '地点' and collapsed_location_answer(source, candidate)):
            continue
        # An unrecognized alternative question may retain the same target
        # (e.g. two city names). Require a demonstrably different target before
        # rejecting an alternative whose language does not name the category.
        alternatives = [part for part in PARTS.findall(candidate) if '还是' in part and part.endswith(('?', '？'))]
        if alternatives and not any(other != target and eq.search(part)
                                    for part in alternatives for other, _, eq in QUESTION_TARGETS):
            continue
        # For location options such as "线上还是线下？", the subject of
        # the question can be preserved without the original interrogative.
        if target == '地点' and re.search(r'(?:在线|线上|线下|现场|总部|本部|公司|办公室).{0,4}还是.{0,8}[？?]', candidate):
            continue
        return f'原文明确询问{target}，候选未保留对应的提问对象'
    return None


def concern(source: str, candidate: str) -> str | None:
    if source == candidate:
        return None
    source, candidate = (unicodedata.normalize('NFKC', s) for s in (source, candidate))
    return source_window_concern(source, candidate) or question_change(source, candidate) or excluded_date(source, candidate) or lost_precision(source, candidate)
