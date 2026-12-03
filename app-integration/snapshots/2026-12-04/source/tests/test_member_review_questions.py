"""Purpose-era v13/v14: no generic instruction prompt, continuity and safe holds."""
from copy import deepcopy
from uuid import uuid4
import pytest
from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from skin_engine.kb_preview import member_rounds as rounds, member_afa

@pytest.fixture(params=['member-whole-afa-v13','member-whole-afa-v14'])
def version(request,monkeypatch):
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:request.param)
    return request.param

def start(case,goal='review'):
    return body(case[1](rounds.start,dict(case[2],command='start_afa',request_id=str(uuid4()),
        context={'goal':goal,'concern':'friction','discomfort':'none'})))

def answer(case,turn,value,path=None):
    qpath=path or turn['display']['questions'][0]['path']
    raw=case[1](rounds.answer,dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=qpath,value=value))
    assert raw['statusCode']==200,[str(e) for e in case[0].errors]
    return body(raw)

def complete(case,turn):
    seen=[]
    for _ in range(30):
        if not turn['display']['questions']:return turn,seen
        q=turn['display']['questions'][0];seen.append(q)
        assert 'product_instructions' not in q['path']
        assert '따로 안내받은' not in q['text']
        value='same' if 'same' in q['options'] else 'ordinary' if 'ordinary' in q['options'] else 'strong' if q['path'].endswith('method.friction') else 'skipped'
        turn=answer(case,turn,value)
    pytest.fail('did not finish')

def test_no_instruction_questions_and_prior_answer_can_change(round_case,version):
    turn,seen=complete(round_case,start(round_case))
    assert turn['display']['policy']==version
    assert any(q['path'].endswith('product_discomfort') for q in seen)
    assert any(a['action_id']=='reduce_rubbing' for a in turn['display']['behavior_guidance']['actions'])
    key=next(q['path'] for q in seen if q['path'].endswith('product_discomfort'))
    saved=body(round_case[0].round_finish(dict(operation_ref=turn['operation_ref'],step=turn['step'])))
    assert saved['status']=='completed'
    nxt=start(round_case,'comfort')
    assert nxt['display']['reused_context']
    q=nxt['display']['questions'][0]
    assert q['path']==key and 'same' in q['options']
    nxt=answer(round_case,nxt,'changed');nxt=answer(round_case,nxt,'exception')
    nxt,seen2=complete(round_case,nxt)
    assert not any(a['action_id']=='reduce_rubbing' for a in nxt['display']['behavior_guidance']['actions'])
    assert not any(q['path'].endswith('method.friction') for q in seen2)
    assert round_case[3].calls==0

@pytest.mark.parametrize('value',['unknown','skipped','exception'])
def test_nonanswers_do_not_establish_absence(round_case,version,value):
    turn=start(round_case)
    for _ in range(20):
        q=turn['display']['questions'][0]
        if q['path'].endswith('product_discomfort'):
            turn=answer(round_case,turn,value);break
        turn=answer(round_case,turn,'strong' if q['path'].endswith('method.friction') else 'skipped')
    assert not any(a['action_id']=='reduce_rubbing' for a in turn['display']['behavior_guidance']['actions'])

def test_old_instruction_risk_never_becomes_ordinary():
    from skin_engine.kb_preview.member_review_questions import unresolved_prior_instruction,risk_keys
    doc={'afa_review':{'memory':{'risks':[{'scope':{'field':'context.product_instructions'}}]}}}
    assert unresolved_prior_instruction(doc)
    assert risk_keys(doc)==[]
