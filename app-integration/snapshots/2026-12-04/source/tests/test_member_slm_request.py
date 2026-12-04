import json

import pytest

from skin_engine.kb_preview.app_bridge import digest
from skin_engine.kb_preview.member_slm_request import from_saved_result


def saved():
    row = dict(row_id='r1', product_id='catalog-lotion', product_version='version1',
               period_orders={'morning': 1, 'evening': 1}, site='face', schedule='both',
               frequency={'raw_value': '7'}, weekly_plan=None, catalog_facts={
                   'version': 'version1', 'formula_version': 'formula1', 'formula_verified': True,
                   'name': '로션', 'category': 'lotion', 'fragrance_present': True})
    ctx = dict(schema='poppy-context-v2', routine=[row], facts={}, uses=[],
               termination='ALL_TARGET_DECISIONS_RESOLVED', judgment={'status': 'COMPLETE'})
    for period, answer in [('morning', 'after_washing'), ('evening', 'skipped')]:
        scope = 'r1~' + period
        key = scope + '|method.timing'
        reused = period == 'morning'
        ctx['facts'][key] = dict(field='method.timing', scope=scope, value=answer,
                                 state='known' if reused else 'skipped', source='user_report',
                                 reference='private-old-operation' if reused else key, reused=reused,
                                 observed_at='2026-11-29', validity='this_confirmed_review')
        ctx['uses'].append({'id': scope})
    return dict(product_versions={'catalog-lotion': 'version1'}, selection={'action': 'present'},
                behavior_guidance={'actions': [{'action': 'private-action'}]},
                recommendation_plan={'context': ctx, 'basis': {'context_sha256': digest(ctx)}})


def test_projects_only_scoped_answers_and_original_catalog_evidence():
    result = saved()
    req = from_saved_result(result)
    assert req['mode'] == 'solution'
    am, pm = (req['confirmed_observations']['r1~' + period + '|method.timing'] for period in ('morning', 'evening'))
    assert am['value'] == 'after_washing'
    assert pm['state'] == 'declined' and pm['value'] is None
    assert req['context']['scoped_answers']['r1~evening|method.timing']['raw_value'] == 'skipped'
    assert req['context']['scoped_answers']['r1~morning|method.timing']['reference'] == 'previous_review_answer'
    assert req['context']['configuration_is_actual_execution'] is False
    assert req['product_evidence'][0]['fragrance_present'] is True
    assert req['allowed_evidence_refs'] == ['catalog:catalog-lotion@version1']
    for private in ('private-old-operation', 'private-action', 'recommendation_plan', 'judgment', 'execution_plan'):
        assert private not in json.dumps(req)


def test_saved_weekday_plan_and_period_orders_reach_slm_without_mutation():
    result = saved()
    plan = result['recommendation_plan']
    row = plan['context']['routine'][0]
    row['period_orders'] = {'morning': 1, 'evening': 3}
    row['frequency']['raw_value'] = '1'
    row['weekly_plan'] = {'mode': 'weekdays', 'am': [3], 'pm': [3]}
    plan['basis']['context_sha256'] = digest(plan['context'])
    original = json.dumps(result, sort_keys=True)
    outgoing = from_saved_result(result)['context']['routine_configuration'][0]
    assert outgoing['weekly_plan'] == row['weekly_plan']
    assert outgoing['period_orders'] == {'morning': 1, 'evening': 3}
    assert outgoing['frequency'] == '1' and outgoing['frequency_unit'] == 'days_per_week'
    assert json.dumps(result, sort_keys=True) == original


def test_hold_legacy_and_formula_version_mismatch():
    result = saved()
    result['behavior_guidance']['actions'] = []
    result['selection']['action'] = 'hold'
    assert from_saved_result(result)['mode'] == 'solution'
    plan = result['recommendation_plan']
    for reason in ('GLOBAL_SAFETY_STOP', 'safety', 'safety_check', 'USER_STOP', 'SERVICE_FAILURE', None):
        plan['context']['termination'] = reason
        plan['basis']['context_sha256'] = digest(plan['context'])
        assert from_saved_result(result)['mode'] == 'hold'
    with pytest.raises(ValueError, match='Saved field context'):
        from_saved_result({})
    result['product_versions']['catalog-lotion'] = 'version2'
    with pytest.raises(ValueError, match='product version'):
        from_saved_result(result)


