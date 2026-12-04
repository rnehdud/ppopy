"""Disposable PG17 v10 call budget and immutable-output comparison; no live data."""
from collections import Counter
import hashlib,json,os,time
from pathlib import Path
import pytest
from test_kb_atomic_code_policy import local_endpoint,scoped_case,postgres17
from test_kb_member_population_scope import review,worker,public_vault,public_member
from test_kb_member_completion import body
from skin_engine.kb_preview import member_rounds as rounds,member_afa

@pytest.mark.usefixtures('postgres17')
def test_shared_operation_checked_once_without_losing_adapter_guards(public_vault,monkeypatch):
    from skin_engine.app_public_dispatch import PublicRequestOperation
    from skin_engine.app_public_data_api import PublicDatabaseUnavailable
    calls=[];original=PublicRequestOperation.check
    def work(ctx,database):
        def checked(operation):
            if operation is database._operation:calls.append(1)
            return original(operation)
        with monkeypatch.context() as patch:
            patch.setattr(PublicRequestOperation,'check',checked)
            assert database._live() is True
            assert len(calls)==1
            writer=database._adapters['writer']
            identity=writer._policy_identity
            writer._policy_identity='0'*64
            with pytest.raises(PublicDatabaseUnavailable):database._live()
            writer._policy_identity=identity
            operation=writer._operation
            writer._operation=object()
            with pytest.raises(PermissionError):database._live()
            writer._operation=operation
        return True
    assert public_vault.run(work)['statusCode']==200

@pytest.mark.usefixtures('postgres17')
def test_v10_profile(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:member_afa.ADAPTIVE_VERSION)
    p.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'none','population':'adult'})
    reports=[]
    def run(name,channel,payload):
        offset=len(h.rds.calls);k=len(h.kms.calls);t=time.perf_counter()
        value=body(request(channel,payload));calls=h.rds.calls[offset:]
        sql=Counter(kw['sql'] for method,kw in calls if method=='execute')
        display=value.get('display',value.get('result'))
        reports.append(dict(name=name,local_ms=round((time.perf_counter()-t)*1000,2),rds_calls=len(calls),kms_calls=len(h.kms.calls)-k,
            methods=dict(Counter(n for n,_ in calls)),sql=[{'template':q,'count':n} for q,n in sql.most_common()],
            display_sha256=hashlib.sha256(json.dumps(display,sort_keys=True,separators=(',',':')).encode()).hexdigest()))
        return value
    run('overview','read',{'command':'overview'})
    first=run('start','intake',p);op=first['operation_ref']
    assert first==run('duplicate_start','intake',p)
    assert first==run('resume','read',dict(command='session',operation_ref=op))
    q=first['display']['questions'][0]
    turn=run('answer','intake',dict(command='answer',operation_ref=op,step=first['step'],path=q['path'],value='unknown'))
    saved=run('save','intake',dict(command='finish',operation_ref=op,step=turn['step']))
    assert saved['status']=='completed' and saved['result']==turn['display']
    assert saved==run('duplicate_save','intake',dict(command='finish',operation_ref=op,step=turn['step']))
    assert saved==run('reopen','read',dict(command='read',operation_ref=op))
    target=Path(os.environ.get('AFA_LATENCY_PROFILE','build/afa-latency-20261129/synthetic-baseline.json'))
    target.write_text(json.dumps(dict(synthetic=True,actual_AWS_timings=False,requests=reports),indent=2)+'\n')

from test_kb_member_context import round_case,first,restart,answer

def test_reused_context_profile(round_case):
    h,invoke,_,_=round_case
    old,key=first(round_case,value='unknown')
    rows=[]
    def measured(name,fn):
        offset=len(h.rds.calls);kms=len(h.kms.calls);value=fn()
        display=value.get('display',value.get('result'))
        # Operation IDs differ across fresh fixtures; observable guidance does not.
        rows.append(dict(name=name,rds_calls=len(h.rds.calls)-offset,kms_calls=len(h.kms.calls)-kms,
                         display=display))
        return value
    current=measured('reused_start',lambda:restart(round_case))
    assert current['display']['reused_context']
    current=measured('correction',lambda:answer(invoke,current,key,'skipped'))
    current=measured('resume',lambda:body(h.work(read=True,inspect=lambda w,a:rounds.state(w,h.bridge,a,
        __import__('skin_engine.app_quota_operation',fromlist=['_issue_server_quota_operation_context'])._issue_server_quota_operation_context(current['operation_ref'],'routine_review'))))) if hasattr(h,'bridge') else current
    saved=measured('save',lambda:body(h.round_finish(dict(operation_ref=current['operation_ref'],step=current['step']))))
    assert saved['result']==current['display']
    target=Path(os.environ.get('AFA_CONTEXT_PROFILE','build/afa-latency-20261129/context-baseline.json'))
    target.write_text(json.dumps(dict(synthetic=True,actual_AWS_timings=False,requests=rows),indent=2)+'\n')

