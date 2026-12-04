"""Protected summary projection, legacy migration and own-write delivery faults."""
import json
import pytest
from test_kb_atomic_code_policy import local_endpoint, scoped_case, postgres17
from test_kb_member_population_scope import review, worker, public_vault, public_member
from test_kb_member_completion import body
from skin_engine.kb_preview import member_summary, member_result, member_completion, member_rounds
from skin_engine.app_quota_operation import _issue_server_quota_operation_context
from skin_engine.miray_closed_loop_envelope_store_test import _Transaction

pytestmark=pytest.mark.usefixtures('postgres17')


def completed(case):
    h,_,p,request=case
    turn=body(request('intake',p))
    q=turn['display']['questions'][0]
    turn=body(request('intake',dict(command='answer',operation_ref=turn['operation_ref'],
        step=turn['step'],path=q['path'],value='skipped')))
    saved=body(request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step'])))
    return _issue_server_quota_operation_context(turn['operation_ref'],'routine_review'),saved


def projection_refs(h,op):
    refs={}
    def collect(w,a):
        def work(d):
            ctx=d.original
            refs.update(summary=member_summary.binding(ctx,op).record_ref,
                result=member_result.binding(ctx,op).record_ref,admission=member_completion._admission(ctx,op).record_ref)
            return {}
        return w._tx(a,work)
    body(h.work(read=True,inspect=collect))
    return refs


def test_list_decrypts_only_projection_and_matches_original(local_endpoint,monkeypatch):
    h,_,_,request=local_endpoint;op,saved=completed(local_endpoint)
    refs=projection_refs(h,op);seen=[];read=_Transaction.read
    def traced(ctx,*,binding):
        seen.append(binding.record_ref)
        return read(ctx,binding=binding)
    monkeypatch.setattr(_Transaction,'read',traced)
    page=body(request('read',dict(command='list_summaries')))
    assert page['records'][0]['summary']==saved['result']['review_summary']
    assert seen==[refs['summary']]
    meta=h.db.execute('SELECT record_ref,delete_after FROM care_sensitive.app_history_record WHERE record_ref=ANY(%s)',(list(refs.values()),)).fetchall()
    deadlines={r['record_ref']:r['delete_after'] for r in meta}
    assert deadlines[refs['summary']]==deadlines[refs['result']]


@pytest.mark.parametrize('fault',['ciphertext','binding','expiry','deleted','owner','consent'])
def test_projection_rejects_changed_original_without_reading_body(local_endpoint,monkeypatch,fault):
    h,_,_,request=local_endpoint;op,_=completed(local_endpoint);refs=projection_refs(h,op)
    original=_Transaction.validate_record_proofs;seen=[]
    def changed(ctx,proofs):
        # A privileged fixture mutates storage after the page SELECT. Normal
        # service writes cannot bypass these held account/history locks.
        ref=refs['result'];seen.append(True)
        if fault=='ciphertext':h.db.execute("UPDATE care_sensitive.app_history_record SET payload_ciphertext=payload_ciphertext||'\\x00'::bytea WHERE record_ref=%s",(ref,))
        elif fault=='binding':h.db.execute("UPDATE care_sensitive.app_loop_envelope_record SET binding_sha256=repeat('0',64) WHERE record_ref=%s",(ref,))
        elif fault=='expiry':h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp() WHERE record_ref=%s",(ref,))
        elif fault=='deleted':
            h.db.execute('DELETE FROM care_sensitive.app_loop_envelope_record WHERE record_ref=%s',(ref,))
            h.db.execute('DELETE FROM care_sensitive.app_history_record WHERE record_ref=%s',(ref,))
        else:
            proofs=[{**p,'aad':list(p['aad'])} for p in proofs]
            proofs[0]['aad'][2 if fault=='owner' else 3]='sha256:'+'f'*64
        return original(ctx,proofs)
    monkeypatch.setattr(_Transaction,'validate_record_proofs',changed)
    response=request('read',dict(command='list_summaries'))
    assert seen and response['statusCode']!=200 and 'summary' not in response['body']


@pytest.mark.parametrize('shorten',[False,True])
def test_legacy_projection_backfill_is_idempotent_and_preserves_expiry(local_endpoint,monkeypatch,shorten):
    h,_,_,request=local_endpoint
    with monkeypatch.context() as patch:
        patch.setattr(member_summary,'save',lambda *a,**kw:None)
        op,saved=completed(local_endpoint)
    refs=projection_refs(h,op)
    if shorten:
        h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp()+interval '1 hour' WHERE record_ref=%s",(refs['result'],))
    original=h.db.execute('SELECT payload_ciphertext,first_collected_at,delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(refs['result'],)).fetchone()
    assert body(request('read',dict(command='list_summaries')))['records'][0]['summary']==saved['result']['review_summary']
    def backfill(w,a):
        return w._tx(a,lambda d:dict(created=member_summary.backfill_in_transaction(w,d,op)))
    assert body(h.work(inspect=backfill))=={'created':True}
    assert body(h.work(inspect=backfill))=={'created':False}
    assert h.db.execute('SELECT delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(refs['summary'],)).fetchone()['delete_after']==original['delete_after']
    assert h.db.execute('SELECT payload_ciphertext,first_collected_at,delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(refs['result'],)).fetchone()==original
    assert body(request('read',dict(command='list_summaries')))['records'][0]['summary']==saved['result']['review_summary']


def test_summary_failure_rolls_back_result_and_quota(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint;turn=body(request('intake',p));q=turn['display']['questions'][0]
    turn=body(request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped')))
    before=h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    original=member_summary.save
    def failed(*a,**kw):
        original(*a,**kw)
        raise RuntimeError('synthetic projection failure')
    monkeypatch.setattr(member_summary,'save',failed)
    assert request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step']))['statusCode']!=200
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before
    assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchone()['status']=='reserved'


def test_latest_summary_checks_ancestor_not_in_page(local_endpoint,monkeypatch):
    from uuid import uuid4
    from skin_engine.kb_preview import member_afa
    h,_,p,request=local_endpoint
    monkeypatch.setattr(member_rounds,'_new_afa_version',lambda ctx:member_afa.ADAPTIVE_VERSION)
    p.update(command='start_afa',context=dict(goal='review',discomfort='none',concern='friction',population='adult'))
    first=body(request('intake',p));turn=first
    for _ in range(8):
        if not turn['display']['questions']:break
        q=turn['display']['questions'][0]
        turn=body(request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],
            path=q['path'],value='ordinary' if 'ordinary' in q['options'] else 'unknown')))
    assert not turn['display']['questions']
    body(request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step'])))
    turn=body(request('intake',{**p,'request_id':str(uuid4())}))
    assert turn['display']['reused_context']
    if turn['display']['questions']:
        turn=body(request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path='afa.stop',value='stop')))
    saved=body(request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step'])))
    # Source capabilities intentionally stay out of the public response.
    def inspect_sources(w,a):
        op=_issue_server_quota_operation_context(turn['operation_ref'],'routine_review')
        return w._tx(a,lambda d:dict(sources=member_result.read(d.original,op).get('context_sources',[])))
    assert body(h.work(read=True,inspect=inspect_sources))['sources']
    assert len(body(request('read',dict(command='latest_summary')))['records'])==1
    ancestor=projection_refs(h,_issue_server_quota_operation_context(first['operation_ref'],'routine_review'))['result']
    h.db.execute("UPDATE care_sensitive.app_history_record SET payload_ciphertext=payload_ciphertext||'\\x00'::bytea WHERE record_ref=%s",(ancestor,))
    response=request('read',dict(command='latest_summary'))
    assert response['statusCode']!=200 and 'summary' not in response['body']


def test_mutated_own_write_cannot_use_delivery_receipt(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint;turn=body(request('intake',p));q=turn['display']['questions'][0]
    original=member_rounds._save_turn;seen=[]
    def changed(ctx,*a,**kw):
        result=original(ctx,*a,**kw)
        # Corrupt the observed own-write hash at the final release boundary.
        from skin_engine.miray_closed_loop_envelope_store_test import LIVE_RECORD_AUTHORITY_SQL
        ref=next(iter(ctx._written));query=ctx.query
        def wire(sql,params):
            rows=query(sql,params)
            if sql==LIVE_RECORD_AUTHORITY_SQL:
                for row in rows:
                    meta=json.loads(row['touched_metadata'])
                    if meta and meta['record_ref']==ref:
                        meta['ciphertext_sha256']='0'*64
                        row['touched_metadata']=json.dumps(meta);seen.append(ref)
            return rows
        ctx.query=wire
        return result
    monkeypatch.setattr(member_rounds,'_save_turn',changed)
    assert request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped'))['statusCode']!=200
    assert seen