def test_unmatched_products_and_inferred_or_internal_fields():
    result = saved()
    ctx = result['recommendation_plan']['context']
    ctx['routine'][0].pop('catalog_facts')
    ctx['routine'][0]['name'] = 'private custom entry'
    for key in ('plan.constraint:example', 'method.body_site'):
        ctx['facts'][key] = {'field': key, 'scope': None, 'source': 'user_report',
                             'reference': 'derived-default', 'state': 'known', 'value': 'derived-value'}
    result['recommendation_plan']['basis']['context_sha256'] = digest(ctx)
    projected = from_saved_result(result)
    assert projected['product_evidence'] == []
    assert projected['context']['routine_configuration'][0]['product_id'] is None
    assert 'private custom entry' not in json.dumps(projected)
    assert 'derived-value' not in json.dumps(projected)
    ctx['facts'].clear()
    with pytest.raises(ValueError, match='Saved field context'):
        from_saved_result(result)


def test_manual_row_without_catalog_version_keeps_only_its_routine_configuration():
    result = saved()
    plan = result['recommendation_plan']
    manual = {**plan['context']['routine'][0], 'row_id': 'r2', 'product_id': 'TEMP-private',
              'product_version': None, 'name': 'private manual label'}
    manual.pop('catalog_facts')
    plan['context']['routine'].append(manual)
    plan['basis']['context_sha256'] = digest(plan['context'])
    packet = from_saved_result(result)
    row = packet['context']['routine_configuration'][1]
    assert row['id'] == 'r2' and row['product_id'] is None and row['product_version'] is None
    assert row['period_orders'] == manual['period_orders']
    assert len(packet['product_evidence']) == 1 and 'private' not in json.dumps(row)
    manual['catalog_facts'] = plan['context']['routine'][0]['catalog_facts']
    plan['basis']['context_sha256'] = digest(plan['context'])
    with pytest.raises(ValueError, match='Saved routine product version'):
        from_saved_result(result)


def test_same_reports_are_admitted_without_a_kb_action_but_not_through_a_safety_hold():
    result = saved()
    plan = result['recommendation_plan']
    result['behavior_guidance']['actions'] = []
    result['selection']['action'] = 'hold'
    assert from_saved_result(result)['mode'] == 'solution'
    plan['invalidated_scopes'] = ['unusable']
    assert from_saved_result(result)['mode'] == 'hold'
    plan['invalidated_scopes'] = []
    ctx = plan['context']
    field = 'safety:context.product_discomfort'
    ctx['facts'][field] = dict(field=field, scope=None, state='known', value='exception',
                               source='user_report', reference=field)
    plan['basis']['context_sha256'] = digest(ctx)
    assert from_saved_result(result)['mode'] == 'hold'


@pytest.mark.parametrize('termination', ['NO_ELIGIBLE_ACQUISITION', 'OPTIONAL_LOW_VALUE'])
def test_completed_partial_collection_can_generate_but_holds_and_asks_cannot(termination):
    result = saved()
    plan = result['recommendation_plan']
    ctx = plan['context']
    ctx.update(termination=termination, judgment={'status':'PARTIAL'},
               unresolved=['사용량은 확인되지 않았으나 보습 시점은 확인됨'])
    result['behavior_guidance']['actions'] = []
    plan['basis']['context_sha256'] = digest(ctx)
    assert from_saved_result(result)['mode'] == 'solution'
    for action in ('hold', 'ask'):
        result['selection']['action'] = action
        assert from_saved_result(result)['mode'] == 'hold'
    result['selection']['action'] = 'present'
    result['questions'] = [{'path':'unanswered'}]
    assert from_saved_result(result)['mode'] == 'hold'
    result.pop('questions')
    for status in ('HOLD', 'SAFETY_HOLD', 'STOP_HOLD'):
        ctx['judgment']['status'] = status
        plan['basis']['context_sha256'] = digest(ctx)
        assert from_saved_result(result)['mode'] == 'hold'
    ctx['judgment']['status'] = 'PARTIAL'
    for reason in ('USER_STOP', 'SERVICE_FAILURE', 'GLOBAL_SAFETY_STOP'):
        ctx['termination'] = reason
        plan['basis']['context_sha256'] = digest(ctx)
        assert from_saved_result(result)['mode'] == 'hold'
    ctx['termination'] = termination
    plan['basis']['context_sha256'] = digest(ctx)
    plan['invalidated_scopes'] = ['unusable']
    assert from_saved_result(result)['mode'] == 'hold'
    plan['invalidated_scopes'] = []
    field = 'safety:context.product_discomfort'
    ctx['facts'][field] = dict(field=field, scope=None, state='known', value='exception',
                               source='user_report', reference=field)
    plan['basis']['context_sha256'] = digest(ctx)
    assert from_saved_result(result)['mode'] == 'hold'