@pytest.mark.usefixtures('postgres17')
def test_http_reused_context_profile(local_endpoint,monkeypatch):
    from uuid import uuid4
    from skin_engine.kb_preview import member_context
    if os.environ.get('AFA_PROFILE_OLD_CONTEXT')=='1':
        scope=dict(vars(member_context))
        source=Path('build/afa-latency-20261129/baseline-source/skin_engine/kb_preview/member_context.py')
        exec(compile(source.read_bytes(),str(source),'exec'),scope)
        monkeypatch.setattr(member_context,'validate_sources',scope['validate_sources'])
    h,bridge,p,request=local_endpoint
    p.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'friction','population':'adult'})
    turn=body(request('intake',p))
    for _ in range(8):
        if not turn['display']['questions']:break
        q=turn['display']['questions'][0]
        value='ordinary' if 'ordinary' in q['options'] else 'unknown'
        turn=body(request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value=value)))
    assert not turn['display']['questions']
    body(request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step'])))
    monkeypatch.setattr(rounds,'_new_afa_version',lambda ctx:member_afa.ADAPTIVE_VERSION)
    reports=[]
    def run(name,channel,payload):
        offset=len(h.rds.calls);k=len(h.kms.calls);started=time.perf_counter()
        value=body(request(channel,payload))
        reports.append(dict(name=name,rds_calls=len(h.rds.calls)-offset,kms_calls=len(h.kms.calls)-k,
                            local_ms=round(1000*(time.perf_counter()-started),2),value=value))
        return value
    turn=run('reused_start','intake',{**p,'request_id':str(uuid4())})
    assert turn['display']['reused_context']
    op=turn['operation_ref'];key=next(c['path'] for c in turn['answer_controls'] if c['path'].endswith('|method.friction'))
    turn=run('correction','intake',dict(command='answer',operation_ref=op,step=turn['step'],path=key,value='skipped'))
    assert turn==run('resume','read',dict(command='session',operation_ref=op))
    if turn['display']['questions']:
        turn=run('stop','intake',dict(command='answer',operation_ref=op,step=turn['step'],path='afa.stop',value='stop'))
    saved=run('save','intake',dict(command='finish',operation_ref=op,step=turn['step']))
    assert saved['result']==turn['display']
    assert saved==run('reopen','read',dict(command='read',operation_ref=op))
    page=run('list_with_sources','read',dict(command='list_summaries'))
    assert len(page['records'])==2 and all('summary' in row for row in page['records'])
    target=Path(os.environ.get('AFA_HTTP_CONTEXT_PROFILE','build/afa-latency-20261129/http-context-candidate.json'))
    target.write_text(json.dumps(dict(synthetic=True,actual_AWS_timings=False,requests=reports),indent=2)+'\n')

@pytest.mark.usefixtures('postgres17')
@pytest.mark.parametrize('fault',['ciphertext','expiry','missing','binding'])
def test_batched_sources_still_reject_changed_current_records(local_endpoint,monkeypatch,fault):
    from uuid import uuid4
    from skin_engine.miray_closed_loop_envelope_store_test import _Transaction,LIVE_RECORD_AUTHORITY_SQL
    h,_,p,request=local_endpoint
    p.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'friction','population':'adult'})
    turn=body(request('intake',p))
    for _ in range(8):
        if not turn['display']['questions']:break
        q=turn['display']['questions'][0]
        turn=body(request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],
            value='ordinary' if 'ordinary' in q['options'] else 'unknown')))
    body(request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step'])))
    original=_Transaction.validate_read_records;seen=[]
    def changed(ctx,bindings):
        original(ctx,bindings)  # Populate only this held transaction's read cache.
        query=ctx.query;ref=bindings[0].record_ref
        def wire(sql,params):
            rows=query(sql,params)
            if sql==LIVE_RECORD_AUTHORITY_SQL:
                for row in list(rows):
                    metadata=json.loads(row['touched_metadata'])
                    if metadata and metadata['record_ref']==ref:
                        if fault=='missing':rows.remove(row)
                        else:
                            if fault=='ciphertext':metadata['ciphertext_sha256']='0'*64
                            elif fault=='expiry':metadata.update(delete_after='2000-01-01T00:00:00+00:00',state='PENDING_DELETE')
                            else:metadata['binding_sha256']='0'*64
                            row['touched_metadata']=json.dumps(metadata)
                        seen.append(True)
            return rows
        ctx.query=wire
        try:return original(ctx,bindings)
        finally:ctx.query=query
    monkeypatch.setattr(_Transaction,'validate_read_records',changed)
    before=h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']
    assert request('intake',{**p,'request_id':str(uuid4())})['statusCode']==503
    assert seen
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==before
