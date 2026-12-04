import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_app_public_loop_worker import worker, public_member, public_vault
from test_kb_member_result_candidate import synthetic_result
from skin_engine.app_quota_operation import new_server_quota_operation_context
from skin_engine.kb_preview import member_completion as kb
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
from skin_engine.kb_preview.app_bridge import digest
from tools.p3_a04_migration import split_sql_statements


@pytest.fixture
def review(worker,tmp_path,monkeypatch):
    h=worker
    for sql in split_sql_statements(Path(kb.__file__).with_name('sql').joinpath('complete_kb_choice_result.sql').read_text()):
        h.db.execute(sql)
    migration=Path(__file__).resolve().parents[1]/'db/app/0107_app_review_atomic_start.sql'
    for sql in split_sql_statements(migration.read_text()):
        h.db.execute(sql)
    result=synthetic_result(tmp_path,monkeypatch)
    # The fixture's account holds the exact same saved portfolio as the evaluation.
    p={'version':'1.2.0','periods':{'am':['fixture-cleanser'],'pm':[]},
       'products':[{'id':'fixture-cleanser','name':'합성 세정제','brand':'합성','option':'','match_source':'catalog','frequency':'7',
                         'depletion_status':'not_tracking','evidence_status':'review_required','source_url':None,'provenance_hash':None}]}
    assert digest(p)==result['input']['portfolio_fingerprint']
    h.db.execute('UPDATE service.app_routine_portfolio SET payload=%s::jsonb,revision=1',(json.dumps(p),))
    def prepare(result,nonce):
        prepared=[]
        r=h.run(lambda ctx,_:(prepared.append(kb.prepare(ctx,nonce,result,original_expiry=None)) or {}))
        assert r['statusCode']==200,h.errors
        return prepared[0]
    nonce=new_server_quota_operation_context('routine_review')
    submission=prepare(result,nonce)
    def finish(s=submission):
        return h.work(inspect=lambda w,auth:kb.finish(w,**auth,submission=s))
    def read(s=submission):
        return h.work(read=True,inspect=lambda w,auth:kb.read(w,**auth,operation=s.operation))
    h.page=lambda **p: h.work(read=True,inspect=lambda w,auth:kb.list_completed(w,**auth,**p))
    h.resume=lambda s: h.work(inspect=lambda w,auth:kb.resume(w,ReleaseCatalogBridge(tmp_path/'held.zip'),**auth,operation=s.operation))
    return h,submission,finish,read,prepare,result,nonce


def body(response):
    assert response['statusCode']==200,response
    return json.loads(response['body'])


def test_atomic_delivery_idempotent_and_quota_cap(review):
    h,s,finish,read,prepare,result,nonce=review
    assert body(read())=={'status':'not_started','result':None}
    assert body(h.page())=={'records':[],'next_cursor':None}
    first=finish()
    assert first['statusCode']==200,([str(e) for e in h.errors],h.wire_errors)
    assert body(first)['status']=='completed' and body(first)['result']==json.loads(s.encoded)
    assert read()==first and finish()==first and h.engine_calls==[]
    changed=deepcopy(result);changed['guidance']=[]
    other=prepare(changed,nonce)
    assert other.operation.operation_ref==s.operation.operation_ref
    assert finish(other)['statusCode']==503
    for _ in range(2):
        assert body(finish(prepare(result,new_server_quota_operation_context('routine_review'))))['status']=='completed'
    assert body(finish(prepare(result,new_server_quota_operation_context('routine_review'))))['status']=='quota_unavailable'
    first_page=body(h.page(limit=2))
    second_page=body(h.page(before=first_page['next_cursor'],limit=2))
    assert second_page['next_cursor'] is None and len(second_page['records'])==1
    assert second_page['records'][0]['operation_ref']==s.operation.operation_ref
    assert len({r['record_ref'] for r in first_page['records']+second_page['records']})==3
    assert h.db.execute("SELECT status,count(*) AS n FROM service.app_quota_usage GROUP BY status").fetchall()==[{'status':'completed','n':3}]
    # One immutable result plus one encrypted list projection per charged review.
    assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==6


def test_stale_portfolio_is_rejected_before_reservation(review):
    h,s,finish,read,*_=review
    h.db.execute('UPDATE service.app_routine_portfolio SET revision=2')
    assert finish()['statusCode']==503 and body(read())['status']=='not_started'
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==0


def test_failed_completion_rolls_back_result_and_explicit_resume_uses_same_reservation(review,monkeypatch):
    h,s,finish,read,*_=review
    execute=h.rds.execute_statement
    def reject_completion(**kw):
        if 'SELECT service.complete_kb_choice_result' in kw.get('sql',''):
            return h.rds.response(formattedRecords=json.dumps([{'completed':False}]))
        return execute(**kw)
    monkeypatch.setattr(h.rds,'execute_statement',reject_completion)
    assert finish()['statusCode']==503 and body(read())=={'status':'pending','result':None}
    assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==0
    monkeypatch.setattr(h.rds,'execute_statement',execute)
    assert body(h.resume(s))=={'status':'completed','result':json.loads(s.encoded)}
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==1


