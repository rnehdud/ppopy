import json
from uuid import uuid4

import pytest
from test_kb_member_completion import review, worker, public_vault, public_member, body
from skin_engine.kb_preview import member_rounds as rounds
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge


class FirstQuestion:
    mode='mock'
    calls=0

    def generate_choice(self,packet):
        self.calls+=1
        return {'action':next(a['id'] for a in packet['actions'] if a['kind']=='ask')}


@pytest.fixture
def round_case(review,tmp_path):
    h=review[0]
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    model=FirstQuestion()
    from skin_engine.kb_preview import member_completion as kb
    def invoke(fn,p):
        return h.work(inspect=lambda w,auth:fn(w,b,model,auth,p))
    draft=body(h.work(read=True,inspect=lambda w,auth:kb.draft(w,b,**auth)))
    payload=dict(command='start',request_id=str(uuid4()),portfolio_revision=draft['portfolio_revision'],
                 portfolio_hash=draft['portfolio_fingerprint'],catalog_hash=draft['catalog_sha256'],edits={},
                 context={'goal':'comfort','discomfort':'current','concern':'friction'},confirmed=True)
    h.round_finish=lambda p:h.work(inspect=lambda w,auth:rounds.finish(w,b,auth,p))
    return h,invoke,payload,model


def test_choices_and_replays_share_original_metered_review(round_case):
    h,invoke,p,model=round_case
    started=body(invoke(rounds.start,p))
    assert started['status']=='ready' and started['step']==0
    assert body(invoke(rounds.start,p))==started
    q=started['display']['questions'][0]
    answer=dict(command='answer',operation_ref=started['operation_ref'],step=0,path=q['path'],value='skipped')
    r=body(invoke(rounds.answer,answer))
    assert r['step']==1 and not r['display']['questions']
    taken=model.calls
    assert body(invoke(rounds.answer,answer))==r and model.calls==taken
    assert invoke(rounds.answer,dict(answer,path='observations.r1~morning.product.roles'))['statusCode']!=200
    assert invoke(rounds.start,dict(p,context={**p['context'],'goal':'review'}))['statusCode']!=200
    assert h.round_finish(dict(operation_ref=r['operation_ref'],step=0))['statusCode']!=200
    saved=body(h.round_finish(dict(operation_ref=r['operation_ref'],step=1)))
    assert saved['result']==r['display'] and saved['status']=='completed'
    assert body(h.round_finish(dict(operation_ref=r['operation_ref'],step=1)))==saved and model.calls==taken
    assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchall()==[{'status':'completed'}]


