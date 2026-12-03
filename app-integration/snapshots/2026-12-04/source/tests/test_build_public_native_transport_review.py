from copy import deepcopy
import hashlib,json
import pytest
from tools.build_public_native_transport_review import prepare
from skin_engine.config_loader import load

@pytest.fixture
def binding():
    return dict(api_id='abcdefghij',api_stage='$default',origin='https://abcdefghij.execute-api.ap-northeast-2.amazonaws.com',
        auth_version_arn='arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-synthetic-auth:2',
        server_source_manifest_sha256='a'*64,binding_receipt_sha256='b'*64,route_contract_version=load('app_public_auth_routes_review')['version'])

def test_native_review_has_exact_source26_routes_bounds_and_canonical_sha(binding):
    old=deepcopy(binding);r=prepare(binding);assert binding==old and r['SDK_calls']==r['actual_HTTP_calls']==0
    assert r['registered'] is r['live_binding_verified'] is False
    wire=r['review'];assert hashlib.sha256(r['review_utf8'].encode()).hexdigest()==r['review_sha256']
    assert json.loads(r['review_utf8'])==wire
    assert {(p['method'],p['path']) for p in wire['routes']}=={(p['method'],p['path']) for p in load('app_public_auth_routes_review')['routes']}
    for part in ('state','worker','frequency'):
        p=load('app_public_loop_'+part+'_http_review')
        for path in (v['path'] for v in p['routes'].values()):
            for route in (v for v in wire['routes'] if v['path']==path):
                assert (route['maximum_request_bytes'],route['maximum_response_bytes'])==(p['max_request_bytes'],p['max_response_bytes'])
    assert load('app_public_client_transport_review')['live_binding'] is None

@pytest.mark.parametrize('change',['test','alias','stage','origin','unbound','wrong_type','unknown'])
def test_nonpublic_or_unbound_native_target_rejected(binding,change):
    if change=='test':binding['api_id']='j9xwsogwph';binding['origin']='https://j9xwsogwph.execute-api.ap-northeast-2.amazonaws.com'
    elif change=='alias':binding['auth_version_arn']=binding['auth_version_arn'].rsplit(':',1)[0]+':$LATEST'
    elif change=='stage':binding['api_stage']='test'
    elif change=='origin':binding['origin']='https://elsewhere.example'
    elif change=='unbound':binding['binding_receipt_sha256']=None
    elif change=='wrong_type':binding['api_id']=1234567890
    else:binding['unknown']='extra'
    with pytest.raises(ValueError):prepare(binding)

def test_mirror_compiler_adds_only_three_member_routes_when_enabled(binding,monkeypatch):
    import tools.build_public_native_transport_review as compiler
    binding['route_contract_version']=load('kb_choice_member_candidate')['version']
    assert not any('/mirror/' in r['path'] for r in prepare(binding)['review']['routes'])
    original=compiler.load
    mirror={**original('app_mirror_connection'),'runtime_enabled':True}
    monkeypatch.setattr(compiler,'load',lambda key:mirror if key=='app_mirror_connection' else original(key))
    rows=[r for r in prepare(binding)['review']['routes'] if '/mirror/' in r['path']]
    assert {(r['method'],r['path']) for r in rows}=={('POST','/api/v1/app/mirror/approval'),('GET','/api/v1/app/mirror/devices'),('POST','/api/v1/app/mirror/revoke')}
    assert all(r['maximum_request_bytes']==2048 and r['maximum_response_bytes']==65536 for r in rows)
