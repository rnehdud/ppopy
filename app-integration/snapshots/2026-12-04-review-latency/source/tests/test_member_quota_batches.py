"""Real isolated PostgreSQL: quota, origin and ACK boundaries after batching."""
import json
import re
import pytest
from test_kb_atomic_code_policy import local_endpoint,scoped_case,postgres17
from test_kb_member_population_scope import review,worker,public_vault,public_member
from test_kb_member_completion import body
from skin_engine.app_member_quota_queries import (
    QUOTA_LOCKS_SQL,RESERVATION_STATE_SQL,QUOTA_PROJECTION_SQL,INSERT_USAGE_SQL)
from skin_engine.app_public_data_api import PublicRequestDataApi

pytestmark=pytest.mark.usefixtures('postgres17')


def test_start_batches_quota_state_and_preserves_replay(local_endpoint):
    h,_,p,request=local_endpoint
    started=body(request('intake',p))
    sql=[kw['sql'] for method,kw in h.rds.calls if method=='execute']
    assert any(QUOTA_LOCKS_SQL in s for s in sql)
    assert any(RESERVATION_STATE_SQL in s for s in sql)
    assert not any(QUOTA_PROJECTION_SQL in s for s in sql)
    assert any("persist_reserved_review_session" in s for s in sql)
    assert body(request('intake',p))==started
    assert h.db.execute('SELECT status,count(*) AS n FROM service.app_quota_usage GROUP BY status').fetchall()==[{'status':'reserved','n':1}]


def test_numeric_timing_separates_probes_and_fused_queries(local_endpoint):
    from skin_engine.app_request_timing import request_timing
    h,_,p,request=local_endpoint;before=len(h.rds.calls)
    response=request_timing(request)('intake',p)
    assert response['statusCode']==200
    header=response['headers']['Server-Timing']
    counts={name:int(count) for name,count in re.findall(r'([a-z_]+);dur=[0-9.]+;desc="([0-9]+)"',header)}
    assert {'db_origin_probe','db_fused_read','db_fused_write'}<=counts.keys(),header
    assert counts['db_origin_probe']>0 and counts['db_fused_read']>0 and counts['db_fused_write']>0
    assert counts['db_origin_probe']+counts['db_fused_read']+counts['db_fused_write']<=counts['db_execute_statement']
    assert counts['db']==len(h.rds.calls)-before
    assert 'SELECT' not in header and 'account_ref' not in header


@pytest.mark.parametrize('fault',['origin','ack_lost','bad_ack'])
def test_quota_write_bad_origin_or_unknown_ack_never_replays(local_endpoint,monkeypatch,fault):
    h,_,p,request=local_endpoint
    if fault=='origin':
        original=PublicRequestDataApi._member_quota_mutation
        def changed(db,sql,parameters):
            if sql!=INSERT_USAGE_SQL:return original(db,sql,parameters)
            expected=db._expected_probe
            db._expected_probe=lambda:{**expected(),'role':'miray_wrong_role'}
            try:return original(db,sql,parameters)
            finally:db._expected_probe=expected
        monkeypatch.setattr(PublicRequestDataApi,'_member_quota_mutation',changed)
    else:
        execute=h.rds.execute_statement;seen=[]
        def lost(**kw):
            result=execute(**kw)
            if 'changed AS (' in kw['sql'] and 'INSERT INTO service.app_quota_usage' in kw['sql']:
                seen.append(len(h.rds.calls))
                if fault=='ack_lost':raise TimeoutError('synthetic quota write ACK loss')
                rows=json.loads(result['formattedRecords'])
                for row in rows:
                    if row['kind']=='ack':row['payload']='{"count":0}'
                return {**result,'formattedRecords':json.dumps(rows)}
            return result
        monkeypatch.setattr(h.rds,'execute_statement',lost)
    assert request('intake',p)['statusCode']!=200
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==0
    if fault=='ack_lost':assert seen==[len(h.rds.calls)]


