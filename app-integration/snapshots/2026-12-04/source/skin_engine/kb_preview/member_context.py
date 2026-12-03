"""Scoped cross-review observations in the existing consent-bound encrypted vault.

No client-provided memory, account profile, external model or independent TTL.
Source bindings remain live dependencies; dependent records inherit the earliest
source expiry. Only explicit new answers renew observation confirmation time.
"""
from copy import deepcopy
from datetime import date
import json

from ..config_loader import load
from ..app_quota_operation import _issue_server_quota_operation_context
from .app_bridge import digest

POLICY = load('member_context_reuse')
VERSION = POLICY['version']


def scope(doc, key):
    if '|' not in key:
        return None
    uid, field = key.split('|', 1)
    rid, period = uid.rsplit('~', 1)
    row = next((r for r in doc['rows'] if r['id'] == rid), None)
    if row is None or period not in ('morning', 'evening'):
        return None
    slots = {'morning':['morning'], 'evening':['evening'], 'both':['morning','evening']}.get(row['schedule'], [])
    if period not in slots:
        return None
    return dict(product_id=row['product_id'], product_version=doc['product_versions'].get(row['product_id']),
                period=period, site=row['site'], frequency=row['frequency'], field=field)


def remap(doc, target):
    for row in doc['rows']:
        key = row['id'] + '~' + target['period'] + '|' + target['field']
        if scope(doc, key) == target:
            return key
    return None


def source_bindings(ctx, source):
    from . import member_completion, member_result
    op = _issue_server_quota_operation_context(source['operation_ref'], 'routine_review')
    return [member_completion._admission(ctx, op), member_result.binding(ctx, op)]


def validate_sources(ctx, sources):
    """Original owner/consent/binding/expiry checks, repeated under request locks."""
    if not isinstance(sources, list) or len(sources) > POLICY['max_sources']:
        raise ValueError('Bounded context sources required')
    if sources and getattr(ctx.store,'transaction_authority',None) is not None:
        bindings=[b for source in sources for b in source_bindings(ctx,source)]
        rows=ctx.validate_read_records(bindings)
        from ..miray_closed_loop_envelope_store_test import _time
        expiries=[r['delete_after'] for r in rows if r['delete_after']]
        return min(expiries,key=_time) if expiries else None
    expiries = []
    for source in sources:
        for binding in source_bindings(ctx, source):
            rows = ctx._metadata_many([binding.record_ref])
            if len(rows) != 1:
                raise PermissionError('Context source unavailable; start a new review')
            ctx.read(binding=binding)
            if rows[0]['delete_after']:
                expiries.append(rows[0]['delete_after'])
    from ..miray_closed_loop_envelope_store_test import _time
    return min(expiries, key=_time) if expiries else None


def entries(doc, source):
    """Flatten provenance; inherited observations never become newly collected."""
    review = doc.get('afa_review', {})
    memory = review.get('memory', {})
    if memory and memory.get('version') != VERSION:
        raise ValueError('Unsupported remembered context policy')
    items = {digest(i['scope']): deepcopy(i) for i in memory.get('items', [])}
    risks = deepcopy(memory.get('risks', []))
    if review.get('memory_safety') == 'ordinary':
        risks = []
    if review.get('version') in ('member-whole-afa-v11', 'member-whole-afa-v12', 'member-whole-afa-v13', 'member-whole-afa-v14', 'member-whole-afa-v15', 'member-whole-afa-v16'):
        if review['version'] in ('member-whole-afa-v13', 'member-whole-afa-v14', 'member-whole-afa-v15', 'member-whole-afa-v16'):
            from .member_review_questions import POLICY as clarity, pair
        else:
            from .member_question_clarity import POLICY as clarity, pair
        explicit = dict([*review.get('history', []), *review.get('corrections', {}).items()])
        def resolved(risk):
            target = risk.get('scope')
            key = remap(doc, target) if target else None
            return (key and target['field'] in clarity['fields']
                    and all(explicit.get(k) == 'ordinary' for k in pair(key)))
        risks = [risk for risk in risks if not resolved(risk)]
    for key, value in [*review.get('history', []), *review.get('corrections', {}).items()]:
        target = scope(doc, key)
        if target:
            # Latest explicit nonanswer replaces older known facts as well.
            items[digest(target)] = dict(scope=target, value=value, confirmed_at=review['day'], source=source)
        if value in POLICY['risk_values'] or (key.startswith('product_comfort:') and value == 'yes'):
            risks.append(dict(scope=target, source=source, confirmed_at=review['day']))
    if doc.get('context', {}).get('discomfort') == 'current':
        risks.append(dict(scope=None, source=source, confirmed_at=review['day']))
    # One latest unresolved signal per scope, rather than an unbounded chain
    # of duplicate reports on every subsequent saved review.
    risks = {digest(r['scope']): r for r in risks}
    return list(items.values()), list(risks.values())