@pytest.mark.parametrize("owner_review", [False,True])
def test_candidate_http_choices_to_saved_history(round_case,tmp_path,monkeypatch,owner_review):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.member_http import KbMemberCandidateDispatcher,compose_kb_member_routes
    h,_,p,model=round_case
    if owner_review:
        from datetime import datetime,timedelta,timezone
        import hashlib
        from skin_engine import app_owner_review_allowance as allowance
        account=h.db.execute('SELECT account_ref FROM service.app_history_consent').fetchone()['account_ref']
        now=datetime.now(timezone.utc)
        policy=dict(version=allowance.VERSION,enabled=True,grant_id='owner-ui-review-20261112-v1',account_sha256=hashlib.sha256(account.encode()).hexdigest(),starts_at=(now-timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ'),expires_at=(now+timedelta(days=6)).strftime('%Y-%m-%dT%H:%M:%SZ'),max_units=30)
        monkeypatch.setattr(allowance,'load',lambda _:policy.copy())
    context=issue(h.environment)
    routes=handlers(lambda *_: (_ for _ in ()).throw(AssertionError('Unexpected path')))
    routes.update(compose_kb_member_routes(context=context,client_factory=lambda name:h.kms if name=='kms' else h.rds,
                bridge=ReleaseCatalogBridge(tmp_path/'held.zip'),model=model))
    app=KbMemberCandidateDispatcher(context=context,routes=routes)
    def request(path,payload,token=TOKEN):
        e=event('POST','/api/v1/app/kb/'+path,json.dumps(dict(version='poppy-kb-member-v1',**payload)))
        e['headers']={'content-type':'application/json','authorization':'Bearer '+token}
        return app.dispatch(e)
    assert request('intake',{**p,'result':{'fake':True}})['statusCode']==400
    assert request('intake',{**p,'confirmed':False})['statusCode']==400
    assert request('intake',p,token='X'*43)['statusCode']==401
    assert model.calls==0 and h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==0
    preview={k:p[k] for k in ('portfolio_revision','portfolio_hash','catalog_hash','edits')}
    assert request('intake',{**preview,'command':'preview','edits':{'rows.r1.product_id':'fake'}})['statusCode']==400
    edited=body(request('intake',{**preview,'command':'preview','edits':{'morning_water_only':True}}))
    assert edited['morning_water_only'] and model.calls==0
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==0
    s=body(request('intake',p));op=s['operation_ref']
    assert body(request('read',dict(command='lookup_start',request_id=p['request_id'])))==s
    assert body(request('read',dict(command='active')))['records'][0]['operation_ref']==op
    assert request('intake',dict(command='finish',operation_ref=op,step=0))['statusCode']==400
    q=s['display']['questions'][0]
    a=dict(command='answer',operation_ref=op,step=0,path=q['path'],value='skipped')
    r=body(request('intake',a))
    assert r['display']['questions']==[]
    saved=body(request('intake',dict(command='finish',operation_ref=op,step=1)))
    assert saved['result']==r['display']
    assert request('intake',dict(command='cancel',operation_ref=op))['statusCode']==409
    assert body(request('read',dict(command='active')))=={'records':[]}
    assert body(request('read',dict(command='read',operation_ref=op)))==saved
    assert body(request('read',dict(command='list')))['records'][0]['operation_ref']==op
    assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchall()==[{'status':'completed'}]
    assert h.db.execute('SELECT max_units FROM service.app_quota_allocation').fetchall()==[{'max_units':30 if owner_review else 3}]


def test_lost_reservation_ack_can_continue_same_session_explicitly(round_case,tmp_path):
    from skin_engine.app_quota_operation import _issue_server_quota_operation_context
    h,invoke,p,model=round_case
    commit=h.rds.commit_transaction
    def disconnect(**kw):
        ack=commit(**kw)
        if 'loop_reserve' in kw['secretArn'] and h.db.execute('SELECT 1 FROM service.app_quota_usage').fetchone():
            raise TimeoutError('synthetic lost response')
        return ack
    h.rds.commit_transaction=disconnect
    try:
        assert invoke(rounds.start,p)['statusCode']==503
    finally:
        h.rds.commit_transaction=commit
    assert model.calls==0
    ref=h.db.execute('SELECT operation_ref FROM service.app_quota_usage').fetchone()['operation_ref']
    op=_issue_server_quota_operation_context(ref,'routine_review')
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    def lookup():
        return body(h.work(read=True,inspect=lambda w,auth:rounds.state(w,b,auth,op)))
    assert lookup()['status']=='start_unconfirmed' and model.calls==0
    recover=lambda:body(h.work(inspect=lambda w,auth:rounds.recover_start(w,b,model,auth,op)))
    turn=recover()
    assert lookup()==turn and turn['step']==0 and turn['display']['questions']
    calls_after=model.calls
    # A single eligible answer branch is intentionally chosen by policy.
    if calls_after==0:assert turn['display']['selection']['mode']=='code_policy'
    assert recover()==turn and model.calls==calls_after
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==1


@pytest.mark.parametrize('next_turn',[False,True],ids=['first','answer'])
def test_inflight_choice_replays_and_recovers_without_another_model(round_case,tmp_path,monkeypatch,next_turn):
    from skin_engine.app_quota_operation import _issue_server_quota_operation_context
    h,invoke,p,model=round_case
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    op=lambda:_issue_server_quota_operation_context(
        h.db.execute('SELECT operation_ref FROM service.app_quota_usage').fetchone()['operation_ref'],'routine_review')
    read=lambda:body(h.work(read=True,inspect=lambda w,a:rounds.state(w,b,a,op())))
    step=int(next_turn)
    if next_turn:
        first=body(invoke(rounds.start,p))
        q=first['display']['questions'][0]
        request=dict(command='answer',operation_ref=first['operation_ref'],step=0,path=q['path'],value='skipped')
        perform=lambda:invoke(rounds.answer,request)
    else:
        perform=lambda:invoke(rounds.start,p)
    assess=rounds._assess
    entered=[]
    def waiting(bridge,doc,transport,turn=None,editing=False):
        # Simulate a competing connection while the original model is running.
        assert not h.rds.transactions
        if transport is not None:
            entered.append('model')
            assert read()=={'status':'selection_pending','operation_ref':op().operation_ref,'pending_step':step}
            assert body(perform())==read()
            recovered=body(h.work(inspect=lambda w,a:rounds.recover_selection(w,b,a,op(),step)))
            assert recovered['display']['selection']['model_called'] is False
            assert recovered['step']==step
        return assess(bridge,doc,transport,turn,editing)
    monkeypatch.setattr(rounds,'_assess',waiting)
    result=body(perform())
    assert entered==['model'] and result==read()
    assert result['display']['selection']['model_called'] is False
    assert result['display']['selection']['mode']=='explicit_kb_recovery'
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==1


@pytest.mark.parametrize('interrupt',['portfolio','consent'])
def test_stale_model_result_is_not_written_or_released(round_case,tmp_path,monkeypatch,interrupt):
    from test_app_public_member_composition import call,PublicAuthDispatcher,compose_public_member_routes,handlers,issue
    from skin_engine.app_quota_operation import _issue_server_quota_operation_context
    h,invoke,p,_=round_case
    ctx=issue(h.environment)
    routes=handlers(lambda *_:None)
    from skin_engine.kb_preview.member_http import settle_ended_reviews
    routes.update(compose_public_member_routes(context=ctx,client_factory=lambda _:h.rds,after_history_ended=settle_ended_reviews))
    member=PublicAuthDispatcher(context=ctx,routes=routes)
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    assess=rounds._assess
    changed=[]
    def interrupted(*args):
        assert not h.rds.transactions
        if interrupt=='consent':
            h.db.execute('''INSERT INTO service.app_quota_usage(account_ref,operation_ref,allocation_ref,feature,status,created_at)
                SELECT account_ref,%s,allocation_ref,feature,'reserved',clock_timestamp()
                FROM service.app_quota_usage LIMIT 1''',('sha256:'+'f'*64,))
            status=call(member,'GET','/api/v1/app/history-consent')
            call(member,'POST','/api/v1/app/history-consent',dict(choice='withdraw',revision=status['revision'],notice_version=status['notice_version']))
        else:
            status=call(member,'GET','/api/v1/app/portfolio')
            portfolio=status['portfolio']
            portfolio['periods']={'am':[],'pm':['fixture-cleanser']}
            call(member,'PUT','/api/v1/app/portfolio',dict(expected_revision=status['revision'],portfolio=portfolio))
        changed.append(interrupt)
        return assess(*args)
    monkeypatch.setattr(rounds,'_assess',interrupted)
    attempt=invoke(rounds.start,p)
    assert changed==[interrupt] and attempt['statusCode']!=200
    other='sha256:'+'f'*64
    ref=h.db.execute('SELECT operation_ref FROM service.app_quota_usage WHERE operation_ref<>%s',(other,)).fetchone()['operation_ref']
    op=_issue_server_quota_operation_context(ref,'routine_review')
    a=h.work(read=True,inspect=lambda w,auth:rounds.state(w,b,auth,op))
    if interrupt=='portfolio':
        assert body(a)=={'status':'portfolio_changed','operation_ref':ref}
        assert body(h.work(read=True,inspect=lambda w,auth:{
            'items':w._tx(auth,lambda d:rounds._latest(d.original,op))}))=={'items':-1}
        cancel=lambda:body(h.work(inspect=lambda w,auth:rounds.cancel(w,auth,op)))
        assert cancel()==cancel()=={'status':'cancelled','operation_ref':ref}
        assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchall()==[{'status':'cancelled'}]
        assert body(h.work(read=True,inspect=lambda w,auth:rounds.active(w,auth)))=={'records':[]}
        quota=call(member,'GET','/api/v1/app/quota-status')
        assert next(f for f in quota['features'] if f['feature']=='routine_review')['used']==0
    else:
        assert a['statusCode']!=200 and 'display' not in a['body']
        states={r['operation_ref']:r['status'] for r in h.db.execute('SELECT operation_ref,status FROM service.app_quota_usage')}
        assert states=={ref:'cancelled',other:'reserved'}
    assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==0


def test_unknown_release_of_auth_read_stops_before_inference(round_case,tmp_path,monkeypatch):
    from skin_engine.app_quota_operation import _issue_server_quota_operation_context
    h,invoke,p,model=round_case
    original=h.rds.rollback_transaction
    dispatches=[]
    evaluate=rounds._assess
    def count(*args):
        dispatches.append(True)
        return evaluate(*args)
    monkeypatch.setattr(rounds,'_assess',count)
    def lose_ack(**kw):
        reply=original(**kw)
        if kw['secretArn']==h.rds.policy['credentials']['account']['secret_arn']:
            raise TimeoutError('synthetic auth read rollback ACK lost')
        return reply
    monkeypatch.setattr(h.rds,'rollback_transaction',lose_ack)
    response=invoke(rounds.start,p)
    assert response['statusCode']==503 and not dispatches and h.rds.calls[-1][0]=='rollback'
    monkeypatch.setattr(h.rds,'rollback_transaction',original)
    ref=h.db.execute('SELECT operation_ref FROM service.app_quota_usage').fetchone()['operation_ref']
    op=_issue_server_quota_operation_context(ref,'routine_review')
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    pending=body(h.work(read=True,inspect=lambda w,a:rounds.state(w,b,a,op)))
    assert pending=={'status':'selection_pending','operation_ref':ref,'pending_step':0}
    resumed=body(h.work(inspect=lambda w,a:rounds.recover_selection(w,b,a,op,0)))
    assert resumed['step']==0 and resumed['display']['selection']['model_called'] is False
    assert model.calls==0 and len(dispatches)==1


def test_failed_consent_end_settlement_rolls_back_consent_and_reservation(round_case):
    from test_app_public_member_composition import call,PublicAuthDispatcher,compose_public_member_routes,handlers,issue
    from skin_engine.kb_preview.member_http import settle_ended_reviews
    h,invoke,p,_=round_case
    first=body(invoke(rounds.start,p))
    assert first['status']=='ready'
    ctx=issue(h.environment)
    calls=[]
    def fail_after_settlement(*args):
        settle_ended_reviews(*args)
        calls.append(True)
        raise RuntimeError('synthetic precommit failure')
    routes=handlers(lambda *_:None)
    routes.update(compose_public_member_routes(context=ctx,client_factory=lambda _:h.rds,after_history_ended=fail_after_settlement))
    app=PublicAuthDispatcher(context=ctx,routes=routes)
    status=call(app,'GET','/api/v1/app/history-consent')
    call(app,'POST','/api/v1/app/history-consent',dict(choice='withdraw',revision=status['revision'],notice_version=status['notice_version']),status=503)
    assert calls==[True]
    assert call(app,'GET','/api/v1/app/history-consent')==status
    assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchall()==[{'status':'reserved'}]


def test_changed_portfolio_preserves_an_already_accepted_save(round_case,tmp_path,monkeypatch):
    from skin_engine.kb_preview import member_completion as completion
    from skin_engine.app_quota_operation import _issue_server_quota_operation_context
    h,invoke,p,model=round_case
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    start=body(invoke(rounds.start,p))
    op=_issue_server_quota_operation_context(start['operation_ref'],'routine_review')
    q=start['display']['questions'][0]
    body(invoke(rounds.answer,dict(command='answer',operation_ref=op.operation_ref,step=0,path=q['path'],value='skipped')))
    original=completion.finish
    def changed(*args,**kwargs):
        h.db.execute('UPDATE service.app_routine_portfolio SET revision=revision+1')
        raise RuntimeError('synthetic interruption after save admission')
    monkeypatch.setattr(completion,'finish',changed)
    assert h.round_finish(dict(operation_ref=op.operation_ref,step=1))['statusCode']==503
    assert body(h.work(read=True,inspect=lambda w,a:rounds.state(w,b,a,op)))=={'status':'save_pending','operation_ref':op.operation_ref,'step':1}
    pending = body(h.work(read=True,inspect=lambda w,a:w._tx(a,lambda d:
        rounds.active_in_transaction(d.original,pending_saves_only=True))))['records']
    assert [(item['operation_ref'], item['save_pending']) for item in pending] == [(op.operation_ref, True)]
    assert h.work(inspect=lambda w,a:rounds.cancel(w,a,op))['statusCode']!=200
    monkeypatch.setattr(completion,'finish',original)
    recovered=body(h.round_finish(dict(operation_ref=op.operation_ref,step=1)))
    assert recovered['status']=='completed' and recovered['result']['revision']>0
    from types import SimpleNamespace
    from skin_engine.kb_preview import member_result, member_summary
    ctx = SimpleNamespace(**h.db.execute('SELECT account_ref AS account,consent_ref AS consent FROM service.app_history_consent').fetchone())
    refs = h.db.execute("SELECT record_ref FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchall()
    assert sorted(row['record_ref'] for row in refs) == sorted([
        member_result.binding(ctx,op).record_ref, member_summary.binding(ctx,op).record_ref])