def test_bad_quota_projection_counts_cannot_create_questionnaire(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint;execute=h.rds.execute_statement;seen=[]
    before=h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    def changed(**kw):
        result=execute(**kw)
        if RESERVATION_STATE_SQL in kw['sql']:
            rows=json.loads(result['formattedRecords'])
            for row in rows:
                if row['snapshot_kind']=='member':
                    value=json.loads(row['snapshot_row'])
                    if value['part']=='counts':
                        value['payload']='{"used":-1,"pending":0}'
                        row['snapshot_row']=json.dumps(value);seen.append(True)
            result={**result,'formattedRecords':json.dumps(rows)}
        return result
    monkeypatch.setattr(h.rds,'execute_statement',changed)
    assert request('intake',p)['statusCode']!=200 and seen
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before


def test_rejected_session_insert_restores_old_review_and_rolls_back_new_usage(local_endpoint, monkeypatch):
    from uuid import uuid4
    h,_,p,request=local_endpoint
    previous=body(request('intake',p))
    records=h.db.execute('SELECT record_ref FROM care_sensitive.app_history_record ORDER BY record_ref').fetchall()
    original=h.rds.execute_statement
    def reject(**params):
        result=original(**params)
        if 'SELECT service.persist_reserved_review_session' in params['sql']:
            return {**result,'formattedRecords':'[{"saved":false}]'}
        return result
    monkeypatch.setattr(h.rds,'execute_statement',reject)
    assert request('intake',{**p,'request_id':str(uuid4())})['statusCode']!=200
    assert h.db.execute('SELECT operation_ref,status FROM service.app_quota_usage').fetchall()==[
        {'operation_ref':previous['operation_ref'],'status':'reserved'}]
    assert h.db.execute('SELECT record_ref FROM care_sensitive.app_history_record ORDER BY record_ref').fetchall()==records


def test_simultaneous_replay_of_last_unit_creates_one_session(local_endpoint, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4
    from skin_engine.kb_preview import member_completion as completion
    h,_,p,request=local_endpoint
    # Use the real free allocation and fill two completed units.
    for _ in range(2):
        turn=body(request('intake',{**p,'request_id':str(uuid4())}))
        op=turn['operation_ref']
        h.db.execute("UPDATE service.app_quota_usage SET status='completed',settled_at=clock_timestamp() WHERE operation_ref=%s",(op,))
    both_sealed=Barrier(2)
    reserve=completion.reserve_review
    def together(*args,**kwargs):
        if kwargs.get('sealed') is not None:
            both_sealed.wait(timeout=5)
        return reserve(*args,**kwargs)
    monkeypatch.setattr(completion,'reserve_review',together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=[job.result(timeout=15) for job in [pool.submit(request,'intake',p) for _ in range(2)]]
    assert [r['statusCode'] for r in results]==[200,200], (h.errors,h.wire_errors)
    assert body(results[0])==body(results[1])
    assert h.db.execute("SELECT count(*) n FROM service.app_quota_usage WHERE status='reserved'").fetchone()['n']==1
    assert h.db.execute("SELECT count(*) n FROM service.app_quota_usage").fetchone()['n']==3


def test_at_limit_never_persists_a_draft_or_reservation(local_endpoint):
    from uuid import uuid4
    h,_,p,request=local_endpoint
    for _ in range(3):
        turn=body(request('intake',{**p,'request_id':str(uuid4())}))
        h.db.execute("UPDATE service.app_quota_usage SET status='completed',settled_at=clock_timestamp() WHERE operation_ref=%s",(turn['operation_ref'],))
    records=h.db.execute('SELECT record_ref FROM care_sensitive.app_history_record ORDER BY record_ref').fetchall()
    assert body(request('intake',{**p,'request_id':str(uuid4())}))=={'status':'quota_unavailable'}
    assert h.db.execute('SELECT record_ref FROM care_sensitive.app_history_record ORDER BY record_ref').fetchall()==records
    assert h.db.execute("SELECT status,count(*) n FROM service.app_quota_usage GROUP BY status").fetchall()==[
        {'status':'completed','n':3}]


def test_locked_stamp_reads_revision_committed_while_waiting(local_endpoint):
    import psycopg
    import time
    from concurrent.futures import ThreadPoolExecutor
    h,_,_,_=local_endpoint
    row=h.db.execute('SELECT account_ref,revision FROM service.app_routine_portfolio').fetchone()
    with psycopg.connect(h.db.info.dsn) as writer, psycopg.connect(h.db.info.dsn) as reader:
        writer.execute("SELECT pg_advisory_xact_lock(hashtextextended('portfolio:'||%s,0))",(row['account_ref'],))
        with ThreadPoolExecutor(1) as pool:
            stamp=pool.submit(lambda:reader.execute(
                'SELECT revision FROM service.locked_review_portfolio_stamp(%s)',(row['account_ref'],)).fetchone())
            try:
                deadline=time.monotonic()+5
                while not h.db.execute("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory' AND NOT granted) AS waiting",
                                       (reader.info.backend_pid,)).fetchone()['waiting']:
                    assert time.monotonic()<deadline
                    time.sleep(.01)
                writer.execute('UPDATE service.app_routine_portfolio SET revision=revision+1 WHERE account_ref=%s',(row['account_ref'],))
                writer.commit()
            finally:
                writer.rollback()
            assert stamp.result(timeout=5)==(row['revision']+1,)
