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
    assert any(QUOTA_PROJECTION_SQL in s for s in sql)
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
        if QUOTA_PROJECTION_SQL in kw['sql']:
            rows=json.loads(result['formattedRecords'])
            for row in rows:
                if row['snapshot_kind']=='member':
                    value=json.loads(row['snapshot_row']);value['counts']='{"used":0,"pending":1}'
                    row['snapshot_row']=json.dumps(value);seen.append(True)
            result={**result,'formattedRecords':json.dumps(rows)}
        return result
    monkeypatch.setattr(h.rds,'execute_statement',changed)
    assert request('intake',p)['statusCode']!=200 and seen
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before
