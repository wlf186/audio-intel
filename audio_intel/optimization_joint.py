"""Joint generation of source-bound prose, titles and summaries."""
from __future__ import annotations

import json
import re

from . import optimization_compact as compact
from . import optimization_engine as engine
from . import optimization_packet_policy as policy
from . import optimization_policy
from . import optimization_packets as packets
from . import optimization_provider as provider
from . import optimization_summary_policy as summary_policy
from .optimization_source_guard import conflict
from .optimization_joint_claims import source_window_concern


FIELDS = {'body': 'b', 'title': 't', 'summary': 's'}
# Keep punctuation, line breaks and spaces in the original clause. Do not split
# thousands separators, decimals or English contractions into independent claims.
BREAK = re.compile(r'(?:[，。！？；：、!?;]|(?<!\d),(?!\d)|(?<!\d)\.(?=\s|$)|\n+)'
                   r'[\"”’」』）)]*[ \t]*')
def clauses(source: str) -> list[str]:
    parts = []
    start = 0
    for match in BREAK.finditer(source):
        parts.append(source[start:match.end()])
        start = match.end()
    if start < len(source):
        parts.append(source[start:])
    return parts


# Repeated restarts in several distinct clauses call for full-sentence editing.
# A single emphasis or a list of grammatical conjunctions is insufficient.
RESTART = re.compile(
    r'(?:那个|这个|然后|就是说|所以|因为|我们|他们|大家|就是|也是|其实|已经|可以|有个|比如说|这个时候)'
    r'[ ，,、]*'
    r'(?=(?:那个|这个|然后|就是说|所以|因为|我们|他们|大家|就是|也是|其实|已经|可以|有个|比如说|这个时候))'
    r'|(?:^|[，,。\s])(?:嗯|呃|额|就是说|那个)[，, ]'
    r'|(?P<stutter>[\u3400-\u9fff]{2,4})[ ，,、]*(?P=stutter)'
    r'|\b(?:um|uh|I mean|you know)\b', re.I)


def dense(source: str) -> bool:
    return sum(bool(RESTART.search(part)) for part in clauses(source)) >= 3


def needs(config: dict, item: dict) -> list[str]:
    if not policy.meaningful(item['source']):
        return []
    return [field for field, applicable in (
        ('body', compact.needs_generation(item, bool(config.get('english_source')))),
        ('title', item.get('scene') is not None), ('summary', item.get('group') is not None))
            if applicable]


def row(key: str, item: dict, need: list[str]) -> dict:
    return {'id': key, 'source': item.get('title_evidence', item['source']), 'unit': item.get('unit'), 'need': list(need)}


