import json
import threading
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest
from tools.poppy_browser_login import login,page,profile,exchange,PROFILE
from test_poppy_cloud import Transport,Response

def candidate():
    return {**json.loads(PROFILE.read_text()),'enabled':True,'notice_profile':{
        'schema_version':'1.1.0-app-protection','age_gate':'over_or_equal_14','age_label':'합성 시험: 만 14세 이상',
        'notices':[{'key':k,'version':'synthetic-v1','title':k,'summary':'합성 고지','url':'https://miraylab.com/privacy/'}
                   for k in ('service_terms','general_personal_information','sensitive_information')]}}

def test_shipped_login_is_disabled():
    with pytest.raises(ValueError,match='not activated'):profile()

def test_browser_page_has_no_app_bearer_storage_or_automatic_consent():
    html=page(candidate()).decode()
    assert 'localStorage' not in html and 'session_token' not in html
    assert "box.type='checkbox'" in html and 'box.checked=true' not in html
    assert 'history.replaceState' in html and 'X-Poppy-Login' in html
    assert 'client_secret' not in html

def test_exchange_uses_existing_notice_gate_then_separate_cli_route():
    transport=Transport(Response({'session_token':'p'*43}),Response({'session_token':'a'*43,'expires_at':'2099-01-01T00:00:00Z'}))
    p=candidate();body={'id_token':'synthetic.jwt.value','authorization_code':'synthetic-code','accepted':True}
    result=exchange('https://api.example.test',p,body,opener=transport)
    assert result['session_token']=='a'*43
    assert len(transport.calls)==2
    first,second=[x[0] for x in transport.calls]
    assert first.full_url.endswith('/auth/protection-session') and first.get_header('Authorization') is None
    assert json.loads(first.data)['accepted_notices']=={x['key']:x['version'] for x in p['notice_profile']['notices']}
    assert second.full_url.endswith('/auth/cli/google') and second.get_header('Authorization')=='Bearer '+'p'*43
    assert json.loads(second.data)=={k:body[k] for k in ('id_token','authorization_code')}

def test_live_loopback_rejects_other_origin_wrong_state_and_accepts_once(tmp_path):
    p=candidate();file=tmp_path/'profile.json';file.write_text(json.dumps(p))
    writes=[];exchanges=[];errors=[];threads=[]
    def exchange_fn(origin,config,body):
        exchanges.append(body);return {'session_token':'a'*43,'expires_at':'2099-01-01T00:00:00Z'}
    def browser(url):
        state=urlsplit(url).fragment
        def run():
            try:
                for origin,nonce,status in [('https://attacker.test',state,403),(p['browser_origin'],'wrong',403),(p['browser_origin'],state,200)]:
                    req=Request(p['browser_origin']+'/complete',method='POST',data=json.dumps({'id_token':'synthetic.jwt.value','authorization_code':'synthetic-code','accepted':True}).encode(),
                                headers={'Content-Type':'application/json','Origin':origin,'X-Poppy-Login':nonce})
                    try:
                        with urlopen(req,timeout=5) as response:actual=response.status
                    except HTTPError as error:
                        actual=error.code;error.close()
                    assert actual==status
            except BaseException as error:errors.append(error)
        thread=threading.Thread(target=run);threads.append(thread);thread.start();return True
    assert login('https://api.example.test',profile_path=file,save_session=writes.append,
                 open_browser=browser,exchange_fn=exchange_fn)['logged_in'] is True
    for thread in threads:thread.join(timeout=10)
    assert not errors and len(exchanges)==len(writes)==1
