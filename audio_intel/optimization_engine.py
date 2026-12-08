"""Bounded Chat Completions generation and source-preserving reading units."""
from __future__ import annotations

import asyncio
import json
import re
import ssl
import os
import time
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from . import optimization_store as store
from .transcript import paragraphs, scene_transcripts
from .optimization_sources import scene_reading_groups, scene_index, matching_scenes

from .optimization_policy import PROMPT_VERSION, SYSTEM, SCHEMA, REVIEW_SYSTEM, REVIEW_SCHEMA, REVIEW_EXAMPLES, DEFAULT_MODE, MODE_INSTRUCTIONS, omission_candidate, remaining_repetition

MINIMUM_CONTEXT = 16384
DEFAULT_CONTEXT = MINIMUM_CONTEXT
OUTPUT_TOKENS = 4096


from . import optimization_provider as provider

ContextWindowError = provider.ContextWindowError


@dataclass
class RequestBudget:
    remaining: int


_request_budget: ContextVar[RequestBudget | None] = ContextVar('optimization_request_budget', default=None)


def requests_remaining() -> int | None:
    budget = _request_budget.get()
    return budget.remaining if budget is not None else None


@contextmanager
def request_budget(limit: int | None):
    if limit is None:
        yield
        return
    token = _request_budget.set(RequestBudget(limit))
    try:
        yield
    finally:
        _request_budget.reset(token)


check_capacity_error = provider.check_capacity_error
provider_status = provider.provider_status
normalize_url = provider.normalize_url


async def ensure_context(config: dict, *, load: bool = False) -> int:
    # A client budget is not an observed allocation on the provider.
    if config['context_length'] < MINIMUM_CONTEXT:
        raise ContextWindowError('本功能要求至少 16K 上下文预算 / At least 16K context budget is required')
    return config['context_length']


def client(config: dict) -> httpx.AsyncClient:
    config = provider.effective(config)
    key = store.credential(config)
    verify = ssl.create_default_context(cafile=os.environ.get('SSL_CERT_FILE') or None, capath=os.environ.get('SSL_CERT_DIR') or None)
    return httpx.AsyncClient(base_url=config['base_url'].rstrip('/') + '/', trust_env=config['use_proxy'], verify=verify,
                            headers={'Authorization': 'Bearer ' + key} if key else {}, follow_redirects=False,
                            timeout=httpx.Timeout(120, connect=10), limits=httpx.Limits(max_connections=2))


async def remote_json(connection: httpx.AsyncClient, path: str, payload: dict | None = None) -> dict:
    async with connection.stream('GET' if payload is None else 'POST', path, json=payload) as response:
        await provider_status(response)
        content = bytearray()
        async for part in response.aiter_bytes():
            content.extend(part)
            if len(content) > 8 * 1024**2:
                raise ValueError('Model service response exceeds limit')
    result = json.loads(content)
    if not isinstance(result, dict):
        raise ValueError('Invalid model service response')
    return result


async def discover(config: dict) -> dict:
    async with client(config) as connection:
        result = await remote_json(connection, 'models')
    if not isinstance(result.get('data'), list):
        raise ValueError('Invalid model list')
    return {'models': [{'name': m['id']} for m in result['data'] if isinstance(m, dict) and isinstance(m.get('id'), str)]}


_verification_usage: ContextVar[set[str] | None] = ContextVar('optimization_verification_usage', default=None)


async def verify(config: dict) -> dict:
    config = {**config, 'sampling_policy':'provider_default'}
    observed: set[str] = set()
    observer = _verification_usage.set(observed)
    deadline = time.monotonic() + 328
    try:
        profile = await _verify_outputs(config)
        options = profile.get('extra_body', {}).get('stream_options', {})
        profile['token_usage_mode'] = 'unavailable'
        if observed:
            profile['token_usage_mode'] = ('include_usage' if isinstance(options, dict) and options.get('include_usage') is True else 'automatic')
        if observed or not isinstance(options, dict) or 'include_usage' in options:
            return profile
        # Optional negotiation uses only a synthetic sample. A provider that rejects
        # the option can still use the already verified prose and JSON settings.
        remaining = min(12, deadline - time.monotonic())
        if remaining > 0:
            try:
                async with asyncio.timeout(remaining):
                    await streamed_text({**profile, 'token_usage_mode': 'include_usage'},
                                        {'messages': [{'role': 'user', 'content': 'Reply OK.'}],
                                         'options': {'num_predict': 32}})
            except (httpx.HTTPError, TimeoutError, ValueError, InvalidOutput, ContextWindowError):
                pass
            if observed:
                profile['token_usage_mode'] = 'include_usage'
        return profile
    finally:
        _verification_usage.reset(observer)


