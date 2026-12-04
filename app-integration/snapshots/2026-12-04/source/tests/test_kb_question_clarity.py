"""v11 public question wording, distinct facts, changes and real vault continuity."""
import json
from copy import deepcopy
from uuid import uuid4
import pytest
from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from skin_engine.kb_preview import member_rounds as rounds, member_completion, member_afa
from skin_engine.kb_preview.member_question_clarity import POLICY, VERSION
from skin_engine.app_quota_operation import _issue_server_quota_operation_context


@pytest.fixture(autouse=True)
def original_question_versions(monkeypatch):
    monkeypatch.setattr(rounds, '_new_afa_version', lambda ctx: member_afa.CLARITY_VERSION)


def start(case):
    _, invoke, payload, _ = case
    return body(invoke(rounds.start, dict(payload, command='start_afa', request_id=str(uuid4()),
                context={'goal':'review','concern':'friction','discomfort':'none'})))


def reply(case, turn, value, path=None):
    h, invoke, _, _ = case
    path = path or turn['display']['questions'][0]['path']
    raw = invoke(rounds.answer, dict(command='answer', operation_ref=turn['operation_ref'], step=turn['step'], path=path, value=value))
    assert raw['statusCode'] == 200, [str(e) for e in h.errors]
    return body(raw)


def first(case):
    turn=start(case)
    assert turn['display']['policy']==VERSION
    habit=turn['display']['questions'][0]['path']
    assert habit.endswith('|method.friction')
    turn=reply(case,turn,'strong')
    discomfort=turn['display']['questions'][0]['path']
    assert discomfort.endswith('|context.product_discomfort')
    assert turn['display']['questions'][0]['options']==list(POLICY['choices'])
    assert '건조함 외에' not in str(turn['display']['questions'])
    turn=reply(case,turn,'ordinary')
    instruction=turn['display']['questions'][0]['path']
    assert instruction.endswith('|context.product_instructions')
    assert not turn['display']['behavior_guidance']['actions']
    turn=reply(case,turn,'ordinary')
    assert any(a['action_id']=='reduce_rubbing' for a in turn['display']['behavior_guidance']['actions'])
    return turn, habit, discomfort, instruction


def save(case, turn):
    return body(case[0].round_finish(dict(operation_ref=turn['operation_ref'],step=turn['step'])))


def test_two_distinct_answers_required_and_saved(round_case):
    turn, habit, discomfort, instruction=first(round_case)
    assert {c['path'] for c in turn['answer_controls']} >= {habit,discomfort,instruction}
    saved=save(round_case,turn)
    assert saved['result']==turn['display']
    assert round_case[3].calls==0


@pytest.mark.parametrize('value',['exception','unknown','skipped'])
def test_discomfort_or_nonanswer_never_means_ordinary(round_case,value):
    turn=start(round_case)
    turn=reply(round_case,turn,'strong')
    turn=reply(round_case,turn,value)
    assert not turn['display']['behavior_guidance']['actions']
    assert not turn['display']['questions']


def test_saved_answers_confirm_only_change_and_survive_next_save(round_case):
    turn,habit,discomfort,instruction=first(round_case)
    save(round_case,turn)
    current=start(round_case)
    q,=current['display']['questions']
    assert q['path']==discomfort and q['options']==list(POLICY['confirmation_choices'])
    assert '없다고' in q['text'] and '지금도 같은가요?' in q['text']
    assert current['display']['reused_context']
    assert any(c['path']==habit and c['current']=='strong' for c in current['answer_controls'])
    current=reply(round_case,current,'same')
    assert current['display']['questions'][0]['path']==instruction
    current=reply(round_case,current,'changed')
    assert current['display']['questions'][0]['options']==list(POLICY['choices'])
    current=reply(round_case,current,'exception')
    assert not current['display']['behavior_guidance']['actions']
    # Correct the changed answer independently; the first safety answer survives.
    current=reply(round_case,current,'ordinary',instruction)
    assert any(a['action_id']=='reduce_rubbing' for a in current['display']['behavior_guidance']['actions'])
    assert any(c['path']==discomfort and c['current']=='ordinary' for c in current['answer_controls'])
    save(round_case,current)
    third=start(round_case)
    assert third['display']['questions'][0]['path']==discomfort
    assert '없다고' in third['display']['questions'][0]['text']
    historical=body(round_case[0].work(read=True,inspect=lambda w,a:member_completion.read(w,**a,
        operation=_issue_server_quota_operation_context(turn['operation_ref'],'routine_review'))))
    assert historical['result']==turn['display']


