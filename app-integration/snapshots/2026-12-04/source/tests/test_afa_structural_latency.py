"""Structural I/O reductions retain exact delivery, revocation and rollback."""
import json
from types import SimpleNamespace
import pytest
from test_kb_atomic_code_policy import local_endpoint,scoped_case,postgres17
from test_kb_member_population_scope import review,worker,public_vault,public_member
from test_kb_member_completion import body


def test_static_resources_are_version_bound_and_never_cache_authority(monkeypatch):
    from skin_engine import app_product_discovery_entry as entry,app_public_package_cache as package
    policy={'deployment':{'source_manifest_sha256':'a'*64}}
    calls=[];checks=[];paused=[False]
    def check():
        checks.append(1)
        if paused[0]:raise PermissionError('paused')
    runtime=SimpleNamespace(check=check,_environment={},_function_arn='version:39')
    monkeypatch.setattr(entry,'_RESOURCES',None)
    monkeypatch.setattr(package,'_immutable_lambda_package',lambda *_:True)
    monkeypatch.setattr('skin_engine.config_loader.load',lambda _:policy)
    def build():
        calls.append(1)
        return object()
    monkeypatch.setattr(entry,'_load_resources',build)
    original=entry._package_resources(runtime)
    assert entry._package_resources(runtime) is original and len(calls)==1
    assert len(checks)==3
    paused[0]=True
    with pytest.raises(PermissionError):entry._package_resources(runtime)
    paused[0]=False
    policy['deployment']['source_manifest_sha256']='b'*64
    assert entry._package_resources(runtime) is not original and len(calls)==2
    monkeypatch.setattr(package,'_immutable_lambda_package',lambda *_:False)
    assert entry._package_resources(runtime) is not entry._package_resources(runtime)
    assert len(calls)==4


@pytest.mark.usefixtures('postgres17')
def test_read_uses_one_record_transaction_and_rejects_post_commit_expiry(local_endpoint,monkeypatch):
    h,_,p,request=local_endpoint
    turn=body(request('intake',p))
    original=h.rds.commit_transaction;commits=[]
    def expire(**kwargs):
        result=original(**kwargs)
        if 'loop_read' in kwargs['secretArn']:
            commits.append(1)
            h.db.execute("UPDATE service.participant_session SET expires_at=clock_timestamp()-interval '1 second'")
        return result
    with monkeypatch.context() as patch:
        patch.setattr(h.rds,'commit_transaction',expire)
        response=request('read',dict(command='session',operation_ref=turn['operation_ref']))
    assert commits==[1]
    assert response['statusCode']!=200 and 'display' not in response['body']


@pytest.mark.usefixtures('postgres17')
def test_delivery_failure_rolls_back_answer_before_commit(local_endpoint,monkeypatch):
    from skin_engine.kb_preview import member_http
    h,_,p,request=local_endpoint
    turn=body(request('intake',p));q=turn['display']['questions'][0]
    payload=dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped')
    before=h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    def reject(_):raise ValueError('synthetic delivery encoding failure')
    with monkeypatch.context() as patch:
        patch.setattr(member_http,'response_view',reject)
        assert request('intake',payload)['statusCode']!=200
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before
    assert body(request('read',dict(command='session',operation_ref=turn['operation_ref'])))==turn
    assert body(request('intake',payload))['step']==turn['step']+1


@pytest.mark.usefixtures('postgres17')
@pytest.mark.parametrize('fault',['notices','expired','binding'])
def test_original_reservation_guard_rechecks_authority_after_draft(local_endpoint,monkeypatch,fault):
    from skin_engine.kb_preview.member_completion import _ReviewQuota
    h,_,p,request=local_endpoint
    reserve=_ReviewQuota.reserve;called=[]
    def changed(self,**kwargs):
        called.append(1)
        if fault=='notices':
            h.db.execute("UPDATE service.participant_session SET accepted_notice_versions=accepted_notice_versions||'{\"service_terms\":\"ended\"}'::jsonb")
        elif fault=='expired':
            h.db.execute("UPDATE service.participant_session SET expires_at=clock_timestamp()-interval '1 second'")
        else:
            # A mismatched server binding cannot redirect the reservation.
            kwargs['account_ref']='sha256:'+'f'*64
        return reserve(self,**kwargs)
    monkeypatch.setattr(_ReviewQuota,'reserve',changed)
    assert request('intake',p)['statusCode']!=200
    assert called==[1]
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n']==0
