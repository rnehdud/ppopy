from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from skin_engine.kb_preview import member_afa, member_rounds as rounds, member_completion
from skin_engine.app_quota_operation import _issue_server_quota_operation_context
import pytest
from test_kb_atomic_code_policy import local_endpoint, scoped_case, postgres17


def test_E12_E14_E17_v5_protected_round_idempotence_stop_save_and_expiry(round_case, monkeypatch):
    h, invoke, payload, model = round_case
    monkeypatch.setattr(rounds, "_new_afa_version", lambda ctx: member_afa.ADAPTIVE_VERSION)
    payload.update(command="start_afa", context={"goal": "review", "discomfort": "none", "concern": "none"})
    def ok(raw):
        assert raw["statusCode"] == 200, [repr(e) for e in h.errors]
        return body(raw)
    first = ok(invoke(rounds.start, payload))
    assert first == ok(invoke(rounds.start, payload))
    assert first["display"]["policy"] == member_afa.ADAPTIVE_VERSION
    operation = first["operation_ref"]
    question = first["display"]["questions"][0]
    command = dict(command="answer", operation_ref=operation, step=first["step"], path=question["path"], value="ordinary")
    turn = ok(invoke(rounds.answer, command))
    assert turn == ok(invoke(rounds.answer, command))
    stopped = ok(invoke(rounds.answer, dict(command="answer", operation_ref=operation, step=turn["step"], path="afa.stop", value="stop")))
    assert stopped["display"]["afa_v5"]["stop_trigger"] == "USER_REQUEST"
    saved = ok(h.round_finish(dict(operation_ref=operation, step=stopped["step"])))
    assert saved["result"] == stopped["display"] and model.calls == 0
    assert ok(h.work(read=True, inspect=lambda w, auth: member_completion.read(w, **auth,
        operation=_issue_server_quota_operation_context(operation, "routine_review")))) == saved
    from test_member_summary_projection import projection_refs
    refs = projection_refs(h, _issue_server_quota_operation_context(operation, "routine_review"))
    stored = h.db.execute("SELECT record_ref FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchall()
    assert sorted(row["record_ref"] for row in stored) == sorted([refs["result"], refs["summary"]])
    # The new trace shares the existing personal record lifecycle; it has no
    # independent research copy or retention extension.
    h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp() WHERE category='questionnaire'")
    page = ok(h.work(read=True, inspect=lambda w, auth: w._tx(auth,
        lambda domain: member_completion.list_summaries_in_transaction(domain))))
    assert page == {"records": [], "next_cursor": None}


@pytest.mark.usefixtures("postgres17")
def test_E12_v5_local_atomic_turn_and_user_stop(local_endpoint, monkeypatch):
    h, _, payload, request = local_endpoint
    monkeypatch.setattr(rounds, "_new_afa_version", lambda ctx: member_afa.ADAPTIVE_VERSION)
    payload.update(command="start_afa", context={"goal": "review", "discomfort": "none", "concern": "none", "population": "adult"})
    first = body(request("intake", payload))
    assert first == body(request("intake", payload))
    assert first["display"]["policy"] == member_afa.ADAPTIVE_VERSION
    assert "afa_v5" not in first["display"]
    q = first["display"]["questions"][0]
    answer = dict(command="answer", operation_ref=first["operation_ref"], step=first["step"], path=q["path"], value="ordinary")
    answered = body(request("intake", answer))
    assert answered == body(request("intake", answer))
    correction = {**answer, "step": answered["step"], "value": "unknown"}
    corrected = body(request("intake", correction))
    assert corrected == body(request("intake", correction))
    assert "afa_v5" not in corrected["display"]
    # Unknown safety legitimately ends this one-product fixture. A control
    # which is no longer offered must not become valid through projection.
    assert corrected["display"]["afa_status"]["judgment"] == "PARTIAL"
    assert request("intake", dict(command="answer", operation_ref=first["operation_ref"],
        step=corrected["step"], path="afa.stop", value="stop"))["statusCode"] == 400
    restored = body(request("intake", {**answer, "step": corrected["step"]}))
    command = dict(command="answer", operation_ref=first["operation_ref"], step=restored["step"], path="afa.stop", value="stop")
    stopped = body(request("intake", command))
    assert stopped == body(request("intake", command))
    assert stopped["display"]["afa_status"]["stop_reason"] == "USER_REQUEST"
    assert body(request("read", dict(command="session", operation_ref=first["operation_ref"]))) == stopped
    assert body(request("read", dict(command="lookup_start", request_id=payload["request_id"]))) == stopped
    finish = dict(command="finish", operation_ref=first["operation_ref"], step=stopped["step"])
    final = body(request("intake", finish))
    assert final == body(request("intake", finish))
    assert final["result"] == stopped["display"]
    assert body(request("read", dict(command="read", operation_ref=first["operation_ref"]))) == final
    saved = body(h.work(read=True, inspect=lambda w, auth: member_completion.read(w, **auth,
        operation=_issue_server_quota_operation_context(first["operation_ref"], "routine_review"))))
    assert "audit" in saved["result"]["afa_v5"] and "snapshot" in saved["result"]["afa_v5"]
    from skin_engine.kb_preview.member_afa_public import response_view
    assert response_view(saved) == final

@pytest.mark.usefixtures('postgres17')
@pytest.mark.parametrize('completed', [False,True])
def test_candidate4_unavailable_v10_read_restart_and_quota_boundary(local_endpoint,monkeypatch,completed):
    from skin_engine.kb_preview import member_afa_v5
    h,_,payload,request=local_endpoint
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:member_afa.ADAPTIVE_VERSION)
    payload.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'none','population':'adult'})
    first=body(request('intake',payload));op=first['operation_ref']
    turn=body(request('intake',dict(command='answer',operation_ref=op,step=first['step'],path='afa.stop',value='stop')))
    if completed:
        saved=body(request('intake',dict(command='finish',operation_ref=op,step=turn['step'])))
    original_contract=member_afa_v5.contract
    monkeypatch.setattr(member_afa_v5,'contract',lambda env,policy:{**original_contract(env,policy),'implementation':'new-installed-runtime'})
    current=body(request('read',dict(command='session',operation_ref=op)))
    if completed:
        assert current['status']=='completed' and current['display']==saved['result']
        assert body(request('read',dict(command='read',operation_ref=op)))==saved
        assert body(request('intake',dict(command='finish',operation_ref=op,step=turn['step'])))==saved
    else:
        assert current['status']=='policy_restart_required'
        for command in [dict(command='answer',path='context.discomfort',value='current'),dict(command='finish')]:
            response=body(request('intake',dict(**command,operation_ref=op,step=turn['step'])))
            assert response==current
        assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==0
        assert body(request('intake',dict(command='cancel',operation_ref=op)))['status']=='cancelled'


