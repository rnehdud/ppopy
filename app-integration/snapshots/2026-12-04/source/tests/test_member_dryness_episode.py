"""Member entry, correction, replay, stop and the synthetic SLM wire contract."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from skin_engine.kb_preview import member_afa
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge, _parse_catalog

DAY = '2026-12-02'
PHASE = 'skin.dryness_episode'
EVENING = 'method.evening.wash_method'
DATA = Path(__file__).resolve().parents[1] / 'data/afa/dryness_episode_v1'


@pytest.fixture(scope='module')
def bridge():
    rows = [dict(product=dict(product_id=kind, name=kind, category=kind, brand='합성'))
            for kind in ('cleanser', 'moisturizer', 'toner', 'sunscreen')]
    instance = ReleaseCatalogBridge.__new__(ReleaseCatalogBridge)
    instance._initialize(_parse_catalog(json.dumps(dict(products=rows)).encode()))
    return instance


@pytest.fixture(params=[member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION])
def doc(bridge, request):
    ids = ['cleanser', 'moisturizer', 'toner', 'sunscreen']
    envelope = dict(revision=1, portfolio=dict(version='1.2.0', morning_water_only=True,
        products=[dict(id=k, name=k, frequency='7', match_source='catalog') for k in ids],
        periods=dict(am=[ids[1], ids[3]], pm=ids[:3])))
    doc = bridge.confirm(bridge.from_portfolio(envelope, date_key=DAY))
    doc = bridge.edit(doc, {'context.concern':'dryness', 'context.discomfort':'none', 'context.goal':'review'})
    member_afa.begin(doc, datetime.fromisoformat(DAY).replace(tzinfo=timezone.utc), 'dryness',
                     bridge=bridge, policy_version=request.param)
    return doc


def answer(bridge, doc, path, value):
    turn = member_afa.assess(bridge, doc)
    assert [(q['path'], value in q['options']) for q in turn['questions']] == [(path, True)]
    return member_afa.edit(bridge, turn['input'], path, value)


def outcome(bridge, doc):
    turn = member_afa.assess(bridge, doc)
    assert not turn['questions']
    return json.loads(turn['afa_display'])


def test_replay_correct_phase_and_prune_old_episode(bridge, doc):
    after = answer(bridge, doc, PHASE, 'evening_wash')
    after = answer(bridge, json.loads(json.dumps(after)), EVENING, 'towel')
    done = outcome(bridge, after)
    assert [a['action_id'] for a in done['behavior_guidance']['actions']] == ['pat_dry']
    changed = member_afa.edit(bridge, after, PHASE, 'morning_wash')
    assert [k for k, _ in changed['afa_review']['history']] == [PHASE]
    assert member_afa.assess(bridge, changed)['questions'][0]['path'] == 'method.morning.wash_method'
    assert outcome(bridge, json.loads(json.dumps(after))) == done


def test_same_scope_known_wash_action_is_not_asked_again(bridge, doc):
    doc['app_observations'] = {'r1~evening': {'method.drying': dict(state='known', value='rubbing_strongly',
        reference='r1~evening|method.drying', observed_at=DAY, source='user_report')}}
    done = outcome(bridge, answer(bridge, doc, PHASE, 'evening_wash'))
    assert [(a['action_id'], a['use_ids']) for a in done['behavior_guidance']['actions']] == [('pat_dry', ['r1~evening'])]
    am = answer(bridge, doc, PHASE, 'morning_wash')
    assert member_afa.assess(bridge, am)['questions'][0]['path'] == 'method.morning.wash_method'


def test_stale_fact_and_nonanswer(bridge, doc):
    doc['app_observations'] = {'r1~evening': {'method.friction': dict(state='known', value='strong',
        reference='old', observed_at='2026-11-01', source='user_report')}}
    d = answer(bridge, doc, PHASE, 'evening_wash')
    done = outcome(bridge, answer(bridge, d, EVENING, 'skipped'))
    assert done['behavior_guidance']['actions'] == []
    assert done['behavior_guidance']['unresolved_concerns']


def test_stop_correction_and_invalid_answer(bridge, doc):
    after = answer(bridge, doc, PHASE, 'evening_care')
    with pytest.raises(ValueError):
        member_afa.edit(bridge, after, 'routine.evening.dryness_product', 'r4~morning')
    if doc['afa_review']['version'] == member_afa.CARE_ADAPTIVE_VERSION:
        in_progress = member_afa.assess(bridge, after)['input']
        stopped = member_afa.edit(bridge, in_progress, 'afa.stop', 'stop')
        assert outcome(bridge, stopped)['afa_v5']['stop_trigger'] == 'USER_REQUEST'
        resumed = member_afa.edit(bridge, stopped, 'afa.resume', 'resume')
        assert member_afa.assess(bridge, resumed)['questions'][0]['path'] == 'routine.evening.dryness_product'


def test_pinned_and_non_dry_sessions(bridge, doc):
    old = deepcopy(doc)
    old['afa_review'].pop('dryness_episode_contract')
    historical = member_afa.assess(bridge, old)
    assert all(q['path'] != PHASE for q in historical['questions'])
    assert historical == member_afa.assess(bridge, deepcopy(old))
    other = member_afa.edit(bridge, doc, 'context.concern', 'friction')
    assert all(q['path'] != PHASE for q in member_afa.assess(bridge, other)['questions'])
    doc['afa_review']['dryness_episode_contract'] = 'unavailable'
    with pytest.raises(ValueError, match='contract required'):
        member_afa.assess(bridge, doc)


def test_synthetic_requests_and_gold_remain_separate():
    family = json.loads((DATA / 'scenarios.json').read_text())
    cases = {c['id']: c for c in family['cases']}
    rows = [json.loads(line) for line in (DATA / 'requests.jsonl').read_text().splitlines()]
    assert len(rows) == len(cases) == len({r['case_id'] for r in rows})
    by_variant = {}
    for r in rows:
        c = cases[r['case_id']]
        assert r['split'] == 'development' and r['actions'] == c['expected_actions']
        req = r['request']
        assert not {'expected_actions', 'actions', 'criterion', 'turns'} & req.keys()
        routine = req['context']['routine_configuration']
        variant = c.get('routine_variant', 'default')
        assert by_variant.setdefault(variant, routine) == routine
        assert [p['product_id'] for p in routine] == family['product_ids']
        assert routine[-1]['schedule'] == 'not_used'
        for t in r['turns']:
            fact = req['context']['scoped_answers'][t['id']]
            assert fact['raw_value'] == t['answer'] and fact['answer_label'] == t['label']
            if t['answer'] in ('unknown', 'skipped'):
                assert fact['state'] != 'known'
    for v in ('only-retinol', 'only-exfoliant'):
        assert len([p for p in by_variant[v] if 'evening' in p['period_orders']]) == 1
        for suffix in ('started', 'increased', 'repeated_tight', 'tight', 'comfortable'):
            assert v + '-' + suffix in cases
