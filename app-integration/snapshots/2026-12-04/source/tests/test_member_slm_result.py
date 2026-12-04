from test_kb_atomic_code_policy import local_endpoint,scoped_case,review,worker,public_vault,public_member,postgres17
from test_kb_member_completion import body
import base64,json,hashlib
from datetime import datetime,timezone,timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

@pytest.mark.usefixtures('postgres17')
def test_signed_member_explanation_preserves_original_and_replays_once(local_endpoint,monkeypatch):
    from skin_engine import app_owner_review_allowance as allowance
    from skin_engine.kb_preview import member_http,member_slm_result,member_rounds,member_afa
    from skin_engine.kb_preview.app_bridge import canonical,digest
    h,bridge,p,request=local_endpoint
    acct=h.db.execute('SELECT account_ref FROM service.app_history_consent').fetchone()['account_ref']
    now=datetime.now(timezone.utc)
    fmt=lambda dt:dt.strftime('%Y-%m-%dT%H:%M:%SZ')
    grant=dict(version=allowance.VERSION,enabled=True,grant_id='owner-ui-review-20261127-v1',
                account_sha256=hashlib.sha256(acct.encode()).hexdigest(),
                starts_at=fmt(now-timedelta(hours=1)),expires_at=fmt(now+timedelta(days=1)),max_units=30)
    from pathlib import Path
    from tools.p3_a04_migration import split_sql_statements
    for file in (Path(__file__).resolve().parents[1]/'db/app').glob('*owner*allowance*'):
        if 'reclose' not in file.name:
            for sql in split_sql_statements(file.read_text()):h.db.execute(sql)
    monkeypatch.setattr(allowance,'load',lambda name:grant)
    priv=Ed25519PrivateKey.generate()
    policy=dict(enabled=True, model='local-model', verification_key_hex=priv.public_key().public_bytes_raw().hex())
    original=member_http.load
    for mod in (member_http,member_slm_result):
        monkeypatch.setattr(mod,'load',lambda n:policy if n=='member_slm_worker' else original(n))
    monkeypatch.setattr(member_rounds,'_new_afa_version',lambda ctx:member_afa.CARE_ADAPTIVE_VERSION)
    p.update(command='start_afa',context={'population':'adult','goal':'review','discomfort':'unknown','concern':'unknown'})
    t=body(request('intake',p));op=t['operation_ref']
    for path,val in [(t['display']['questions'][0]['path'],'skipped'),('afa.stop','stop')]:
        t=body(request('intake',dict(command='answer',operation_ref=op,step=t['step'],path=path,value=val)))
        if not t['display']['questions']:break
    saved=body(request('intake',dict(command='finish',operation_ref=op,step=t['step'])))
    q=dict(command='read',operation_ref=op)
    assert 'model_guidance' not in body(request('read',q))['result']
    packet=body(request('read',dict(command='slm_request',operation_ref=op)))['request']
    result=dict(schema=member_slm_result.SCHEMA,operation_ref=op,request_sha256=digest(packet),model=policy['model'],mode=packet['mode'],text='응답하지 않은 항목은 다음 점검에서 확인할 수 있어요.')
    cmd=dict(command='save_slm_result',operation_ref=op,result=result,signature=base64.b64encode(priv.sign(canonical(result).encode())).decode())
    altered={**cmd,'result':{**result,'text':'다른 내용'}}
    assert request('intake',altered)['statusCode']!=200
    assert body(request('intake',cmd))=={'status':'explanation_saved'}
    assert body(request('intake',cmd))=={'status':'explanation_saved'}
    assert body(request('read',q))['result']['model_guidance']==result['text']
    assert body(request('read',dict(command='slm_request',operation_ref=op))) == {'status':'explanation_saved'}
    assert 'model_guidance' not in saved['result']
    grant['account_sha256']='0'*64
    assert request('intake',cmd)['statusCode']!=200 and 'model_guidance' not in body(request('read',q))['result']
