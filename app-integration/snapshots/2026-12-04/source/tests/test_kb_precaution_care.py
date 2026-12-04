"""New-session prevention, without fabricated compliance or historical replay drift."""
from copy import deepcopy
from uuid import uuid4
import pytest
from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from test_member_review_questions import answer, complete
from skin_engine.kb_preview import member_rounds as rounds
from skin_engine.dev_afa import breakout

@pytest.fixture(params=['member-whole-afa-v15','member-whole-afa-v16'])
def version(request,monkeypatch):
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:request.param)
    return request.param

@pytest.mark.parametrize('concern',['none','friction','recent_breakout'])
def test_latest_path_omits_compliance_and_instruction_questions(round_case,version,concern):
    turn=body(round_case[1](rounds.start,dict(round_case[2],command='start_afa',request_id=str(uuid4()),
        context={'goal':'detail','concern':concern,'discomfort':'none'})))
    seen=[]
    for _ in range(35):
        qs=turn['display']['questions']
        if not qs:break
        q=qs[0];seen.append(q)
        assert not any(x in q['path'] for x in ['dose.proxy_amount','product_instructions'])
        choice='ordinary' if 'ordinary' in q['options'] else 'done' if q['path']=='breakout_focus' else 'skipped'
        turn=answer(round_case,turn,choice)
    else:pytest.fail('did not finish')
    if concern=='recent_breakout':
        actions=turn['display']['behavior_guidance']['actions']
        assert any(a['action_id']=='precaution_additional_care' for a in actions)
        assert any('미백·주름' in a['action'] for a in actions)


def environment():
    p=dict(id='test',name='검증용 보습제',version='v1',category='moisturizer',roles=['moisturizer'],formula_status='usable',
           facts={'product.fragrance':dict(state='known',value='declared_present',reference='test@v1',derivation={'validator_passed':True})})
    return dict(precaution_care=True,context={'discomfort':'none'},breakout={'owned':{'r':({'schedule':'both'},p)},'catalog':{}},
                cards={c:{'evidence':{'source_ids':['fixture-source']}} for c in ['B-C02','B-G01','B-G07']})

@pytest.mark.parametrize('safety',['ordinary','worsening','unknown','skipped'])
def test_prevention_requires_safety_but_not_a_proven_culprit(safety):
    env=environment()
    a={k:{'state':'known','value':v,'reference':k} for k,v in [('safety',safety),('breakout_focus','done')]}
    r=breakout.evaluate(env,a,5,False)
    ids={d['id'] for d in r['decisions']}
    assert ('precaution_fragrance' in ids)==(safety=='ordinary')
    assert ('precaution_additional_care' in ids)==(safety=='ordinary')
    if safety=='ordinary':
        assert r['question'] is None
        env['breakout']['owned']['r'][1]['facts']['product.fragrance']['state']='unknown'
        assert 'precaution_fragrance' not in {d['id'] for d in breakout.evaluate(env,a,5,False)['decisions']}


def test_new_policy_retains_memory_and_changed_answer(round_case,version):
    from test_member_review_questions import test_no_instruction_questions_and_prior_answer_can_change
    test_no_instruction_questions_and_prior_answer_can_change(round_case,version)

@pytest.mark.parametrize('choice',['recent_breakout','unknown','skipped'])
def test_unknown_current_state_has_one_meaningful_entry(round_case,version,choice):
    turn=body(round_case[1](rounds.start,dict(round_case[2],command='start_afa',request_id=str(uuid4()),
        context={'goal':'review','concern':'unknown','discomfort':'unknown'})))
    q=turn['display']['questions'][0]
    assert q['path']=='context.concern' and '최근 트러블이 있어요' in q['labels'].values()
    turn=answer(round_case,turn,choice)
    assert not any(q['path']=='context.concern' for q in turn['display']['questions'])
    if choice=='recent_breakout':
        assert 'product_discomfort' in turn['display']['questions'][0]['path']
        turn=answer(round_case,turn,'ordinary')
        assert any(a['action_id']=='precaution_additional_care' for a in turn['display']['behavior_guidance']['actions'])
