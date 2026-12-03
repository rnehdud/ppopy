import pytest
from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from skin_engine.kb_preview import member_rounds as rounds, member_completion
from skin_engine.app_quota_operation import _issue_server_quota_operation_context


def test_candidate_correct_save_read(round_case):
    h, invoke, p, model = round_case
    p.update(command='start_afa',context={'goal':'review','discomfort':'current','concern':'recent_breakout'})
    def ok(raw):
        assert raw['statusCode']==200, [repr(e) for e in h.errors]
        return body(raw)
    turn=ok(invoke(rounds.start,p))
    op=turn['operation_ref']
    def answer(turn,key,value):
        return ok(invoke(rounds.answer,dict(command='answer',operation_ref=op,step=turn['step'],path=key,value=value)))
    assert turn['display']['questions'][0]['path']=='safety'
    turn=answer(turn,'safety','ordinary')
    assert turn['display']['questions'][0]['path']=='breakout_focus'
    turn=answer(turn,'breakout_focus','mismatch')
    assert any(a['action_id']=='edit_current_schedule' for a in turn['display']['behavior_guidance']['actions'])
    assert any(q['path']=='breakout_focus' for q in turn['answer_controls'])
    turn=answer(turn,'breakout_focus','new')
    assert turn['display']['questions'][0]['path']=='breakout_product'
    turn=answer(turn,'breakout_product','r1')
    assert turn['display']['questions'][0]['path']=='product_comfort:r1'
    turn=answer(turn,'product_comfort:r1','yes')
    assert any(a['action_id']=='pause_uncomfortable_cosmetic' for a in turn['display']['behavior_guidance']['actions'])
    assert all(a['action_id']!='edit_current_schedule' for a in turn['display']['behavior_guidance']['actions'])
    assert any(a['action_id']=='breakout_basic' for a in turn['display']['behavior_guidance']['actions'])
    saved=ok(h.round_finish(dict(operation_ref=op,step=turn['step'])))
    assert saved['result']==turn['display']
    assert ok(h.work(read=True,inspect=lambda w,auth:member_completion.read(w,**auth,
        operation=_issue_server_quota_operation_context(op,'routine_review'))))==saved
    assert model.calls==0


def test_missing_moisturizer_checks_real_use_and_updates_scope(round_case):
    h, invoke, p, model = round_case
    p.update(command='start_afa', context={'goal':'review','discomfort':'current','concern':'dryness'})
    turn = body(invoke(rounds.start, p))
    question, = turn['display']['questions']
    assert question['path'] == 'moisturizer_in_routine'
    def answer(previous, value):
        return body(invoke(rounds.answer, dict(command='answer',operation_ref=turn['operation_ref'],
                    step=previous['step'],path=question['path'],value=value)))
    changed = answer(turn, 'unlisted')
    assert not changed['display']['questions']
    assert '내 화장품' in str(changed['display']['behavior_guidance']['unresolved_concerns'])
    corrected = answer(changed, 'none')
    assert '현재 쓰는 얼굴 보습제가 없다고' in str(corrected['display']['behavior_guidance']['unresolved_concerns'])
    assert '내 화장품' not in str(corrected['display']['behavior_guidance']['unresolved_concerns'])
    saved = body(h.round_finish(dict(operation_ref=turn['operation_ref'],step=corrected['step'])))
    assert saved['result'] == corrected['display']


def test_inventory_question_has_no_effect_on_v1_or_safety_exception():
    from skin_engine.dev_afa.whole import select
    for discomfort in ('current', 'none'):
        env = dict(names={'use':'밤 제품'}, groups=[], cards={}, prior=None, eyes=[], exceptions=[],
                   blocked=set(), existing=[], sources={}, context={'concern':'dryness','discomfort':discomfort})
        assert select(env, {}, 4)['question'] is None
        env['review_dryness'] = True
        assert select(env, {}, 4)['question']['id'] == 'moisturizer_in_routine'
        if discomfort == 'current':
            env['exceptions'] = ['use']
            assert select(env, {}, 4)['reason'] == 'safety'