async def _verify_outputs(config: dict) -> dict:
    await ensure_context(config)
    profile = {**config, 'protocol': provider.PROTOCOL, 'prompt_version': PROMPT_VERSION,
               'model_context_length': None, 'observed_context_length': None, 'model_digest': None}
    profile.pop('packet_presence_penalty', None)
    sample = [{'id': 'p1', 'ordinal': 0, 'speaker': 'speaker1', 'original_text': '那个那个预算是15万元，不是50万元。这个暂时还没有确认。'}]
    for attempt in range(3):
        try:
            generated = await generate(profile, sample, [], '', '', None)
            if getattr(generated, 'method', 'model') != 'model':
                raise InvalidOutput('模型未返回可用正文 / Model did not return usable prose')
            break
        except (InvalidOutput, json.JSONDecodeError) as exc:
            if attempt == 2:
                raise InvalidOutput('模型输出未符合要求，已自动重试两次 / Invalid model output after two retries') from exc
            await asyncio.sleep(2 ** attempt)
    schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok'], 'additionalProperties': False}
    for mode in ('json_schema', 'json_object', 'prompt'):
        profile['structured_output_mode'] = mode
        try:
            value = await structured(profile, {'messages': [{'role': 'user', 'content': 'Return JSON {"ok":true} only.'}], 'format': schema})
            if value != {'ok': True}:
                raise InvalidOutput('Invalid synthetic JSON output')
            break
        except provider.UnsupportedFormat:
            if mode == 'prompt':
                raise
    profile['verified_at'] = store.db.utcnow()
    return profile


def source_hash(result: dict, *, source_assignment_version: int = 2) -> str:
    # Text ownership changes invalidate prose; display names and pictures do not.
    groups = scene_reading_groups(result, source_assignment_version=source_assignment_version)
    video = result.get('video') or {}
    return store.digest({
        'groups': [{key: group[key] for key in ('speaker', 'sources', 'scene_ids')} for group in groups],
        'scenes': [(scene['id'], scene['start'], scene['end']) for scene in video.get('scenes', [])],
        'detection': video.get('scene_detection'),
    })


def prepare_units(result: dict, *, source_assignment_version: int = 2) -> list[dict]:
    units = scene_reading_groups(result, source_assignment_version=source_assignment_version)
    if not units:
        raise ValueError('任务没有可优化的文字 / No transcript text to optimize')
    return units