def collect(domain, doc):
    """Read the latest completed review, retaining its flattened earlier facts."""
    from . import member_completion
    ctx = domain.original
    page = member_completion.list_in_transaction(domain, limit=1)
    review = doc['afa_review']
    memory = dict(version=VERSION, items=[], risks=[], sources=[])
    if not page['records']:
        review['memory'] = memory
        return None
    source = {'operation_ref': page['records'][0]['operation_ref']}
    bindings = source_bindings(ctx, source)
    record = json.loads(ctx.read(binding=bindings[0]))
    if record.get('schema') != 'poppy-kb-submission-v1':
        raise ValueError('Invalid context admission')
    previous = record['replay']['input']
    if 'afa_review' not in previous:
        review['memory'] = memory
        return None
    candidates, risks = entries(previous, source)
    today = date.fromisoformat(review['day'])
    for item in candidates:
        target, value = item['scope'], item['value']
        field = target['field']
        # Current states, safety absence, exposure and actual-use assertions
        # never become reusable habits. Nonanswers on habits suppress repetition.
        if review['version'] in ('member-whole-afa-v13', 'member-whole-afa-v14', 'member-whole-afa-v15', 'member-whole-afa-v16'):
            from .member_review_questions import POLICY as clarity
        else:
            from .member_question_clarity import POLICY as clarity
        confirmation = review['version'] in (clarity['version'], 'member-whole-afa-v12', 'member-whole-afa-v14', 'member-whole-afa-v15', 'member-whole-afa-v16') and field in clarity['fields']
        if (field not in POLICY['habit_fields'] and not confirmation) or remap(doc, target) is None:
            continue
        age = (today - date.fromisoformat(item['confirmed_at'])).days
        validity = POLICY['nonanswer_valid_days'] if value in POLICY['nonanswers'] else POLICY['habit_valid_days']
        if confirmation:
            validity = clarity['confirmation_valid_days']
        if 0 <= age < validity:
            memory['items'].append(item)
    memory['risks'] = [r for r in risks if r['scope'] is None or remap(doc, r['scope']) is not None]
    # Deduplicate source dependencies. If an inherited source is no longer live,
    # do not recover its value from the newer record that merely referenced it.
    sources = {i['source']['operation_ref']: i['source'] for i in memory['items'] + memory['risks']}
    if len(sources) > POLICY['max_sources']:
        raise ValueError('Bounded context sources required')
    source_refs = {ref: [b.record_ref for b in source_bindings(ctx, candidate)]
                   for ref, candidate in sources.items()}
    wanted = {record_ref for refs in source_refs.values() for record_ref in refs}
    # Metadata is a single bounded read, rather than two records per source.
    # This is only eligibility filtering: the final validate_sources below
    # still decrypts/checks exact bindings and freshly validates every live
    # descriptor, ciphertext, consent and deadline under the original locks.
    rows = ctx._metadata_many(sorted(wanted)) if wanted else []
    by_ref = {row['record_ref']: row for row in rows}
    if len(by_ref) != len(rows) or not set(by_ref) <= wanted:
        raise PermissionError('Exact context source metadata required')
    live = {}
    for ref, candidate in sources.items():
        rows = [by_ref[r] for r in source_refs[ref] if r in by_ref]
        from ..miray_closed_loop_envelope_store_test import _time
        if len(rows) != 2 or any(r['delete_after'] and _time(r['delete_after']) <= ctx.now for r in rows):
            continue
        live[ref] = candidate
    memory['items'] = [i for i in memory['items'] if i['source']['operation_ref'] in live]
    memory['risks'] = [r for r in memory['risks'] if r['source']['operation_ref'] in live]
    memory['sources'] = list(live.values())
    review['memory'] = memory
    return validate_sources(ctx, memory['sources'])


def habit_questions(env):
    return {base['target']+'|'+q['field']: {**q, 'id':base['target']+'|'+q['field'], 'scope':base['target']}
            for judge, base in env['groups'] for q in judge.questions.values()
            if q['field'] in POLICY['habit_fields']}


def seed(env, review, doc):
    """Create zero-cost AFA inputs and editable controls from eligible facts."""
    from ..dev_afa.decision import observation
    if review['memory'].get('version') != VERSION:
        raise ValueError('Unsupported remembered context policy')
    registry = {base['target']+'|'+q['field']: {**q, 'id':base['target']+'|'+q['field'], 'scope':base['target']}
                for judge, base in env['groups'] for q in judge.questions.values()}
    answers, reused = {}, []
    for item in review.get('memory', {}).get('items', []):
        key = remap(doc, item['scope'])
        q = registry.get(key)
        if not q or item['value'] not in q['choices']:
            continue
        obs = observation(item['value'], 0, at=item['confirmed_at'])
        obs['reference'] = item['source']['operation_ref'] + ':' + digest(item['scope'])
        answers[key] = obs
        reused.append((q, item))
    return answers, reused