def test_candidate4_old_admitted_save_is_preserved_and_explained(round_case,monkeypatch):
    from skin_engine.dev_afa import v5_adapter
    h,invoke,p,_=round_case
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:member_afa.ADAPTIVE_VERSION)
    p.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'none'})
    first=body(invoke(rounds.start,p));op=_issue_server_quota_operation_context(first['operation_ref'],'routine_review')
    stopped=body(invoke(rounds.answer,dict(command='answer',operation_ref=op.operation_ref,step=0,path='afa.stop',value='stop')))
    def lost_ack(*a,**kw):raise RuntimeError('synthetic stop after admission')
    monkeypatch.setattr(member_completion,'finish',lost_ack)
    assert h.round_finish(dict(operation_ref=op.operation_ref,step=stopped['step']))['statusCode']==503
    monkeypatch.setattr(v5_adapter,'_implementation_digest',lambda:'different-installed-code')
    from skin_engine.kb_preview.app_bridge import AppBridge
    pending=body(h.work(read=True,inspect=lambda w,a:rounds.state(w,AppBridge(),a,op)))
    assert pending['status']=='save_pending' and pending['reason']=='pinned_runtime_required'
    assert h.work(inspect=lambda w,a:rounds.cancel(w,a,op))['statusCode']!=200
    assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchall()==[{'status':'reserved'}]