def test_completed_member_summary_is_scoped_saved_and_not_current_portfolio(round_case):
    h, invoke, p, model = round_case
    p.update(command='start_afa',context={'goal':'review','discomfort':'current','concern':'recent_breakout'})
    turn=body(invoke(rounds.start,p));op=turn['operation_ref']
    for key,value in [('safety','ordinary'),('breakout_focus','mismatch')]:
        turn=body(invoke(rounds.answer,dict(command='answer',operation_ref=op,step=turn['step'],path=key,value=value)))
    finished=body(h.round_finish(dict(operation_ref=op,step=turn['step'])))
    assert finished['result']['review_summary']['concern']=='최근 트러블'
    def page():
        return body(h.work(read=True,inspect=lambda w,auth:w._tx(auth,
            lambda domain:member_completion.list_summaries_in_transaction(domain))))
    result=page()
    assert result['records'][0]['summary']==finished['result']['review_summary']
    h.db.execute('UPDATE service.app_routine_portfolio SET revision=revision+1')
    assert page()==result
    h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp() WHERE category='questionnaire'")
    assert page()=={'records':[],'next_cursor':None}


def test_context_correction_reselects_and_saved_summary_matches(round_case):
    h,invoke,p,model=round_case
    p.update(command='start_afa',context={'goal':'review','discomfort':'current','concern':'recent_breakout'})
    turn=body(invoke(rounds.start,p));op=turn['operation_ref']
    for key,value in [('safety','ordinary'),('breakout_focus','mismatch'),('context.concern','dryness')]:
        turn=body(invoke(rounds.answer,dict(command='answer',operation_ref=op,step=turn['step'],path=key,value=value)))
    assert all(q['path']!='breakout_focus' for q in turn['answer_controls'])
    assert all(a['action_id']!='edit_current_schedule' for a in turn['display']['behavior_guidance']['actions'])
    assert turn['display']['review_summary']['concern']=='건조함'


def test_unknown_change_correct_save_and_reopen(round_case):

    h, invoke, p, _ = round_case
    p.update(command='start_afa', context={'goal':'review','discomfort':'none','concern':'recent_breakout'})
    turn = body(invoke(rounds.start, p))
    op = turn['operation_ref']

    def answer(current, path, value):
        response = invoke(rounds.answer, dict(command='answer', operation_ref=op,
                          step=current['step'], path=path, value=value))
        assert response['statusCode'] == 200
        return body(response)

    for key, value in [('safety','ordinary'), ('breakout_focus','unknown'), ('breakout_contact','yes')]:
        assert turn['display']['questions'][0]['path'] == key
        turn = answer(turn, key, value)
    assert any(a['action_id'] == 'manage_contact' for a in turn['display']['behavior_guidance']['actions'])
    turn = answer(turn, 'breakout_focus', 'done')
    assert not turn['display']['questions']
    assert all(q['path'] != 'breakout_contact' for q in turn['answer_controls'])
    assert [a['action_id'] for a in turn['display']['behavior_guidance']['actions']] == ['breakout_basic']
    saved = body(h.round_finish(dict(operation_ref=op, step=turn['step'])))
    loaded = body(h.work(read=True, inspect=lambda w,auth:member_completion.read(w, **auth,
        operation=_issue_server_quota_operation_context(op,'routine_review'))))
    assert loaded == saved and loaded['result'] == turn['display']


@pytest.fixture(autouse=True)
def historical_v9_path(monkeypatch):
    """These assertions protect stored v9 behavior; v11/v12 have separate tests."""
    from skin_engine.kb_preview import member_afa
    original=member_afa.begin
    def pinned(doc, now, concern, **options):
        options['policy_version']=options.get('policy_version') or member_afa.VERSION
        return original(doc, now, concern, **options)
    monkeypatch.setattr(member_afa,'begin',pinned)