def test_unoffered_second_answer_is_rejected(round_case):
    _,invoke,_,_=round_case
    current=start(round_case)
    raw=invoke(rounds.answer,dict(command='answer',operation_ref=current['operation_ref'],step=current['step'],
          path='r1~morning|context.product_instructions',value='ordinary'))
    assert raw['statusCode']!=200


def test_legacy_combined_exception_not_reinterpreted(round_case,monkeypatch):
    old_begin=member_afa.begin
    monkeypatch.setattr(member_afa,'begin',lambda doc,now,concern,**kw:old_begin(doc,now,concern,policy_version=member_afa.VERSION))
    turn=start_legacy(round_case)
    turn=reply(round_case,turn,'strong')
    assert 'ordinary_cleansing' in turn['display']['questions'][0]['path']
    turn=reply(round_case,turn,'exception')
    save(round_case,turn)
    monkeypatch.setattr(member_afa,'begin',old_begin)
    current=start(round_case)
    assert current['display']['questions'][0]['path']=='memory_safety:context.product_discomfort'
    current=reply(round_case,current,'ordinary')
    assert current['display']['questions'][0]['path']=='memory_safety:context.product_instructions'
    current=reply(round_case,current,'unknown')
    assert not current['display']['behavior_guidance']['actions']
    assert not current['display']['questions']


def start_legacy(case):
    return start(case)

@pytest.fixture
def adaptive_case(round_case, monkeypatch):
    old_begin=member_afa.begin
    monkeypatch.setattr(member_afa,'begin',lambda doc,now,concern,**kw:old_begin(doc,now,concern,policy_version=member_afa.CLARITY_ADAPTIVE_VERSION))
    return round_case


def complete_adaptive(case, turn, *, confirmation=False):
    seen=[]
    for _ in range(20):
        if not turn['display']['questions']:
            break
        q=turn['display']['questions'][0]
        seen.append(q)
        assert '둘 다 없어요' not in q['labels'].values()
        assert '개인 지시상' not in q['text']
        if 'same' in q['options']:
            value='same'
        elif 'ordinary' in q['options']:
            value='ordinary'
        elif q['path'].endswith('|method.friction'):
            value='strong'
        else:
            value='skipped'
        turn=reply(case,turn,value)
    assert not turn['display']['questions']
    return turn,seen


def test_owner_adaptive_separated_questions_memory_and_changed_answer(adaptive_case):
    turn,seen=complete_adaptive(adaptive_case,start(adaptive_case))
    assert turn['display']['policy']==member_afa.CLARITY_ADAPTIVE_VERSION
    assert any(q['path'].endswith('|context.product_discomfort') for q in seen)
    assert any(q['path'].endswith('|context.product_instructions') for q in seen)
    save(adaptive_case,turn)
    current=start(adaptive_case)
    seen_again=[]
    changed_key=None
    for _ in range(20):
        if not current['display']['questions']:break
        q=current['display']['questions'][0]; seen_again.append(q)
        assert not q['path'].endswith('|method.friction')
        if q['path'].endswith('|context.product_instructions'):
            assert 'same' in q['options']
            current=reply(adaptive_case,current,'changed')
            q=current['display']['questions'][0]
            assert q['options']==list(POLICY['choices'])
            changed_key=q['path']
            current=reply(adaptive_case,current,'exception')
        else:
            current=reply(adaptive_case,current,'same' if 'same' in q['options'] else 'skipped')
    assert changed_key
    assert not any(a['action_id']=='reduce_rubbing' for a in current['display']['behavior_guidance']['actions'])
    current=reply(adaptive_case,current,'ordinary',changed_key)
    assert any(a['action_id']=='reduce_rubbing' for a in current['display']['behavior_guidance']['actions'])
    assert current['display']['afa_v5']['question_accounting']['offered_count']>=len(seen_again)
    save(adaptive_case,current)
    third=start(adaptive_case)
    assert third['display']['reused_context']