def window_char_target(source: str) -> int:
    if policy.english_source(source):
        return min(200, 34 + len(source) // 5)
    length = len(source)
    if dense(source):
        return min(94, 32 + length // 6)
    return min(58, 16 + length // 8)


def suggestions(parts: list[str]) -> dict[int, str]:
    results = {}
    for i, source in enumerate(parts, 1):
        cleaned = policy.literal_cleanup(source)
        if cleaned and cleaned != source.strip() and not conflict(source, cleaned):
            # Preserve separators at the untouched source boundary.
            cleaned = source[:len(source) - len(source.lstrip())] + cleaned + source[len(source.rstrip()):]
            results[i] = cleaned
    return results


PAUSE = re.compile(r'嗯|呃|就是说|这个这个|那个|其实|也就是说|然后|就是|的话|是吧|那么|you know|I mean', re.I)
STRONG_END = re.compile(r'[。！？.!?]["”’」』）)]*\s*$')


def windows(source: str) -> list[tuple[int, int]]:
    """Choose separate restart-heavy passages; concatenate untouched context verbatim."""
    parts = clauses(source)
    if not parts:
        return []
    is_dense = dense(source)
    allowance = window_char_target(source)
    two = is_dense and len(source) >= 130
    target = max(16, allowance // (2 if two else 1))
    if len(source) <= target + 7:
        return [(0, len(parts))]
    ranked = []
    for a in range(len(parts)):
        for b in range(a + 1, min(a + 6, len(parts)) + 1):
            chunk = ''.join(parts[a:b])
            nchars = len(chunk)
            if b > a + 1 and nchars > target * 1.2:
                break
            score = 7 * len(RESTART.findall(chunk)) + min(4, len(PAUSE.findall(chunk)))
            score += 2 * (policy.literal_cleanup(chunk) != chunk.strip())
            score += 1.4 * bool(STRONG_END.search(chunk))
            score += 0.9 * (a == 0 or bool(STRONG_END.search(parts[a - 1])))
            score -= abs(nchars - target) / max(4, target / 4)
            ranked.append((score, -a, b, a))
    chosen = []
    for _, _, b, a in sorted(ranked, reverse=True):
        if all(b <= lo or hi <= a for lo, hi in chosen):
            chosen.append((a, b))
        if len(chosen) == (2 if two else 1):
            break
    return sorted(chosen)


def window_data(source: str, mode: str = 'rewrite') -> tuple[list[str], list[tuple[int, int]], dict[str, str], dict[int, str]]:
    parts = clauses(source)
    spans = [(0, len(parts))] if mode == 'editorial' and parts else windows(source)
    chosen = {i for a, b in spans for i in range(a, b)}
    proposals = {i - 1: v for i, v in suggestions(parts).items() if i - 1 not in chosen}
    labels = {key: ''.join(parts[a:b]) for key, (a, b) in zip(('x', 'y'), spans)}
    return parts, spans, labels, proposals


STRICT_EXAMPLE = [
    {'role':'user','content': '[{"id":"a","稿件":["人在现场。",{"甲原话":"那这个事情吧，因为这个我们我们前面已经试过了嘛，所以说就现在肯定不能再按旧办法试了，是吧？"}],"去赘底稿":"人在现场。其余如原话","重写要求":"重组绕句"}]'},
    {'role':'assistant','content': '{"a":{"成稿甲":"我们已经试过，所以现在肯定不能再用旧办法，是吧？","采用底稿":true,"t":"旧办法已试过","s":"此前已试过，现不能再沿用旧办法。"}}'}
]
STRICT = (
    '你是访谈成稿编辑。用户送来多项独立稿件，每个id都要完成独立编辑。'
    '“稿件”的字符串顺序连接起来是完整发言；其中框出的甲/乙原话各自对应同一位置的一句或几句。'
    '对框中的口语进行流畅重写。必须直接交付经过你编辑的、能直接阅读的甲/乙最终句，'
    '合并同义重启，重排主谓和语序，清除重复铺垫。遇口吃、语序混乱时只抄回原话、仅少一两个字都是不合格的。'
    '自然流畅且没有重复和绕句的短发言可原样保留。每个改写窗口在其原位置必须有完整的句尾或分句标点。成稿必须保留原有独立信息、数字/单位、限制、'
    '比较、问题、否定与说话人的视角。不猜测听不清的词，不从所在条目的框外补内容。'
    '如果给了去赘底稿，可用“采用底稿”选择是否让程序在甲乙之外采用它。t写简明标题，s写一句主旨。'
    '成稿甲乙是可直接替换原句的正文，不是小结。每个项目使用原本的语言。')
GRADE_CONTRACT = (
    '你是口述稿编辑，按选定的档位和每项编辑要求独立编辑每一条口述发言。'
    '“稿件”按原话顺序排列，甲/乙标记是允许改写的原话范围，各自只输出该位置的最终正文。'
    '保留原有数字和单位、主体、问题、条件、限制、否定、不确定性和说话人视角。'
    '不把本项范围外或别人的内容搬入正文。沿用来源语言，保留完整句尾或分句标点。'
    '原文已经符合当前档位的自然完整句可原样保留。若有“去赘底稿”，用“采用底稿”选择是否接受框外去赘。'
    't写简明标题，s写一句主旨，与正文字段分开。'
)
GRADE_EXAMPLE_INPUT = '[{"id":"a","fields":"bts","稿件":[{"甲原话":"我们我们还在试呢。小组提了两个方案，现在只试第一个，第二个等结果再说，行吗？"}]}]'
GRADE_EXAMPLE_OUTPUT = {
    'polish': '{"a":{"成稿甲":"我们还在试呢。小组提了两个方案，现在只试第一个，第二个等结果再说，行吗？","t":"试行方案","s":"小组提出两个方案，建议先试第一个。"}}',
    'editorial': '{"a":{"成稿甲":"我们仍在试验。小组提出两个方案，先试第一个，第二个等结果出来再定，可以吗？","t":"试行方案","s":"小组提出两个方案，建议先试第一个。"}}',
}
FIELD = {'x': '成稿甲', 'y': '成稿乙'}


def request(config: dict, rows: list[dict], terms_by_id: dict) -> dict:
    mode = config['rewrite_mode']
    records, schemas = [], {}
    # Charge the fixed framing and each requested field independently. Retain
    # one hard cap for the whole request; cutting a prose field at a character
    # limit can leave a half-word inside otherwise complete JSON.
    tokens = 24
    for row in rows:
        source, needed = row['source'], row['need']
        english = policy.english_source(source)
        record = {'id': row['id'], 'fields': ''.join(FIELDS[name] for name in needed)}
        fields = {}
        if 'body' in needed:
            editable = policy.generation_source(row['unit'], english=bool(config.get('english_source')))
            if '_windows' not in row:
                row['_windows'] = window_data(editable, mode)
            parts, spans, labels, proposals = row['_windows']
            marked = []
            cursor = 0
            for key, (a, b) in zip(labels, spans):
                if a > cursor:
                    marked.append(''.join(parts[cursor:a]))
                marked.append({'甲原话' if key == 'x' else '乙原话': labels[key]})
                fields[FIELD[key]] = {'type': 'string', 'minLength': 1}
                cursor = b
            if cursor < len(parts):
                marked.append(''.join(parts[cursor:]))
            record['稿件'] = marked
            if mode == 'polish':
                record['编辑要求'] = '整理甲乙的填充词、重复、病句和重启，维持交流口吻及原话顺序。'
            elif mode == 'editorial':
                record['编辑要求'] = '把框中同一人的整段发言编成紧凑、可直接阅读的书面正文，保留每项信息。'
            else:
                record['编辑要求'] = '以上甲乙必须重组口语绕句，保留细节。' if dense(editable) else '主动修顺口语，不做摘要。'
            if editable != source:
                record['整项来源'] = source
            if proposals:
                record['去赘底稿'] = ''.join(proposals.get(i, part) for i, part in enumerate(parts))
                fields['采用底稿'] = {'type': 'boolean'}
            tokens += 6 + round(sum(map(len, labels.values())) * (0.34 if english else 0.78))
        else:
            record['来源'] = source
        if 'title' in needed:
            fields['t'] = {'type': 'string', 'maxLength': 56 if english else 12}
            tokens += 9
        if 'summary' in needed:
            fields['s'] = {'type': 'string', 'maxLength': 120 if english else 25}
            tokens += 17
        if short_source(source):
            record['残句处理'] = '写不完整的引语时，逐字引述，不补全。'
        if row.get('repair'):
            record['修复'] = row['repair']
        records.append(record)
        schemas[row['id']] = compact.obj(**fields)
        tokens += 12
    if mode == 'rewrite':
        contract, examples = STRICT, STRICT_EXAMPLE
    else:
        contract = GRADE_CONTRACT
        examples = [{'role': 'user', 'content': GRADE_EXAMPLE_INPUT},
                    {'role': 'assistant', 'content': GRADE_EXAMPLE_OUTPUT[mode]}]
    instruction = optimization_policy.MODE_INSTRUCTIONS[mode] + '\n' + contract
    hotwords = list(dict.fromkeys(term for row in rows for term in terms_by_id.get(row['id'], ())))
    if hotwords:
        instruction += '仅原文明显对应时采用以下标准拼写：' + '、'.join(hotwords)
    cap = config.get('max_output_tokens', 4096)
    predicted = min(cap, tokens)
    # The estimate is a typical output size. Give verbose items room to close
    # their JSON without consuming headroom required by the request context.
    allowance = min(cap, (tokens * 135 + 99) // 100)
    payload = {'messages': [{'role': 'system', 'content': instruction}, *examples,
                            {'role': 'user', 'content': json.dumps(records, ensure_ascii=False, separators=(',', ':'))}],
               'format': compact.obj(**schemas),
               'options': {'temperature': 0.2, 'num_predict': allowance}}
    if allowance > predicted and not engine.request_fits(config, payload):
        payload['options']['num_predict'] = predicted
    return payload


def decode_row(value: object, shape: dict) -> dict:
    if not isinstance(value, dict):
        return {}
    fields = shape['properties']
    result = {name: value[wire] for name, wire in FIELDS.items() if wire in fields and wire in value}
    body_fields = {key: field for key, field in FIELD.items() if field in fields}
    if body_fields and all(field in value for field in body_fields.values()):
        if '采用底稿' not in fields or type(value.get('采用底稿')) is bool:
            result['body'] = {'clean': value.get('采用底稿', False) if '采用底稿' in fields else False,
                              **{key: value[field] for key, field in body_fields.items()}}
    return result


def prepare(config: dict, units: list[dict], hotwords: list[str]) -> list[tuple[str, list[str]]]:
    items = compact.catalog(config, units)
    terms = compact.term_index(hotwords, items)
    rows = [row(key, item, fields) for key, item in items.items() if (fields := needs(config, item))]
    return [('generation', [r['id'] for r in pack]) for pack in packs(config, rows, terms)]


def packs(config: dict, rows: list[dict], terms: dict) -> list[list[dict]]:
    """Keep decoder space for both prose and the fixed cost of each insight."""
    cap = config.get('max_output_tokens', 4096)
    groups, group, used = [], [], 0
    for r in rows:
        # Source length + output framing is a planning estimate only. Provider
        # truncation can recover complete rows before a smaller remaining pack.
        cost = 10 + 12 * ('title' in r['need']) + 24 * ('summary' in r['need'])
        if 'body' in r['need']:
            if config['rewrite_mode'] == 'editorial':
                # This grade returns the complete editable speech. Size the packet
                # for full prose instead of the smaller oral-edit windows.
                editable = policy.generation_source(r['unit'], english=bool(config.get('english_source')))
                cost += round(len(editable) * (0.34 if policy.english_source(editable) else 0.78))
            else:
                cost += (len(r['source']) + 1) // 2
        if group and (used + cost > cap * 4 // 5 or len(group) >= compact.PACK_ITEMS
                      or not engine.request_fits(config, request(config, group + [r], terms))):
            groups.append(group)
            group, used = [], 0
        if not engine.request_fits(config, request(config, [r], terms)):
            raise engine.ContextWindowError('Individual reading unit exceeds joint request window')
        group.append(r)
        used += cost
    if group:
        groups.append(group)
    return groups


def complete_prefix(text: str, expected: list[str]) -> dict:
    """Read closed, ordered members of an explicitly length-limited JSON object."""
    remaining = text.lstrip()
    if not remaining.startswith('{'):
        return {}
    remaining = remaining[1:].lstrip()
    decoder = json.JSONDecoder(object_pairs_hook=packets.unique_object)
    values = {}
    for position in range(len(expected) + 1):
        try:
            key, end = decoder.raw_decode(remaining)
            if isinstance(key, str) and key in values:
                values.pop(key)
                break
            if position == len(expected) or key != expected[position]:
                break
            remaining = remaining[end:].lstrip()
            if not remaining.startswith(':'):
                break
            value, end = decoder.raw_decode(remaining[1:].lstrip())
            remaining = remaining[1:].lstrip()[end:].lstrip()
        except json.JSONDecodeError:
            break
        if remaining and remaining[0] not in ',}':
            break
        values[key] = value
        if not remaining.startswith(','):
            break
        remaining = remaining[1:].lstrip()
    return values


class Answer(dict):
    truncated = False


async def structured(config: dict, payload: dict) -> Answer:
    keys = payload['format']['properties']
    truncated = False
    try:
        raw = await engine.streamed_text(config, payload)
    except provider.OutputLimitError as exc:
        values = complete_prefix(exc.partial, list(keys))
        truncated = True
    else:
        try:
            values = json.loads(raw, object_pairs_hook=packets.unique_object)
        except (json.JSONDecodeError, TypeError) as exc:
            raise engine.InvalidOutput('Invalid joint generation JSON') from exc
    if not isinstance(values, dict):
        raise engine.InvalidOutput('Invalid joint generation object')
    result = Answer()
    result.truncated = truncated
    for key, value in values.items():
        if key in keys and isinstance(value, dict):
            result[key] = decode_row(value, keys[key])
    return result


def check(source: str, edit: str, ownership, english: bool) -> None:
    if not edit.strip():
        if policy.meaningful(source):
            raise ValueError('Cannot remove substantive source clause')
        return
    if policy.restore_plus(source, edit) != edit or engine.clean_output(edit, source) != edit.strip():
        raise ValueError('Keep literal numerical bounds and plain source prose')
    if concern := source_window_concern(source, edit):
        raise ValueError(concern)
    policy.checked(source, edit)
    normalized = ownership.normalize(source)
    candidate = ownership.normalize(edit)
    if len(normalized) >= 8 and candidate and candidate not in normalized:
        anchors = {normalized[i:i+2] for i in range(len(normalized) - 1)}
        if not any(candidate[i:i+2] in anchors for i in range(len(candidate) - 1)):
            raise ValueError('Clause rewrite has no source wording at this position')
    issue = conflict(source, edit)
    error = (issue[2] if issue else ownership.error(source, edit)) or (
        policy.english_body_error(source, edit) if english else None)
    if error:
        raise ValueError(error)


def boundary_issue(full: str, raw: str, candidate: str) -> bool:
    if candidate == raw:
        return False
    # Some schema decoders finish a maximum-length string in the middle of a
    # word while the containing JSON is marked complete.
    ending = re.compile(r'[，,。！？!?；;：:.、]["”’」』）)]*\s*$')
    if ending.search(raw) and not ending.search(candidate):
        return True
    for start, stop in [('（','）'),('(',')'),('“','”'),('「','」')]:
        if candidate.count(start)-candidate.count(stop) > max(0,raw.count(start)-raw.count(stop)):
            return True
    original = policy.SourceOwnership.normalize(raw)
    output = policy.SourceOwnership.normalize(candidate)
    context = policy.SourceOwnership.normalize(full)
    # An exact, new sequence from elsewhere in this same unit cannot be
    # attributed to the editable interval merely because both share an owner.
    return any(s not in original and s in context for s in
               (output[i:i+5] for i in range(len(output)-4)))


def body(config: dict, item: dict, value: object, ownership, *,
         restored_ranges: list[dict] | None = None) -> tuple[str, str]:
    """Apply only the model's named passages and the literal base it accepted."""
    english = bool(config.get('english_source'))
    source = item['source']
    start, end = policy.frame_editing_range(item['unit'], english=english)
    editable = source[start:end]
    mode = config['rewrite_mode']
    parts, spans, labels, suggestions = window_data(editable, mode)
    if not isinstance(value, dict) or type(value.get('clean')) is not bool or set(value) != {'clean', *labels}:
        raise ValueError('Return actual prose for each requested editing window')
    changes = [(i, i + 1, text) for i, text in suggestions.items()] if value['clean'] else []
    restored = []
    substantive = False
    for key, (a, b) in zip(labels, spans):
        text = value[key]
        if not isinstance(text, str) or not text.strip():
            raise ValueError('An editing window is missing its prose')
        text = ' '.join(text.splitlines()).strip()
        if text in ('=', '@', '*', '-') or policy.META_OUTPUT.fullmatch(text):
            raise ValueError('Return transcript prose, not an editing instruction')
        raw = labels[key]
        if text == raw.strip():
            continue
        substantive |= text != policy.literal_cleanup(raw)
        try:
            check(raw, text, ownership, english)
            if boundary_issue(editable, raw, text):
                raise ValueError('Incomplete ending or text borrowed from another source window')
        except ValueError:
            restored.append((a, b))
            continue
        leading = raw[:len(raw) - len(raw.lstrip())]
        trailing = raw[len(raw.rstrip()):]
        changes.append((a, b, leading + text + trailing))
    if mode != 'polish' and dense(editable) and not substantive:
        raise ValueError('Rephrase the interrupted passage while preserving its facts and questions')
    if not changes and not restored and compact.DISFLUENCY.search(editable):
        raise ValueError('The repeated restart still needs editing')

    def compose(ops):
        return source[:start] + compact.compose(parts, ops) + source[end:]

    changes.sort()
    text = compose(changes)
    if changes:
        try:
            check(source, text, ownership, english)
        except ValueError:
            # A claim may cross an edit boundary. Test the accumulated accepted
            # text so that one disputed range cannot discard unrelated edits.
            safe = []
            for op in changes:
                try:
                    check(source, compose([*safe, op]), ownership, english)
                except ValueError:
                    restored.append((op[0], op[1]))
                else:
                    safe.append(op)
            text = compose(safe)
    if restored_ranges is not None:
        for a, b in sorted(restored):
            left = start + sum(map(len, parts[:a]))
            restored_ranges.append({'start': left, 'end': left + sum(map(len, parts[a:b]))})
    if restored:
        return text, 'mixed' if text != source else 'original_restored'
    return text, 'basic_cleanup' if changes and not substantive else 'model'


def short_source(source: str) -> bool:
    return (bool(re.search(r'[\u3400-\u9fff]', source))
            and len(policy.SourceOwnership.normalize(source)) <= 6)


def quoted_fragment(source: str, value: str) -> bool:
    """Allow a model-authored description of a tiny fragment with no added claim."""
    if not short_source(source):
        return False
    quote = re.fullmatch(r'(?P<before>[^“「"‘]*)(?:“([^”]+)”|「([^」]+)」|"([^"]+)"|‘([^’]+)’)'
                         r'(?P<after>.*)', value.strip())
    if not quote:
        return False
    literal = next(v for v in quote.groups()[1:5] if v is not None)
    compact_word = policy.SourceOwnership.normalize
    # Require the entire unit. A single overlapping character cannot establish
    # that a guessed title or a fact copied from a neighbouring row is grounded.
    neutral = {'', '残句', '片段', '字残句', '句子未完', '发言未完', '未完句', '未完片段',
               '原话', '原文', '原词', '只说了', '说话人只说了', '说话人刚开口'}
    return (compact_word(literal) == compact_word(source)
            and compact_word(quote['before']) in neutral and compact_word(quote['after']) in neutral)


def insight(config: dict, item: dict, kind: str, value: object, ownership, repaired: bool = False) -> dict:
    source = item['source']
    result = packets.insight({'id': item[kind], 'original_text': source}, kind, value, repaired=repaired)
    if result['state'] == 'ready':
        text = result['texts'][0]
        if text in ('=', '@') or not policy.SourceOwnership.normalize(text):
            raise ValueError('Expected a source-specific title or summary')
        issue = conflict(source, text)
        error = issue[2] if issue else None
        if not error and not quoted_fragment(source, text):
            error = ownership.error(source, text)
        if error:
            raise ValueError(error)
    return result


def excerpt(item: dict, kind: str) -> dict:
    text = summary_policy.literal_excerpt(item['source'], kind)
    if not text:
        raise engine.InvalidOutput('No bounded source excerpt is available for this insight')
    return {'id': item[kind], 'kind': kind, 'state': 'ready', 'texts': [text],
            'method': 'source_excerpt', 'notice': 'source_excerpt'}
