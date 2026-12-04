"""Run joint prose/insight packets with selective, independent fact review."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from difflib import SequenceMatcher
import hashlib
import json
import re
import time
import unicodedata

from . import optimization_budget as calls
from . import optimization_compact as compact
from . import optimization_engine as engine
from . import optimization_joint as joint
from . import optimization_joint_claims as claims
from . import optimization_packet_policy as policy
from . import optimization_packet_store as checkpoints
from . import optimization_packets as packets
from . import optimization_provider as provider
from . import optimization_store as store
from . import optimization_summaries as insights
from .optimization_concurrency import ordered_maps
from .optimization_source_guard import conflict


# Scope, attribution and quantities in a changed clause need an independent
# reader. The unmodified parts of a long speaker turn do not trigger this gate.
SENSITIVE = re.compile(
    r'\d|[一二两三四五六七八九十百千万亿]|[%％℃$€￥]|[?？]|不|没|未|仅|只|否|先|再|才|若|如|'
    r'否则|必须|应该|可能|或许|估计|认为|觉得|希望|负责|要求|建议|据说|说|我|你|他|她|'
    r'比|由|主要|因为|导致|所以|必须|已经|通过后|吗|呢|吧|周|星期|公司|团队|部门|'
    r"\b(?:no|not|never|only|unless|if|before|after|might|must|may|should|think|said|"
    r"because|percent|million|who|why|how|they|we|you|he|she|I)\b|n['’]t\b", re.I)
CLAIM_MARKS = re.compile(r'[?？]|[+−–%％]|(?<=\d)[.,:/-](?=\d)')
STYLE_FILLER = re.compile(r'(^|[，,。；;：:\s])(?:那个|呃+|额+|嗯+)[，,\s]+|\b(?:uh|um)\b[ ,]*', re.I)


def literal_key(text: str) -> str:
    text = unicodedata.normalize('NFKC', text).casefold()
    # Keep every word boundary in alphabetic text and the position of question
    # and quantity symbols. In particular, "1.5" and "15" remain different.
    return re.sub(r'\s+', ' ', text).strip()


def literal_pair(source: str, candidate: str) -> bool:
    if candidate in (source, policy.literal_cleanup(source), policy.format_paragraphs(policy.literal_cleanup(source))):
        return True
    return literal_key(STYLE_FILLER.sub(r'\1', source)) == literal_key(STYLE_FILLER.sub(r'\1', candidate))


def risky_change(source: str, candidate: str) -> bool:
    if literal_pair(source, candidate):
        return False
    if (SENSITIVE.search(source + candidate) or CLAIM_MARKS.findall(source) != CLAIM_MARKS.findall(candidate)
            or policy.TERMS.findall(source) != policy.TERMS.findall(candidate)):
        return True
    match = SequenceMatcher(None, source, candidate, autojunk=False)
    changes = [(b - a, d - c) for op, a, b, c, d in match.get_opcodes() if op != 'equal']
    return (match.ratio() < .86 or len(changes) > 2 or sum(max(old, new) for old, new in changes) > 8
            or not source or not candidate)


def changed_ranges(source: str, candidate: str) -> list[tuple[int, int, int, int]]:
    """Align complete, ordered source clauses. Never manufacture replacement text."""
    left, right = joint.clauses(source), joint.clauses(candidate)
    def offsets(parts):
        bounds = [0]
        for part in parts:
            bounds.append(bounds[-1] + len(part))
        return bounds
    a, b = offsets(left), offsets(right)
    changes = []
    for op, i, j, k, l in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if op == 'equal':
            continue
        if j - i == l - k and j - i > 1 and all(
                SequenceMatcher(None, left[x], right[y], autojunk=False).ratio() >= .5
                for x, y in zip(range(i, j), range(k, l))):
            changes.extend((a[x], a[x + 1], b[y], b[y + 1]) for x, y in zip(range(i, j), range(k, l)))
        else:
            changes.append((a[i], a[j], b[k], b[l]))
    return changes


def review_context(units: list[dict]):
    owners: dict[str, set[str]] = {}
    for u in units:
        if u.get('text'):
            owners.setdefault(policy.SourceOwnership.normalize(u['text']), set()).add(
                policy.SourceOwnership.normalize(u['original_text']))
    duplicates = {text for text, sources in owners.items() if len(sources) > 1}
    return duplicates, compact.CompactOwnership([u['original_text'] for u in units])


def flagged(source: str, candidate: str, context) -> list[tuple[int, int, int, int]]:
    if literal_pair(source, candidate):
        return []
    changes = changed_ranges(source, candidate)
    duplicates, ownership = context
    if (policy.SourceOwnership.normalize(candidate) in duplicates or conflict(source, candidate)
            or ownership.error(source, candidate)):
        return changes
    return [(a, b, c, d) for a, b, c, d in changes if risky_change(source[a:b], candidate[c:d])]


def review_payload(config: dict, rows: list[dict]) -> dict:
    terms = list(dict.fromkeys(term for row in rows for term in row['terms']))
    request = policy.payload({**config, '_hotwords': terms}, rows, 'review')
    request['format'] = compact.obj(**{r['id']: {'$ref': '#/$defs/verdict'} for r in rows})
    request['format']['$defs'] = {'verdict': policy.REVIEW_SCHEMA}
    request['options']['num_predict'] = config.get('max_output_tokens', 4096)
    records = json.loads(request['messages'][-1]['content'])
    request['messages'][-1]['content'] = json.dumps(records, ensure_ascii=False, separators=(',', ':'))
    return request


def pack_reviews(config: dict, rows: list[dict], *, oversized: list[dict] | None = None) -> list[list[dict]]:
    # Same full-source fact-only envelope exercised by the paired fixture,
    # with an additional output-token bound for smaller configured windows.
    cap = min(24, max(1, config.get('max_output_tokens', 4096) // 125))
    packs, pack, chars = [], [], 0
    for row in rows:
        length = len(row['original_text'])
        if pack and (len(pack) >= cap or chars + length > 3600
                     or not engine.request_fits(config, review_payload(config, pack + [row]))):
            packs.append(pack)
            pack, chars = [], 0
        if not pack and not engine.request_fits(config, review_payload(config, [row])):
            if config.get('joint_workflow_version') == 2:
                # A complete comparison contains both the source and its rewrite.
                # Even when generation fit, this optional review may not.
                if oversized is not None:
                    oversized.append(row)
                continue
            raise engine.ContextWindowError('Complete independent review exceeds configured context')
        pack.append(row)
        chars += length
    if pack:
        packs.append(pack)
    return packs


def review_rows(units: list[dict], hotwords: list[str], context) -> list[dict]:
    catalog = {str(i): {'source': u['original_text']} for i, u in enumerate(units)}
    terms = compact.term_index(hotwords, catalog)
    rows = []
    for i, unit in enumerate(units):
        source, text = unit['original_text'], unit.get('text')
        if text is None or unit.get('review_outcome') not in (None, 'pending'):
            continue
        ranges = flagged(source, text, context)
        if ranges:
            rows.append({'id': str(i), 'original_text': source, 'candidate': text,
                         'ranges': ranges, 'terms': terms[str(i)]})
    return rows


def review_packs(config: dict, units: list[dict], hotwords: list[str]) -> list[list[dict]]:
    return pack_reviews(config, review_rows(units, hotwords, review_context(units)))


def resolve_review(row: dict, unit: dict, value: object, context, *, reason: str | None = None) -> dict:
    source, candidate = row['original_text'], row['candidate']
    old = unit.get('review_details') or {}
    details = {'stage': 'review', 'issues': [], **old}
    independent = False
    try:
        if not isinstance(value, dict):
            raise engine.InvalidOutput('No independent verdict')
        result = engine.validate_review(value, source, candidate)
        independent = True
    except (engine.InvalidOutput, ValueError, TypeError, KeyError):
        result = {'outcome': 'uncertain'}
    outcome = result['outcome']
    # A contradictory pass cannot clear independent source ownership evidence.
    if outcome == 'pass':
        if issue := claims.concern(source, candidate):
            outcome = 'uncertain'
            details['diagnostic'] = issue
        elif (conflict(source, candidate) or context[1].error(source, candidate)
              or policy.SourceOwnership.normalize(candidate) in context[0]):
            outcome = 'uncertain'
    if independent:
        details['independent_model'] = True
        details['independent_verdict'] = result['outcome']
    if outcome == 'pass':
        details.setdefault('method', 'independent_model')
        return {'outcome': 'pass', 'details': details}

    # All edits in flagged, aligned source intervals revert together. If the
    # reviewer identifies a different error as well, use its uniquely grounded
    # evidence to restore that changed interval.
    ranges = set(row['ranges'])
    if outcome == 'fact':
        issue = result['details']['issues'][0]
        source_at = source.index(issue['source_quote'])
        target_at = candidate.index(issue['candidate_quote']) if issue['candidate_quote'] else None
        matched = [(a, b, c, d) for a, b, c, d in changed_ranges(source, candidate)
                   if (a < source_at + len(issue['source_quote']) and b > source_at)
                   or (target_at is not None and c < target_at + len(issue['candidate_quote']) and d > target_at)]
        ranges.update(matched)
        if not matched:
            # Evidence can quote an unchanged sentence whose surrounding edits
            # changed its meaning. Without a defensible local boundary, restore
            # all changes within this speaker's immutable reading unit.
            ranges.update(changed_ranges(source, candidate))
    restored = candidate
    for a, b, c, d in sorted(ranges, reverse=True):
        restored = restored[:c] + source[a:b] + restored[d:]
    if claims.concern(source, restored):
        # A scope change can span a changed clause and its unchanged neighbor.
        # Repair the complete bounded source if local intervals leave it open.
        restored = source
        ranges = set(changed_ranges(source, candidate))
    if restored == candidate or flagged(source, restored, context):
        raise engine.InvalidOutput('Conflicting candidate could not be restored from its own source')
    spans = {(x['start'], x['end']) for x in details.get('restored_spans', [])}
    spans.update((a, b) for a, b, _, _ in ranges)
    details.update(method='source_restored', candidate_outcome=outcome, restoration_reason=reason or outcome,
                   restored_spans=[{'start': a, 'end': b} for a, b in sorted(spans)])
    return {'outcome': 'pass', 'details': details, 'candidate': candidate, 'restored_text': restored,
            'generation_method': 'basic_cleanup' if restored == source else 'mixed'}


def key_for(stage: str, rows: list[dict]) -> str:
    fields = [(r['id'], r.get('need', [])) for r in rows]
    return stage + ':' + hashlib.sha256(store.encode(fields).encode()).hexdigest()[:16]


def pending_rows(keys, items: dict, required: dict, pending: set | None, errors: dict,
                 *, auxiliary: bool = False) -> list[dict]:
    rows = []
    for key in keys:
        item = items[key]
        unfinished = {'body': not auxiliary and 'unit' in item and item['unit'].get('text') is None,
                      'title': pending is None or ('scene', item.get('scene')) in pending,
                      'summary': pending is None or ('group', item.get('group')) in pending}
        fields = [name for name in required[key] if unfinished[name]]
        if fields:
            row = joint.row(key, item, fields)
            if key in errors:
                row['repair'] = ' / '.join(f'{name}: {errors[key][name]}' for name in fields if name in errors[key])[:240]
            rows.append(row)
    return rows


def field_errors(items: dict, previous: dict) -> dict:
    errors = {}
    for key, item in items.items():
        for field, kind in (('summary', 'group'), ('title', 'scene')):
            if error := previous.get((kind, item.get(kind))):
                errors.setdefault(key, {})[field] = error
    return errors


def record_generation_progress(stalled: dict[str, int], rows: list[dict], *,
                               truncated: bool, completed_fields: int) -> None:
    """Zero marks a first stall. A positive limit applies only to that row."""
    for row in rows:
        key = row['id']
        if truncated and not completed_fields:
            stalled[key] = (len(rows) + 1) // 2 if key in stalled else 0
        else:
            stalled.pop(key, None)


def repair_packs(config: dict, rows: list[dict], terms: dict,
                 stalled: dict[str, int] | None = None) -> list[list[dict]]:
    # Keep progress-making suffixes from all original nodes in the normal
    # request-fit pool. Only rows stranded twice get a smaller private pool.
    pools = {0: {}}
    for row in rows:
        limit = (stalled or {}).get(row['id'], 0)
        short = len(policy.SourceOwnership.normalize(row['source'])) <= 4
        pools.setdefault(limit, {}).setdefault(short, []).append(row)
    groups = []
    for limit, buckets in pools.items():
        # A single clipped fragment can share a fitting packet. Its own source
        # grounding instruction still applies.
        if len(buckets) == 2 and min(map(len, buckets.values())) == 1:
            batches = [buckets[True] + buckets[False]]
        else:
            batches = buckets.values()
        for bucket in batches:
            for group in joint.packs(config, bucket, terms):
                width = limit or len(group)
                groups.extend(group[i:i + width] for i in range(0, len(group), width))
    return groups


def estimate_pending_generation(config: dict, units: list[dict], hotwords: list[str],
                                pending_insights: set | None = None, attempted=(), *,
                                previous_errors: dict | None = None) -> int:
    items = compact.catalog(config, units)
    required = {key: joint.needs(config, item) for key, item in items.items()}
    errors = field_errors(items, previous_errors or {})
    repair = []
    original = 0
    for index, (stage, ids) in enumerate(joint.prepare(config, units, hotwords)):
        rows = pending_rows(ids, items, required, pending_insights, errors)
        if f'{stage}:{index}' in attempted:
            repair.extend(rows)
        elif rows:
            original += 1
    terms = compact.term_index(hotwords, items)
    return original + len(repair_packs(config, repair, terms))


def review_deadline(config: dict, created_at: str) -> float | None:
    """Anchor the optional review budget to the original submission, including resumes."""
    seconds = config.get('joint_deadline_seconds')
    if seconds is None:
        return None
    start = datetime.fromisoformat(created_at)
    elapsed = (datetime.now(timezone.utc) - start).total_seconds()
    return time.monotonic() + seconds - max(0, elapsed)


async def execute(manager, run_id: str, *, auxiliary: bool = False) -> None:
    run = store.get(run_id)
    config, hotwords = run['config'], run['hotwords']
    units = store.units(run_id)
    items = compact.catalog(config, units)
    terms = compact.term_index(hotwords, items)
    ownership = compact.CompactOwnership([u['original_text'] for u in units])
    pending = checkpoints.pending(run_id)
    if auxiliary:
        checkpoints.begin_summaries(run_id, auxiliary=True)
    else:
        checkpoints.begin_workflow_checks(run_id, pipelined=True)
    local, summaries = [], []
    required = {}
    for key, item in items.items():
        required[key] = joint.needs(config, item)
        if not auxiliary and 'unit' in item and item['unit']['text'] is None and 'body' not in required[key]:
            text = policy.format_paragraphs(policy.literal_cleanup(item['source']))
            local.append((item['ordinal'], text, 'basic_cleanup'))
            item['unit']['text'] = text
        if not policy.meaningful(item['source']):
            for kind in ('scene', 'group'):
                if (kind, item.get(kind)) in pending:
                    summaries.append(packets.insight({'id': item[kind], 'original_text': item['source']}, kind, None))
                    pending.remove((kind, item[kind]))
    checkpoints.finalization(run_id, [], summaries, auxiliary=auxiliary, generations=local)
    attempted, previous_errors = checkpoints.joint_history(run_id)
    errors, stalled = field_errors(items, previous_errors), {}
    concurrency = max(1, min(4, config.get('compact_concurrency', 2)))
    source_recovery = config.get('joint_workflow_version') == 2
    answered = set()
    answered_rows = set()
    generation_nodes = [node for node in checkpoints.nodes(run_id) if node['stage'] == 'generation']
    if source_recovery and attempted:
        saved = insights.read(run_id)
        titles = {**saved['blocks'], **saved['scenes']}
        for key, item in items.items():
            title = titles.get(item.get('scene'), {})
            group = saved['groups'].get(item.get('group'), {})
            if (item.get('unit', {}).get('generation_method') in ('model', 'mixed') or
                    any(note.get('generation_method') in ('model', 'model_repair') for note in (title, group))):
                answered_rows.add(key)
        for node in generation_nodes:
            if node['key'] in attempted and answered_rows.intersection(node['ids']):
                answered.update(node['ids'])

    def allowance():
        return max(0, run['calls_limit'] - checkpoints.call_count(run_id))

    def remaining(keys):
        return pending_rows(keys, items, required, pending, errors, auxiliary=auxiliary)

    def restore_field(item, name, body, summaries, recovery):
        if name == 'body':
            text = item['source']
            ordinal = item['ordinal']
            details = {'method': 'source_restored', 'restored_spans': [{'start': 0, 'end': len(text)}]}
            body.append((ordinal, text, 'basic_cleanup'))
            recovery[ordinal] = details
            item['unit'].update(text=text, generation_method='basic_cleanup', review_details=details)
        else:
            kind = 'scene' if name == 'title' else 'group'
            summaries.append(joint.excerpt(item, kind))
            pending.remove((kind, item[kind]))

    async def generate(packet):
        node, rows, repair = packet
        started = time.monotonic()
        with calls.scope(run_id, 'generation', node):
            try:
                values = await manager.retry_io(lambda: joint.structured(config, joint.request(config, rows, terms)),
                                                request_limit=3 if source_recovery else 1)
            except engine.InvalidOutput:
                values = {}
        body, summaries, diagnostics, recovery = [], [], [], {}
        # One omitted row in an otherwise recognized response can restore its
        # own source after repair. A wholly unrecognized response cannot do so.
        if source_recovery and any(values.values()):
            answered.update(row['id'] for row in rows)
            answered_rows.update(key for key, fields in values.items() if fields)
        for row in rows:
            key = row['id']
            item = items[key]
            result = values.get(key, {})
            for name in row['need']:
                value = result.get(name)
                error = None
                previous = errors.get(key, {}).get(name)
                try:
                    if name == 'body':
                        spans = []
                        text, method = joint.body(config, item, value, ownership, restored_ranges=spans)
                        if method in ('mixed', 'original_restored'):
                            details = {'method': 'source_restored', 'restored_spans': spans}
                            recovery[item['ordinal']] = details
                            item['unit']['review_details'] = details
                        method = 'basic_cleanup' if method == 'original_restored' else method
                        body.append((item['ordinal'], text, method))
                        item['unit']['text'] = text
                        item['unit']['generation_method'] = method
                    else:
                        kind = 'scene' if name == 'title' else 'group'
                        summary = joint.insight(config, item, kind, value, ownership, repaired=repair)
                        summaries.append(summary)
                        pending.remove((kind, item[kind]))
                except (engine.InvalidOutput, TypeError, ValueError) as exc:
                    error = str(exc)[:140]
                    errors.setdefault(key, {})[name] = error
                    # A targeted repair delivered the same invalid field again.
                    # Keep good siblings; truncated packets can still pool their missing tail.
                    if (source_recovery and repair and error == previous and not getattr(values, 'truncated', False)
                            and (name != 'body' or key in answered_rows)):
                        restore_field(item, name, body, summaries, recovery)
                if name != 'body':
                    diagnostics.append({'kind': kind, 'id': item[kind], 'phase': 'joint:generation',
                        'outcome': 'rejected' if error else 'accepted', 'candidate': str(value or '')[:160],
                        'error': error, 'elapsed_ms': round((time.monotonic() - started) * 1000),
                        'count_only': not error})
        checkpoints.finalization(run_id, [], summaries, diagnostics, auxiliary=auxiliary,
                                 generations=body, recovery_details=recovery)
        record_generation_progress(stalled, rows, truncated=getattr(values, 'truncated', False),
                                   completed_fields=len(body) + len(summaries))

    nodes = [(n['key'], rows, False) for n in generation_nodes
             if n['key'] not in attempted and (rows := remaining(n['ids']))]
    await ordered_maps(nodes[:allowance()], concurrency, generate)
    for _ in range(3):
        rows = remaining(items)
        if not rows or not allowance():
            break
        repair = [(key_for('repair', pack), pack, True)
                  for pack in repair_packs(config, rows, terms, stalled)]
        await ordered_maps(repair[:allowance()], concurrency, generate)
    if source_recovery:
        body, summaries, recovery = [], [], {}
        for row in remaining(items):
            key = row['id']
            for name in row['need']:
                # Require evidence of a recognized packet before restoring a
                # missing body. Never skip an unattempted generation request.
                if name in errors.get(key, {}) and (name != 'body' or key in answered):
                    restore_field(items[key], name, body, summaries, recovery)
        checkpoints.finalization(run_id, [], summaries, auxiliary=auxiliary,
                                 generations=body, recovery_details=recovery)
    if remaining(items) or pending:
        if not allowance():
            raise calls.BudgetExhausted('Joint generation exhausted its budget with required fields pending')
        raise engine.InvalidOutput('Joint generation incomplete; retry the missing body, title or summary')

    if not auxiliary:
        checkpoints.begin_workflow_checks(run_id)
        await review_candidates(manager, run_id, config, units, hotwords, concurrency, allowance,
                                deadline=review_deadline(config, run['created_at']))
    checkpoints.finish_summaries(run_id)


async def review_candidates(manager, run_id: str, config: dict, units: list[dict], hotwords: list[str],
                            concurrency: int, allowance, *, deadline: float | None = None) -> None:
    context = review_context(units)
    rows = review_rows(units, hotwords, context)
    flagged_ids = {int(row['id']) for row in rows}
    local = []
    for i, unit in enumerate(units):
        if i not in flagged_ids and unit['text'] is not None and unit.get('review_outcome') in (None, 'pending'):
            details = {'stage': 'review', 'issues': [], 'method': 'local_check', **(unit.get('review_details') or {})}
            local.append((i, {'outcome': 'pass', 'details': details}))
    oversized = []
    packs = pack_reviews(config, rows, oversized=oversized)
    for row in oversized:
        i = int(row['id'])
        restored = resolve_review(row, units[i], None, context, reason='missing_verdict')
        restored['details']['diagnostic'] = 'Complete independent review exceeds configured context'
        local.append((i, restored))
    checkpoints.finalization(run_id, local, [])
    available = allowance()
    missing = []
    time_limited = []
    budget_limited = []
    transport_attempts = 3 if config.get('joint_workflow_version') == 2 else 1
    # Mandatory model fields have already been checkpointed. Leave a small
    # window to persist restores and publish, accounting for each actual call.
    def too_late():
        return deadline is not None and deadline - time.monotonic() <= 10

    async def review(pack):
        if too_late():
            time_limited.extend(pack)
            return
        request = review_payload(config, pack)
        with calls.scope(run_id, 'review', key_for('review', pack)):
            try:
                # Leave time for all restorations, publication and HTML rendering.
                limit = None if deadline is None else max(0., deadline - time.monotonic() - 7)
                async with asyncio.timeout(limit) as cutoff:
                    result = await manager.retry_io(lambda: packets.structured(config, request),
                                                    request_limit=transport_attempts)
            except calls.BudgetExhausted:
                if config.get('joint_workflow_version') != 2:
                    raise
                # A concurrent packet or retry reserved the last paid request.
                budget_limited.extend(pack)
                return
            except TimeoutError:
                if not cutoff.expired():
                    raise
                time_limited.extend(pack)
                return
            except (engine.InvalidOutput, provider.OutputLimitError):
                result = {}
        accepted = []
        for row in pack:
            value = result.get(row['id'])
            if not isinstance(value, dict) or value.get('verdict') not in ('pass', 'fact', 'uncertain'):
                missing.append(row)
                continue
            i = int(row['id'])
            accepted.append((i, resolve_review(row, units[i], value, context)))
        checkpoints.finalization(run_id, accepted, [])

    await ordered_maps(packs[:available], concurrency, review)
    unattempted = [row for pack in packs[available:] for row in pack]
    if missing and allowance() and not too_late():
        retry = pack_reviews(config, sorted(missing, key=lambda row: int(row['id'])))
        missing.clear()
        available = allowance()
        await ordered_maps(retry[:available], concurrency, review)
        unattempted += [row for pack in retry[available:] for row in pack]
    restored = []
    for group, reason in [(time_limited, 'deadline'), (unattempted + budget_limited, 'call_budget'),
                          (missing, 'deadline' if too_late() else 'missing_verdict')]:
        for row in group:
            i = int(row['id'])
            restored.append((i, resolve_review(row, units[i], None, context, reason=reason)))
    checkpoints.finalization(run_id, restored, [])