def test_owner_prior_positive_is_scoped_confirmation_and_can_be_resolved(adaptive_case):
    turn,seen=complete_adaptive(adaptive_case,start(adaptive_case))
    key=next(q['path'] for q in seen if q['path'].endswith('|context.product_discomfort'))
    turn=reply(adaptive_case,turn,'exception',key)
    save(adaptive_case,turn)
    current=start(adaptive_case)
    q=current['display']['questions'][0]
    assert q['path']==key and '있다고' in q['text'] and 'same' in q['options']
    current=reply(adaptive_case,current,'changed')
    current=reply(adaptive_case,current,'ordinary')
    current,seen=complete_adaptive(adaptive_case,current)
    assert any(q['path'].endswith('|context.product_instructions') for q in seen)
    save(adaptive_case,current)
    third=start(adaptive_case)
    q=third['display']['questions'][0]
    assert q['path']==key and '없다고' in q['text']


def test_expired_confirmation_is_not_reused(round_case,monkeypatch):
    turn,_,key,_=first(round_case);save(round_case,turn)
    monkeypatch.setitem(POLICY,'confirmation_valid_days',0)
    current=start(round_case)
    q=current['display']['questions'][0]
    assert q['path']==key and 'same' not in q['options']


def test_v12_http_projection_answer_save_and_read(round_case,tmp_path,monkeypatch):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview import member_http
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
    h,_,payload,model=round_case
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:member_afa.CLARITY_ADAPTIVE_VERSION)
    context=issue(h.environment)
    routes={**handlers(lambda *_:None),**member_http.compose_kb_member_routes(context=context,
        client_factory=lambda name:h.kms if name=='kms' else h.rds,
        bridge=ReleaseCatalogBridge(tmp_path/'held.zip'),model=model)}
    app=member_http.KbMemberCandidateDispatcher(context=context,routes=routes)
    def request(channel,data):
        e=event('POST','/api/v1/app/kb/'+channel,json.dumps(dict(version='poppy-kb-member-v1',**data)))
        e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
        raw=app.dispatch(e)
        assert raw['statusCode']==200,[str(x) for x in h.errors]
        return body(raw)
    turn=request('intake',dict(payload,command='start_afa',context={'goal':'review','concern':'friction','discomfort':'none'}))
    op=turn['operation_ref'];seen=[]
    for _ in range(20):
        assert 'afa_v5' not in turn['display'] and 'afa_status' in turn['display']
        if not turn['display']['questions']:break
        q=turn['display']['questions'][0];seen.append(q['path'])
        val='ordinary' if 'ordinary' in q['options'] else 'strong' if q['path'].endswith('|method.friction') else 'skipped'
        data=dict(command='answer',operation_ref=op,step=turn['step'],path=q['path'],value=val)
        turn=request('intake',data)
        assert request('intake',data)==turn
    assert any(p.endswith('|context.product_discomfort') for p in seen)
    assert any(p.endswith('|context.product_instructions') for p in seen)
    saved=request('intake',dict(command='finish',operation_ref=op,step=turn['step']))
    assert saved['result']==turn['display']
    assert request('read',dict(command='read',operation_ref=op))==saved
