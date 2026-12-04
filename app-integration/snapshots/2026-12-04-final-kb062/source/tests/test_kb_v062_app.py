"""Execute the current app/member path against the frozen v0.6.2 contract."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from skin_engine.kb_preview import member_afa, member_dryness
from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.kb_preview.audit import request
from skin_engine.kb_preview.engine import PreviewEngine, RUNTIME
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge, _parse_catalog
from skin_engine.member_sheet_catalog import catalog

DAY = '2026-12-04'
ETUDE = 'SHEET-CLEANSER-CLN-0165-1883bcd3128a5d04'
UID = 'r1~evening'
CONTACT = UID + '|method.cleanser_contact_mode'


def test_app_default_is_frozen_062_with_source_bound_rules():
    engine = AppBridge().engine.legacy
    assert engine.kb['metadata']['version'] == '0.6.2-draft'
    assert engine.sha == RUNTIME['seed_sha256'] == '9460048519930f62dccb0143ea4ba061cf903a71096703ee12ca78e473b44a8d'
    assert len(engine.cards) == 60
    assert engine.cards['B-C03']['numeric_parameters'] == []
    assert 'S46' in engine.sources


@pytest.mark.parametrize('seconds', [20, 60, 180, 300])
def test_time_alone_never_authorizes_a_cleanser_change(seconds):
    out = PreviewEngine().evaluate(request({'dose.contact_time': {'phase':'before_rinsing', 'seconds':seconds},
        'product.type':'ordinary_rinse_off_cleanser', 'product.instructions':'no_special_duration'}, ['B-C03']))
    assert out['results'][0]['comparison_status'] == 'unknown'
    assert [q['field'] for q in out['questions']] == ['method.cleanser_contact_mode']


@pytest.fixture
def member():
    # Real public catalog evidence, with a synthetic account and episode only.
    product = deepcopy(catalog()[0][ETUDE])
    bridge = ReleaseCatalogBridge.__new__(ReleaseCatalogBridge)
    raw = json.dumps({'products':[{'product':{'product_id':ETUDE, 'name':product['name'],
                     'category':'cleanser', 'brand':'에뛰드'}}]}).encode()
    bridge._initialize(_parse_catalog(raw))
    bridge.engine.catalog[ETUDE] = product
    portfolio = dict(version='1.2.0', morning_water_only=False,
        products=[dict(id=ETUDE, name=product['name'], frequency='7', match_source='catalog')],
        periods=dict(am=[], pm=[ETUDE]))
    doc = bridge.confirm(bridge.from_portfolio(dict(revision=1, portfolio=portfolio), date_key=DAY))
    doc = bridge.edit(doc, {'context.concern':'dryness', 'context.discomfort':'none', 'context.goal':'review'})
    member_afa.begin(doc, datetime.fromisoformat(DAY).replace(tzinfo=timezone.utc), 'dryness',
                     bridge=bridge, policy_version=member_afa.CARE_ADAPTIVE_VERSION)
    return bridge, doc


def answer(member, key, choice):
    bridge, doc = member
    turn = member_afa.assess(bridge, doc)
    question, = turn['questions']
    assert question['path'] == key and choice in question['options']
    return bridge, member_afa.edit(bridge, turn['input'], key, choice)


def contact_episode(member):
    member = answer(member, 'skin.dryness_episode', 'evening_wash')
    member = answer(member, 'method.evening.wash_method', 'gentle')
    return answer(member, 'routine.evening.postwash_cleanser', UID)


def display(member):
    bridge, doc = member
    return json.loads(member_afa.assess(bridge, doc)['afa_display'])


@pytest.mark.parametrize('mode', ['prolonged_rubbing', 'intentional_wait'])
def test_member_executes_062_reference_and_correction_retracts_change(member, monkeypatch, mode):
    original = member_dryness.evaluate_catalog_episode
    calls = []
    def traced(episode, **kwargs):
        result = original(episode, **kwargs)
        calls.append((deepcopy(episode), result))
        return result
    monkeypatch.setattr(member_dryness, 'evaluate_catalog_episode', traced)
    current = answer(contact_episode(member), CONTACT, mode)
    result = display(current)
    actions = result['behavior_guidance']['actions']
    assert [(a['action_id'], a['kb_version']) for a in actions] == [('gently_spread_then_rinse', '0.6.2-draft')]
    assert result['kb_version'] == '0.6.2-draft' and result['kb_sha256'] == RUNTIME['seed_sha256']
    assert any(e['product_ref']['id'] == ETUDE and r['actions'] == ['gently_spread_then_rinse'] for e, r in calls)
    restored = (current[0], json.loads(json.dumps(current[1])))
    assert display(restored) == result
    corrected = (current[0], member_afa.edit(current[0], current[1], CONTACT, 'spread_then_rinse'))
    assert not display(corrected)['behavior_guidance']['actions']
    assert display(corrected)['questions'][0]['path'] == UID + '|method.friction'


def test_member_comparison_requires_recurrence_and_explicit_request(member):
    current = answer(contact_episode(member), CONTACT, 'spread_then_rinse')
    current = answer(current, UID + '|method.friction', 'gentle')
    current = answer(current, UID + '|skin.same_cleanser_recurrence', 'reported_repeatedly')
    assert not display(current)['behavior_guidance']['actions']
    current = answer(current, UID + '|constraints.decision_context', 'requests_cleanser_comparison')
    assert [a['action_id'] for a in display(current)['behavior_guidance']['actions']] == ['offer_gentle_cleanser_comparison']


@pytest.mark.parametrize('choice', ['unknown', 'skipped'])
def test_contact_nonanswer_is_not_reasked_or_treated_as_a_behavior(member, choice):
    result = display(answer(contact_episode(member), CONTACT, choice))
    assert not result['behavior_guidance']['actions'] and not result['questions']
    assert result['behavior_guidance']['unresolved_concerns']


def test_known_instruction_blocks_member_reference_change(member):
    bridge, doc = member
    doc = bridge.edit(doc, {'uses.' + UID + '.instruction':'individual_plan'})
    result = display((bridge, doc))
    assert not result['behavior_guidance']['actions']


def test_manifest_and_rule_drift_fail_closed(monkeypatch):
    from skin_engine.kb_preview import engine
    with monkeypatch.context() as patch:
        patch.setitem(engine.RUNTIME, 'seed_sha256', '0' * 64)
        with pytest.raises(ValueError, match='Pinned app KB required'):
            engine.PreviewEngine()
    with monkeypatch.context() as patch:
        patch.setitem(engine.RUNTIME, 'rules_sha256', '0' * 64)
        with pytest.raises(ValueError, match='Pinned compiled app KB rules required'):
            engine.PreviewEngine()
