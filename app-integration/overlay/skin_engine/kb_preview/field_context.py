"""Lossless service context, separate from acquisition and proposal acceptance.

No DB, model, clock or evaluator calls. Existing reviews without the explicit
pin retain their original serialization and explanation contract.
"""
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ..config_loader import load
from .app_bridge import digest
from .member_afa_v5 import UnavailablePinnedContract


@lru_cache(maxsize=1)
def implementation():
    return digest([sha256(Path(__file__).with_name(n).read_bytes()).hexdigest()
                   for n in ('field_context.py', 'context_explanations.py')])


def binding():
    return {'version': load('afa_context')['version'], 'implementation': implementation(),
            'policy': digest(load('afa_context'))}


def enable(doc, envelope):
    if not load('afa_context')['new_reviews_enabled'] or 'recommendation_contract' not in doc['afa_review']:
        return
    doc['afa_review']['field_context_contract'] = binding()
    products = envelope['portfolio']['products']
    if len(products) != len(doc['rows']):
        raise ValueError('Portfolio row identity mismatch')
    if any(row['product_id'] not in (product['id'], 'TEMP-' + product['id'])
           for row, product in zip(doc['rows'], products)):
        raise ValueError('Portfolio product identity mismatch')
    doc['routine_source'] = {'revision': envelope['revision'], 'rows': {
        row['id']: {'product_id': row['product_id'], 'portfolio_product_id': product['id'],
                    'frequency': product['frequency'], 'projected_frequency': ('regular' if product['frequency'] == '7' else 'occasional' if product['frequency'] in ('1','2','3','4','5','6') else 'unknown'),
                    'weekly_plan': deepcopy(envelope['portfolio'].get('weekly_plans', {}).get(product['id']))}
        for row, product in zip(doc['rows'], products)}}


def validate(doc):
    pin = doc.get('afa_review', {}).get('field_context_contract')
    if pin is not None and pin != binding():
        raise UnavailablePinnedContract('Original field context contract required')
    return pin is not None


def attach(plan, doc, env, controls, display):
    """Only at completion, using the already prepared environment."""
    if not validate(doc):
        return
    from .recommendation_plan import _facts
    facts = _facts(doc, env, controls)
    explicit = {k for k, _ in doc['afa_review']['history']} | set(doc['afa_review'].get('corrections', {}))
    for fact_id, fact in facts.items():
        for metadata_key in ('observed_at', 'source', 'reference', 'validity'):
            fact.setdefault(metadata_key, None)
        fact['nonresponse_reason'] = fact['value'] if fact.get('state') in ('unknown', 'skipped', 'declined', 'conflicting') else None
        fact['reused'] = fact_id not in explicit and str(fact.get('reference', '')).startswith('sha256:')
    rows = []
    original = doc.get('routine_source', {}).get('rows', {})
    for row in doc['rows']:
        origin = original.get(row['id'])
        valid = bool(origin and not origin.get('invalidated') and origin['product_id'] == row['product_id']
                     and origin['projected_frequency'] == row['frequency'])
        raw = origin['frequency'] if valid else None
        rows.append({'row_id': row['id'], 'product_id': row['product_id'], 'name': row.get('temporary_name'),
                     'product_version': doc.get('product_versions', {}).get(row['product_id']),
                     'schedule': row['schedule'], 'site': row['site'], 'period_orders': deepcopy(row.get('period_orders', {})),
                     'frequency': {'raw_value': raw, 'derived_category': row['frequency'],
                         'value_kind': 'routine_configuration', 'unit': 'days_per_week',
                         'nonresponse_reason': raw if raw in ('unknown', 'user_does_not_remember', 'user_refused') else None,
                         'validity': 'current_portfolio' if valid else 'original_value_unavailable',
                         'observed_at': None, 'source': 'portfolio' if valid else None},
                     'weekly_plan': deepcopy(origin['weekly_plan']) if valid else None})
    context = {'schema': load('afa_context')['version'], 'portfolio_revision': doc.get('portfolio_revision'),
               'routine': rows, 'uses': deepcopy(display['uses']), 'facts': facts,
               'termination': plan['termination'], 'judgment': deepcopy(plan['judgment']),
               'unresolved': list(plan['unresolved']), 'execution': deepcopy(plan['execution']),
               'relations': deepcopy(plan['relations']), 'execution_observation': 'NOT_COLLECTED'}
    plan['context'] = context
    # Freeze public labels with the result. Reopening must not consult today's
    # trigger registry or silently reinterpret an older plan.
    plan['context_display'] = public_details(plan)
    plan['basis']['context_sha256'] = digest(context)
    plan['plan_revision'] = digest(plan['basis'])
    plan['plan_id'] = 'plan:' + digest({k: v for k, v in plan.items() if k not in ('plan_id', 'plan_revision')})


def public_details(plan):
    """Reviewed relation semantics only; no private facts or raw internal refs."""
    groups = []
    cfg = load('afa_context')
    uses = {u['id']: u for u in plan['context']['uses']}
    rows = {r['product_id']: r for r in plan['context']['routine']}
    for relation in plan['relations']:
        members = []
        for key in relation.get('alternatives', relation.get('members', [])):
            use = uses.get(key.removeprefix('owned_moisturize:'))
            if use:
                row = rows.get(use['product_id'], {})
                period = {'morning': '아침', 'evening': '저녁'}.get(use.get('session'), '사용 시간 미확인')
                members.append({'use_id': use['id'], 'selected': key in relation['members'],
                                'label': (row.get('name') or '등록한 보습 제품') + ' · ' + period})
        if members:
            groups.append({'kind': relation['kind'], 'members': members})
    return {'schema': cfg['display_version'], 'groups': groups,
            'execution': [{'unit_id': u['unit_id'], 'selected': u['execution_binding'].get('selected', True),
                           'start_condition': cfg['trigger_labels'].get(u['execution_binding'].get('next_step_trigger_ref')),
                           'reason': ({'BLOCKED': '이번에는 하기 어렵다고 알려주셨어요.',
                                       'DECLINED': '이번에는 하지 않기로 했어요.'}.get(u['execution_stage'])
                                      if u['execution_binding'].get('reason_ref') == 'user_report' else None)}
                          for u in plan['units']]}
