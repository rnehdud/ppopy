from copy import deepcopy

import pytest

from skin_engine.kb_preview import member_product_facts as facts


@pytest.fixture
def pair():
    products = {key: {'name': name, 'version': key + '1', 'formula_verified': True}
                for key, name in [('a', '레티놀 제품'), ('b', '각질관리 제품')]}
    doc = {'product_versions': {p: v['version'] for p, v in products.items()},
           'afa_review': {'catalog_facts': {'schema': facts.SCHEMA, 'products': products}}}
    uses = [{'id': p + '~' + period, 'product_id': p, 'site': 'face'}
            for p in products for period in ('morning', 'evening')]
    rows = [{'action': 'pair', 'comparison_status': 'difference', 'card_id': 'B-G13',
             'scope': ['a~' + period, 'b~' + period], 'sources': [{'id': 'original-KB-ref'}]}
            for period in ('morning', 'evening')]
    return (doc, {'engine_input': {'uses': uses}, 'results': rows},
            {'context': {'discomfort': 'none'}, 'eyes': [], 'exceptions': [], 'blocked': set()},
            {'questions': []})


def test_repeated_slots_keep_one_conditional_note_with_both_scopes(pair):
    check, = facts.pair_checks(*pair)
    assert check['card'] == 'B-G13'
    assert check['products'] == {'a': 'a1', 'b': 'b1'}
    assert check['scopes'] == [['a~morning', 'b~morning'], ['a~evening', 'b~evening']]
    assert all(name in check['text'] for name in ('레티놀 제품', '각질관리 제품'))
    assert check['sources'] == ['original-KB-ref']


@pytest.mark.parametrize('card', ['B-G13', 'B-G14', 'B-G15', 'B-G18'])
def test_each_reviewed_pair_uses_its_own_policy_and_frozen_names(pair, card):
    for row in pair[1]['results']:
        row['card_id'] = card
    check, = facts.pair_checks(*pair)
    assert check['card'] == card
    assert check['text'].endswith(facts.PAIR_POLICY['checks'][card])


def test_withdrawn_pair_source_cannot_create_guidance(pair, monkeypatch):
    original = facts.load
    def load(name):
        policy = original(name)
        if name == 'recommendation_explanation':
            return {**policy, 'withdrawn_evidence_refs': ['original-KB-ref']}
        return policy
    monkeypatch.setattr(facts, 'load', load)
    assert facts.pair_checks(*pair) == []


@pytest.mark.parametrize('state', ['different_site', 'same_product', 'unverified', 'individual',
                                   'symptom', 'prior_risk', 'safety_stop', 'asking', 'no_matching_rule'])
def test_only_applicable_distinct_catalog_versions_with_clear_safety(pair, state):
    doc, evaluated, env, display = deepcopy(pair)
    if state == 'different_site':
        for use in evaluated['engine_input']['uses']:
            if use['product_id'] == 'b':
                use['site'] = 'body'
    elif state == 'same_product':
        for use in evaluated['engine_input']['uses']:
            use['product_id'] = 'a'
    elif state == 'unverified':
        doc['afa_review']['catalog_facts']['products']['b']['formula_verified'] = False
    elif state == 'individual':
        env['exceptions'] = ['b~evening']
    elif state == 'symptom':
        env['context']['discomfort'] = 'current'
    elif state == 'prior_risk':
        doc['afa_review']['memory'] = {'risks': [{'scope': None}]}
    elif state == 'safety_stop':
        display['afa_v5'] = {'stop_trigger': 'GLOBAL_SAFETY_STOP'}
    elif state == 'asking':
        display['questions'] = [{'path': 'safety'}]
    elif state == 'no_matching_rule':
        for row in evaluated['results']:
            row['comparison_status'] = 'not_applicable'
    assert facts.pair_checks(doc, evaluated, env, display) == []