def payload_for(config: dict, batch: list[dict], hotwords: list[str], before, after) -> dict:
    if len(batch) != 1:
        raise ValueError('Edit one source group at a time')
    unit = batch[0]
    mode = config.get('rewrite_mode', DEFAULT_MODE)
    if mode not in MODE_INSTRUCTIONS:
        raise ValueError('Unknown rewrite mode')
    # Short turns are often acknowledgements or fragments. Adjacent speech
    # must not become their content, especially with a small local model.
    allowance = 0 if len(unit['original_text']) <= 30 else min(200, len(unit['original_text']) // 2)
    def bounded_context(value, *, previous=False):
        if not allowance:
            return ''
        if not isinstance(value, list):
            value = [{'speaker': unit.get('speaker'), 'text': str(value or ''), 'truncated': False}]
        selected, remaining = [], allowance
        for part in reversed(value) if previous else value:
            if remaining <= 0:
                break
            text = str(part.get('text', ''))
            if not text:
                continue
            excerpt = text[-remaining:] if previous else text[:remaining]
            selected.append({'speaker': part.get('speaker'), 'text': excerpt,
                             'truncated': bool(part.get('truncated')) or len(excerpt) < len(text)})
            remaining -= len(excerpt)
        return list(reversed(selected)) if previous else selected
    content = {'editing_goal': MODE_INSTRUCTIONS[mode], 'hotwords': hotwords,
               'context_before': bounded_context(before, previous=True), 'context_after': bounded_context(after),
               'source_segments': [span['text'] for span in unit.get('sources', [])] or [unit['original_text']],
               'target': {'speaker': unit.get('speaker'), 'text': unit['original_text']}}
    return {'model': config['model'], 'messages': [{'role': 'system', 'content': SYSTEM},
            {'role': 'user', 'content': json.dumps(content, ensure_ascii=False)}],
            'stream': True, 'think': False, 'truncate': False,
            'options': {'num_ctx': config['context_length'], 'num_predict': OUTPUT_TOKENS, 'temperature': 0.2, 'presence_penalty': 0}}


def review_messages(source: dict, candidate: dict) -> list[dict]:
    # Editing instructions must never enter the independent fact checker.
    content = {key: source[key] for key in ('target', 'hotwords', 'context_before', 'context_after') if key in source}
    content['candidate'] = candidate.get('text', '')
    return [{'role': 'system', 'content': REVIEW_SYSTEM},
            {'role': 'user', 'content': json.dumps(content, ensure_ascii=False)}]


def request_fits(config: dict, payload: dict) -> bool:
    return provider.fits(config, payload)


def fits(config: dict, batch: list[dict], hotwords: list[str], before='', after='') -> bool:
    payload = payload_for(config, batch, hotwords, before, after)
    source = json.loads(payload['messages'][1]['content'])
    review_payload = {**payload, 'messages': review_messages(source, {'text': '文' * (len(batch[0]['original_text']) * 2 + 128)}), 'format': REVIEW_SCHEMA}
    return request_fits(config, payload) and request_fits(config, review_payload)


def seam_review_fits(config: dict, length: int, hotwords: list[str]) -> bool:
    # A forced boundary can move at most 160 draft characters into the prior
    # part and add 64 punctuation/joining characters. Review owns one part plus
    # its two seam neighbors; reserve their full maximum valid drafts up front.
    draft_limit = max(256, length * 2 + 128) + 224
    payload = {'messages': review_messages({'target': {'text': '文' * (length * 3)}, 'hotwords': hotwords},
                                           {'text': '文' * (draft_limit * 3)}), 'format': REVIEW_SCHEMA}
    return request_fits(config, payload)


def prepare_parts(config: dict, unit: dict, hotwords: list[str]) -> list[dict]:
    """Persist a deterministic partition; only owned spans contribute progress."""
    text = unit['original_text']
    parts, offset = [], 0
    # Smaller prose requests improve fact ownership and avoid turning a long
    # multi-source turn into a summary. This is independent of reading groups.
    ceiling = 160
    while ceiling >= 40 and (not fits(config, [{'original_text': '文' * ceiling, 'speaker': unit.get('speaker')}], hotwords)
                              or not seam_review_fits(config, ceiling, hotwords)):
        ceiling -= 20
    if ceiling < 40:
        raise ValueError('热词超出窗口预算，请增大窗口并重新验证 / Increase the context window')
    # Test ASCII periods against the full source, not a truncated slice, so a
    # decimal/model version at the request edge cannot masquerade as a sentence.
    sentence_ends = [match.end() for match in re.finditer(r'(?:[。！？；!?;]|\.(?=\s|$))\s*', text)]
    comma_ends = [match.end() for match in re.finditer(r'[，,]\s*', text)]
    whitespace_ends = [match.end() for match in re.finditer(r'\s+', text)]

    def boundary(offset, size):
        limit = min(len(text), offset + size)
        if len(text) - offset <= min(100, size):
            return len(text), False
        breaks = [end for end in sentence_ends if offset + min(40, size // 2) <= end <= limit]
        if not breaks:
            breaks = [end for end in comma_ends if offset + min(60, size // 2) <= end <= limit]
        if breaks:
            return min(breaks, key=lambda end: (abs(end - offset - min(90, size)), -end)), False
        spaces = [end for end in whitespace_ends if offset + size // 2 <= end <= limit]
        end = spaces[-1] if spaces else limit
        return end, end < len(text)

    while offset < len(text):
        end, forced = boundary(offset, ceiling)
        sources, cursor = [], 0
        for span in unit.get('sources', []):
            start = text.find(span['text'], cursor)
            if start < 0:
                raise ValueError('Source mapping could not be verified')
            stop = start + len(span['text']); cursor = stop
            left, right = max(offset, start), min(end, stop)
            if left < right:
                sources.append({**span, 'text': text[left:right], 'start_offset': span['start_offset'] + left - start,
                                'end_offset': span['start_offset'] + right - start})
        parts.append({'original_text': text[offset:end], 'speaker': unit.get('speaker'), 'sources': sources,
                      'start_offset': offset, 'end_offset': end, 'forced_after': forced})
        offset = end
    return parts


def validate_budget(config: dict, units: list[dict], hotwords: list[str]) -> None:
    for unit in units:
        unit['_parts'] = prepare_parts(config, unit, hotwords)


InvalidOutput = provider.InvalidOutput

class ReviewFailed(ValueError):
    """Legacy compatibility for stored v5 failures and external callers."""
    def __init__(self, message, candidate_text=None, review_details=None):
        super().__init__(message)
        self.candidate_text, self.review_details = candidate_text, review_details


async def streamed_text(config: dict, payload: dict, activity=None) -> str:
    if not request_fits(config, payload):
        raise ContextWindowError('请求超出上下文预算，请调整预算并重新验证 / Request exceeds context budget')
    budget = _request_budget.get()
    if budget is not None:
        if budget.remaining <= 0:
            raise InvalidOutput('Model request budget exhausted')
        budget.remaining -= 1
    from . import optimization_budget as calls
    from . import guide_usage
    guide_job = config.get('_guide_job')
    call_id = guide_usage.begin(guide_job, config.get('_guide_repair', False)) if guide_job else calls.reserve()
    failure = None
    capture = {}
    usage_token = provider.usage_capture.set(capture)
    service_errors_token = provider.report_service_errors.set(config.get('joint_workflow_version') == 2 or config.get('reading_plan_version') == 3)
    try:
        body = provider.request_body(config, payload)
        capture['request_bytes'] = len(json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode())
        timeout = 120
        if config.get('reading_plan_version') == 3:
            timeout = max(timeout, min(480, 120 * body.get('max_completion_tokens', body.get('max_tokens', 4096)) / 4096))
        if config.get('chapter_body_version') == 4:
            # Keep the read-idle deadline while allowing a healthy stream to finish.
            timeout = max(timeout, 300)
        async with asyncio.timeout(timeout), client(config) as connection:
            text = await provider.completion(connection, body, activity)
            capture['response_bytes'] = len(text.encode())
            observer = _verification_usage.get()
            if observer is not None:
                observer.update(capture.keys() & {'prompt_tokens', 'completion_tokens', 'total_tokens'})
            return text
    except BaseException as exc:
        failure = exc
        raise
    finally:
        provider.report_service_errors.reset(service_errors_token)
        provider.usage_capture.reset(usage_token)
        if guide_job:
            guide_usage.finish(call_id, failure is not None, capture)
        else:
            calls.finish(call_id, failure, capture)


async def structured(config: dict, payload: dict, activity=None) -> dict:
    try:
        value = json.loads(await streamed_text(config, payload, activity))
    except (json.JSONDecodeError, TypeError) as exc:
        raise InvalidOutput('模型 JSON 无效 / Invalid model JSON') from exc
    if not isinstance(value, dict):
        raise InvalidOutput('Invalid model object')
    return value


def basic_cleanup(text: str, *, trim_leading: bool = True) -> str:
    """Literal disfluencies only: no invented facts or inferred word corrections."""
    pattern = r'(?P<word>不是特别|还没有|第一个|我们|你们|他们|这个|那个|然后|因为|所以|但是|就是|不是|还没|不止|我|你|他)(?:[\s，,、]*(?P=word))+'
    value = re.sub(pattern, lambda match: match['word'], text)
    if trim_leading:
        value = re.sub(r'^[\s，,]*(?:那个|呃|额)[，,\s]*', '', value)
    value = re.sub(r'([，,。；;！？!?])\1+', r'\1', value).strip()
    return value or text.strip()


class Generation(list):
    def __init__(self, values, method='model'):
        super().__init__(values)
        self.method = method


def clean_output(value: str, original: str) -> str:
    text = value.strip()
    if text.startswith('```') and text.endswith('```'):
        text = re.sub(r'^```(?:text|markdown)?\s*\n?', '', text)[:-3].strip()
    if text.startswith('{'):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and isinstance(parsed.get('text'), str):
                text = parsed['text'].strip()
            else:
                raise InvalidOutput('Not transcript prose')
        except json.JSONDecodeError as exc:
            raise InvalidOutput('Not transcript prose') from exc
    limit = max(12, len(original) * 2 + 6) if len(original) <= 30 else len(original) * 2 + 64
    if not text or len(text) > limit:
        raise InvalidOutput('Invalid edited text length')
    return text


def missing_qualifiers(original: str, candidate: str) -> list[str]:
    """Narrow lexical safety check, not a general semantic fact classifier.

    Common equivalent scope markers are accepted. Ordinary negation (不/不是),
    retracted locations/numbers and editing style never trigger this check.
    """
    equivalents = {
        '不止': ('不止', '不只', '不仅', '不限于', '超过', '多于'),
        '不只': ('不止', '不只', '不仅', '不限于', '超过', '多于'),
        '不仅': ('不止', '不只', '不仅', '不限于'),
        '并非': ('并非', '不是', '并不', '不等于'),
        '未必': ('未必', '不一定', '不见得', '不能确定', '无法确定'),
        '只能': ('只能', '仅能', '只可', '仅可', '仅限', '只允许', '只支持'),
    }
    return [word for word, alternatives in equivalents.items()
            if word in original and not any(alternative in candidate for alternative in alternatives)]


async def generate(config: dict, batch: list[dict], hotwords: list[str], before, after, activity) -> list[tuple[int, str]]:
    original = batch[0]['original_text']
    payload = payload_for(config, batch, hotwords, '', '')
    best = None
    lost_qualifiers = []
    for attempt in range(2):
        if requests_remaining() == 0:
            break
        text, failure = None, 'remaining repetitions or literal disfluencies'
        try:
            text = clean_output(await streamed_text(config, payload, activity), original)
            lost_qualifiers = missing_qualifiers(original, text)
            if lost_qualifiers:
                raise InvalidOutput('Edited prose lost a source qualifier')
            needs_edit = bool(remaining_repetition(original, text) or (text == original and basic_cleanup(original) != original))
            if best is None or not needs_edit or len(re.findall(r'那个|然后|嗯|呃|啊|哎|哇', text)) < len(re.findall(r'那个|然后|嗯|呃|啊|哎|哇', best)):
                best = text
            if not needs_edit:
                return Generation([(batch[0]['ordinal'], text)])
        except (InvalidOutput, json.JSONDecodeError) as exc:
            failure = str(exc)
        except (httpx.HTTPError, TimeoutError):
            if best is not None:
                return Generation([(batch[0]['ordinal'], best)])
            raise
        if attempt == 0:
            guidance = '请进一步整理target，主动删除嗯、啊、那个、然后等口头铺垫，合并重复意思，重组为简洁连贯的完整句子。只保留无法确定的局部原词，其余部分必须整理。保留所有独立信息和疑问，不补事实。只输出正文。'
            if lost_qualifiers:
                guidance += '上次正文丢失了原文限定词：' + '、'.join(lost_qualifiers) + '。本次必须保留这些限定原词及其范围，分句关系含糊时用分号分开，不猜测关系。'
            if config.get('request_policy_version') == 2:
                if text is not None:
                    payload['messages'].append({'role': 'assistant', 'content': text})
                guidance += '\n本次仅修复已发现的异常：' + failure
            payload['messages'].append({'role': 'user', 'content': guidance})
    return Generation([(batch[0]['ordinal'], best if best is not None else basic_cleanup(original))], 'model' if best is not None else 'basic_cleanup')


def validate_draft(value: dict, original: str) -> None:
    # Compatibility validator for historical import/checkpoint callers.
    if not isinstance(value, dict) or set(value) != {'action', 'text'} or value['action'] not in ('keep', 'omit') or not isinstance(value['text'], str):
        raise InvalidOutput('Invalid edit contract')
    if value['action'] == 'omit':
        if value['text'] or not omission_candidate(original):
            raise InvalidOutput('Cannot omit meaningful text')
    else:
        clean_output(value['text'], original)


def grounded_quote(quote: str, text: str, *, allow_empty=False) -> str:
    import unicodedata
    if not quote:
        if allow_empty:
            return ''
        raise InvalidOutput('Missing source evidence')
    normalized, positions = '', []
    for index, char in enumerate(text):
        for value in unicodedata.normalize('NFKC', char):
            if not value.isspace():
                normalized += value; positions.append(index)
    needle = ''.join(c for c in unicodedata.normalize('NFKC', quote) if not c.isspace())
    start = normalized.find(needle)
    if not needle or start < 0 or normalized.find(needle, start + 1) >= 0:
        raise InvalidOutput('Review evidence is not uniquely grounded')
    return text[positions[start]:positions[start + len(needle) - 1] + 1]


def validate_review(value: dict, original: str, candidate: str) -> dict:
    if value.get('verdict') not in ('pass', 'fact', 'uncertain'):
        raise InvalidOutput('Invalid review verdict')
    verdict = value['verdict']
    if verdict == 'pass':
        return {'outcome': 'pass', 'details': {'stage': 'review', 'issues': []}}
    if verdict == 'uncertain':
        return {'outcome': 'uncertain', 'details': {'stage': 'review', 'issues': []}}
    if any(not isinstance(value.get(key), str) for key in ('source_quote', 'candidate_quote', 'reason')) or not value['reason'].strip() or len(value['reason']) > 600:
        raise InvalidOutput('Invalid fact evidence')
    issue = {'source_quote': grounded_quote(value['source_quote'], original),
             'candidate_quote': grounded_quote(value['candidate_quote'], candidate, allow_empty=True), 'reason': value['reason']}
    return {'outcome': 'fact', 'details': {'stage': 'review', 'issues': [issue]}}


async def review(config: dict, original: str, candidate: str, hotwords: list[str], before='', after='') -> dict:
    if original == candidate:
        return {'outcome': 'pass', 'details': {'stage': 'review', 'issues': []}}
    payload = {'model': config['model'], 'messages': review_messages({'target': {'text': original}, 'hotwords': hotwords,
               'context_before': before, 'context_after': after}, {'text': candidate}), 'format': REVIEW_SCHEMA,
               'stream': True, 'think': False, 'truncate': False, 'options': {'num_ctx': config['context_length'], 'num_predict': OUTPUT_TOKENS, 'temperature': 0}}
    first = None
    for attempt in range(2):
        if requests_remaining() == 0:
            break
        try:
            value = await structured(config, payload)
            if config.get('request_policy_version') == 2:
                try:
                    return validate_review(value, original, candidate)
                except InvalidOutput as exc:
                    if value.get('verdict') == 'fact':
                        # A grounding defect is uncertainty, not a pass or a
                        # reason to ask the deterministic reviewer to vote again.
                        return {'outcome': 'uncertain', 'details': {'stage': 'review', 'issues': [], 'diagnostic': str(exc)[:400]}}
                    raise
            result = validate_review(value, original, candidate)
            if result['outcome'] == 'pass':
                return result if first is None else {'outcome': 'uncertain', 'details': {'stage': 'review', 'issues': []}}
            if result['outcome'] == 'uncertain':
                return result
            if first is not None:
                return result
            first = result
            payload['messages'][0]['content'] += '\n这是独立复查：只报告确定的事实差异。合理去重和风格改变必须判 pass。'
        except (InvalidOutput, json.JSONDecodeError):
            if config.get('request_policy_version') == 2:
                payload['messages'].append({'role': 'user', 'content': 'Previous response was invalid JSON or had an invalid verdict. Return only the required review JSON schema.'})
            continue
    return {'outcome': 'uncertain' if first else 'unavailable', 'details': {'stage': 'review', 'issues': []}}


async def repair_seam(config: dict, left: dict, right: dict, hotwords: list[str]) -> tuple[str, str]:
    """Replace only a bounded junction; persisted originals remain authoritative."""
    # Reserve a disjoint suffix for the next seam when this is a short middle
    # part. Once an incoming prefix has moved left, the next seam only sees the
    # unconsumed suffix, including after pause/restart.
    head_size = min(160, len(right['text']) // 2 if right['source']['forced_after'] else len(right['text']))
    tail, head = left['text'][-160:], right['text'][:head_size]
    if not tail or not head:
        return left['text'], right['text']
    source = left['source']['original_text'] + right['source']['original_text']
    unit = {'ordinal': 0, 'speaker': left['source'].get('speaker'), 'original_text': source}
    payload = payload_for(config, [unit], hotwords, '', '')
    content = json.loads(payload['messages'][1]['content'])
    content['junction_draft'] = tail + '\n' + head
    content['editing_goal'] = '只整理 junction_draft 中因分批产生的重复、半句话和标点。target仅供核对事实；不要输出 junction_draft 之外的信息。只输出接缝正文。'
    payload['messages'][1]['content'] = json.dumps(content, ensure_ascii=False)
    try:
        joined = clean_output(await streamed_text(config, payload), tail + head)
        if len(joined) > len(tail) + len(head) + 64:
            raise InvalidOutput('Seam exceeds its bounded edit window')
        return left['text'][:-len(tail)] + joined, right['text'][len(head):]
    except InvalidOutput:
        return left['text'], right['text']


def reading_result(result: dict, run_id: str, *, complete: bool = False) -> dict:
    run, units = store.snapshot(run_id)
    insights = run['insights']
    if not run['published']:
        raise ValueError('请等待优化完成后导出 / Export requires a completed draft')
    if source_hash(result, source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
        raise ValueError('原文已变化，请重新优化 / Source text changed; regenerate the draft')
    if run['config'].get('reading_plan_version') == 3:
        from .optimization_chapters import document
        return document(result, run, units)
    current = {s['id']: s for s in result.get('segments', [])}
    scenes = deepcopy(result.get('video', {}).get('scenes', []))
    for scene in scenes:
        scene['paragraphs'] = []
        scene['title_summary'] = insights['scenes'].get(scene['id'])
    indexed_scenes = scene_index(scenes)
    scene_positions = {scene['id']: i for i, scene in enumerate(scenes)}
    values = []
    for unit in units:
        first = current.get(unit['segment_ids'][0], {})
        related = (unit.get('scene_ids', []) if run['config'].get('prompt_version', 1) >= 7 else
                   sorted({scene['id'] for span in unit['sources'] for scene in matching_scenes(indexed_scenes, span['start'], span['end'])}, key=scene_positions.__getitem__))
        value = {**unit, 'omitted': unit['text'] == '', 'speaker': first.get('speaker', unit.get('speaker')),
                 'speaker_label': first.get('speaker_label', unit.get('speaker_label')),
                 'merged_source_count': len(set(unit['segment_ids'])), 'scene_ids': related}
        if run['config'].get('packet_layout_version') == 1 and value['text']:
            from .optimization_packet_policy import reading_layout
            value['text'] = reading_layout(value['text'])
        value['group_summary'] = insights['groups'].get(str(unit['ordinal']))
        if unit.get('_detail_sources') and value['group_summary']:
            value['group_summary'] = {**value['group_summary'], 'subgroups': [
                {**insights['groups']['d:' + detail['id']], 'id': 'd:' + detail['id'],
                 'start': detail['start'], 'end': detail['end']}
                for detail in unit['_detail_sources']]}
        value.pop('_detail_sources', None)
        values.append(value)
        if scenes:
            if run['config'].get('prompt_version', 1) >= 6:
                owner = scenes[scene_positions[related[0]]] if related else scenes[0]
            else:
                owner = max(scenes, key=lambda scene: max(0, min(unit['end'], scene['end']) - max(unit['start'], scene['start'])))
            owner['paragraphs'].append(value)
    blocks = []
    if run['config'].get('reading_plan_version') == 2:
        from . import optimization_topics
        from .reading_plan import outline
        projected = outline(result, optimization_topics.read(run_id)['result'], units, insights.get('blocks', {}))
        blocks = projected['items']
    fields = ('review_state', 'reviewed_units', 'uncertain_units', 'unavailable_units', 'basic_cleanup_units')
    return {'run_id': run_id, 'complete': bool(run['published']), 'model': run['model'],
            'prompt_version': run['config'].get('prompt_version', 1), 'rewrite_mode': run['config'].get('rewrite_mode'),
            'needs_review_units': run['needs_review_units'], 'paragraphs': values, 'scenes': scenes,
            'reading_plan_version': run['config'].get('reading_plan_version', 1), 'reading_blocks': blocks,
            'summary_status': insights['summary_status'], 'review_total_units': run['total_units'], **{field: run[field] for field in fields}}