@pytest.mark.parametrize('lost_after',['reserved','completed'])
def test_lost_ack_stops_request_and_new_read_resolves_original_state(review,monkeypatch,lost_after):
    h,s,finish,read,*_=review
    commit=h.rds.commit_transaction
    def lose_ack(**kw):
        ack=commit(**kw)
        rows=h.db.execute('SELECT status FROM service.app_quota_usage').fetchall()
        if rows==[{'status':lost_after}]:
            raise TimeoutError('synthetic lost ACK')
        return ack
    monkeypatch.setattr(h.rds,'commit_transaction',lose_ack)
    assert finish()['statusCode']==503
    assert h.rds.calls[-1][0]=='commit'
    monkeypatch.setattr(h.rds,'commit_transaction',commit)
    assert body(read())['status']==('pending' if lost_after=='reserved' else 'completed')
    assert body(h.resume(s))=={'status':'completed','result':json.loads(s.encoded)}
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==1


def test_two_overlapping_saves_share_one_result_and_charge(review):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    h,s,finish,read,*_=review
    barrier=Barrier(2)
    def submit():
        barrier.wait(timeout=10)
        return finish()
    with ThreadPoolExecutor(max_workers=2) as pool:
        work=[pool.submit(submit) for _ in range(2)]
        outcomes=[f.result() for f in work]
    assert all(r['statusCode']==200 for r in outcomes),([str(e) for e in h.errors],outcomes)
    assert outcomes[0]==outcomes[1]==read()
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==1
    assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==2


def test_expired_source_is_not_listed_or_returned(review):
    h,s,finish,read,*_=review
    assert body(finish())['status']=='completed'
    h.db.execute("""UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp()
                    WHERE category='questionnaire'""")
    assert body(h.page())=={'records':[],'next_cursor':None}
    before=len(h.kms.calls)
    assert read()['statusCode']==503
    assert len(h.kms.calls)==before


def test_candidate_member_http_reads_and_default_public_routes_are_unchanged(review,tmp_path):
    from skin_engine.kb_preview.member_http import KbMemberCandidateDispatcher, compose_kb_member_routes
    from skin_engine.app_public_dispatch import PublicAuthDispatcher
    from test_app_public_dispatch import event,handlers
    from test_app_public_runtime_context import issue
    from test_app_public_member_composition import TOKEN
    h,s,finish,_,*_=review
    assert body(finish())['status']=='completed'
    context=issue(h.environment)
    routes=handlers(lambda *_: (_ for _ in ()).throw(AssertionError('unexpected original route')))
    original=PublicAuthDispatcher(context=context,routes=routes)
    routes.update(compose_kb_member_routes(context=context,model=None,client_factory=lambda name: h.kms if name=='kms' else h.rds,
                                        bridge=ReleaseCatalogBridge(tmp_path/'held.zip')))
    app=KbMemberCandidateDispatcher(context=context,routes=routes)
    def request(command,**extra):
        e=event('POST','/api/v1/app/kb/read',json.dumps(dict(version='poppy-kb-member-v1',command=command,**extra)))
        e['headers']={'authorization':'Bearer '+TOKEN,'content-type':'application/json'}
        return e
    assert original.dispatch(request('draft'))['statusCode']==404
    assert body(app.dispatch(request('draft')))['portfolio_revision']==1
    assert app.dispatch(request('draft',account='client-supplied'))['statusCode']==400
    h.environment['APP_MEMBER_INTAKE_PAUSED']='true'
    page=body(app.dispatch(request('list')))
    op=page['records'][0]['operation_ref']
    summary_page=body(app.dispatch(request('list_summaries')))
    assert len(summary_page['records'])==1
    assert summary_page['records'][0]['summary']==json.loads(s.encoded)['review_summary']
    assert summary_page['records'][0]['operation_ref']==op
    latest=request('latest_summary')
    assert body(app.dispatch(latest)) == summary_page
    assert app.dispatch(request('latest_summary',before={}))['statusCode']==400
    latest['headers']['authorization']='Bearer '+'x'*43
    assert app.dispatch(latest)['statusCode']==401
    read=request('read',operation_ref=op)
    response=app.dispatch(read)
    assert response['headers']['Cache-Control']=='no-store' and body(response)['result']==json.loads(s.encoded)
    read['headers']['authorization']='Bearer '+'x'*43
    before=len(h.kms.calls)
    assert app.dispatch(read)['statusCode']==401 and len(h.kms.calls)==before
