"""Fresh read/write batches: authority faults roll back, no replay on unknown ACK."""
import json
import pytest
from test_kb_atomic_code_policy import local_endpoint,scoped_case,postgres17
from test_kb_member_population_scope import review,worker,public_vault,public_member
from test_kb_member_completion import body
from skin_engine import miray_closed_loop_envelope_store_test as records

pytestmark=pytest.mark.usefixtures('postgres17')

@pytest.mark.parametrize('fault',['notice','expiry','ack','descriptor'])
def test_write_snapshot_fault_cannot_commit_or_advance(local_endpoint,monkeypatch,fault):
    h,_,p,request=local_endpoint
    turn=body(request('intake',p));q=turn['display']['questions'][0]
    payload=dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped')
    before=h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    query=records._Transaction.query;seen=[]
    def changed(ctx,sql,params):
        if sql!=records.record_append_snapshot_sql():return query(ctx,sql,params)
        seen.append(True)
        if fault=='notice':params={**params,'sensitive':'ended'}
        if fault=='expiry':params={**params,'expiry':'2000-01-01T00:00:00+00:00'}
        rows=query(ctx,sql,params)
        for row in rows:
            if fault=='ack' and row['part']=='ack':row['payload']='{"parents":1,"descriptors":0}'
            if fault=='descriptor' and row['part']=='authority':
                value=json.loads(row['payload']);m=json.loads(value['touched_metadata'])
                if m is not None:
                    m['binding_sha256']='0'*64;value['touched_metadata']=json.dumps(m);row['payload']=json.dumps(value)
        return rows
    with monkeypatch.context() as patch:
        patch.setattr(records._Transaction,'query',changed)
        assert request('intake',payload)['statusCode']!=200
    assert seen
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before
    assert body(request('read',dict(command='session',operation_ref=turn['operation_ref'])))==turn
    assert body(request('intake',payload))['step']==turn['step']+1


def test_read_batch_rejects_changed_touched_ciphertext(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint;turn=body(request('intake',p))
    query=records._Transaction.query;seen=[]
    def changed(ctx,sql,params):
        rows=query(ctx,sql,params)
        if sql==records.live_query_sql(records.QUOTA_STATUS_SQL):
            for row in rows:
                if row['part']=='authority':
                    value=json.loads(row['payload']);m=json.loads(value['touched_metadata'])
                    if m is not None:
                        m['ciphertext_sha256']='0'*64;value['touched_metadata']=json.dumps(m)
                        row['payload']=json.dumps(value);seen.append(True)
        return rows
    monkeypatch.setattr(records._Transaction,'query',changed)
    response=request('read',dict(command='session',operation_ref=turn['operation_ref']))
    assert seen and response['statusCode']!=200 and 'display' not in response['body']


def test_lock_snapshot_expiring_in_transit_cannot_enter_business_work(local_endpoint,monkeypatch):
    from skin_engine.app_public_data_api import PublicRequestDataApi
    h,_,p,request=local_endpoint
    execute=PublicRequestDataApi.execute;seen=[]
    def changed(db,sql,*args,**kwargs):
        result=execute(db,sql,*args,**kwargs)
        if sql==records.LOCKED_ACCOUNT_SNAPSHOT_SQL:
            rows=json.loads(result['formattedRecords'])
            for row in rows:row['remaining_seconds']=1e-12
            result={**result,'formattedRecords':json.dumps(rows)};seen.append(True)
        return result
    monkeypatch.setattr(PublicRequestDataApi,'execute',changed)
    before=h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    kms=len(h.kms.calls)
    assert request('intake',p)['statusCode']!=200 and seen
    assert len(h.kms.calls)==kms
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before
    assert h.rds.transactions=={}


def test_unknown_write_batch_ack_stops_every_port(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint;turn=body(request('intake',p));q=turn['display']['questions'][0]
    execute=h.rds.execute_statement;seen=[]
    def lost(**kwargs):
        result=execute(**kwargs)
        from skin_engine.app_public_data_api import _PROBE
        if kwargs['sql'] in (records.record_append_snapshot_sql(),records.record_append_snapshot_sql(origin_probe=_PROBE)):
            seen.append(len(h.rds.calls))
            raise TimeoutError('synthetic write ACK loss')
        return result
    monkeypatch.setattr(h.rds,'execute_statement',lost)
    response=request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped'))
    assert response['statusCode']!=200 and seen==[len(h.rds.calls)]
    assert 'display' not in response['body']
