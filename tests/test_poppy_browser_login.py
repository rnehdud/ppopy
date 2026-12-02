import json
import threading
import socket
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest
from tools.poppy_browser_login import login,page,profile,exchange,store_login_session,revoke_new_session,PROFILE
from tools.poppy_cloud import ApiError
from test_poppy_cloud import Transport,Response


@pytest.fixture
def isolated_callback(monkeypatch):
    """Use a free transport port, retaining the exact approved Host/Origin checks."""
    import tools.poppy_browser_login as module
    real_server=module.LoginHTTPServer
    real_urlopen=urlopen
    assigned={}
    def server(address,handler):
        instance=real_server(('127.0.0.1',0),handler)
        assigned['port']=instance.server_address[1]
        return instance
    def local_request(request,**kwargs):
        authority=urlsplit(request.full_url).netloc
        assert authority in ('127.0.0.1:8765','127.0.0.1:8767')
        headers=dict(request.header_items())
        headers['Host']=authority
        translated=Request('http://127.0.0.1:'+str(assigned['port'])+urlsplit(request.full_url).path,
                           data=request.data,headers=headers,method=request.method)
        return real_urlopen(translated,**kwargs)
    monkeypatch.setattr(module,'LoginHTTPServer',server)
    monkeypatch.setattr(__import__(__name__,fromlist=['urlopen']),'urlopen',local_request)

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

@pytest.mark.parametrize('port',[8765,8767])
def test_live_loopback_rejects_other_origin_wrong_state_and_accepts_once(tmp_path,isolated_callback,port):
    p={**candidate(),'browser_origin':f'http://127.0.0.1:{port}'}
    file=tmp_path/'profile.json';file.write_text(json.dumps(p))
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


@pytest.mark.parametrize('outcome',['ack','timeout','bad_reply'])
def test_vault_write_failure_revokes_only_new_session_once_without_leaking(outcome):
    receipt={'session_token':'a'*43,'expires_at':'2099-01-01T00:00:00Z'}
    saves=[];revocations=[]
    def save(value):
        saves.append(value)
        raise RuntimeError('private OS vault diagnostic '+receipt['session_token'])
    def revoke(origin,token):
        revocations.append((origin,token))
        if outcome=='timeout':raise TimeoutError('private server diagnostic')
        return {'revoked':True} if outcome=='ack' else {'revoked':False}
    with pytest.raises(ApiError) as raised:
        store_login_session('https://api.example.test',receipt,save,revoke)
    assert len(saves)==len(revocations)==1
    assert revocations==[('https://api.example.test',receipt['session_token'])]
    assert ('new_session_revoked_' if outcome=='ack' else 'revocation_unconfirmed') in str(raised.value)
    assert receipt['session_token'] not in str(raised.value) and 'private' not in str(raised.value)


def test_successful_vault_save_does_not_revoke_or_modify_receipt():
    receipt={'session_token':'a'*43,'expires_at':'2099-01-01T00:00:00Z'};saves=[]
    def forbidden(*args):raise AssertionError('Should not revoke a saved login')
    store_login_session('https://api.example.test',receipt,saves.append,forbidden)
    assert saves==[receipt]


def test_malformed_login_receipt_never_reaches_storage_or_cleanup():
    calls=[]
    with pytest.raises(ValueError):store_login_session('https://api.example.test',{'session_token':'a'*43},calls.append,lambda *args:calls.append(args))
    assert calls==[]


def test_cleanup_uses_existing_server_logout_once(monkeypatch):
    import tools.poppy_cloud as module
    transport=Transport(Response({'revoked':True}))
    monkeypatch.setattr(module,'build_opener',lambda *args:transport)
    assert revoke_new_session('https://api.example.test','a'*43)=={'revoked':True}
    assert len(transport.calls)==1
    request=transport.calls[0][0]
    assert request.method=='DELETE' and request.full_url=='https://api.example.test/api/v1/app/auth/session'


@pytest.mark.parametrize('confirmed',[True,False])
def test_loopback_does_not_report_login_success_after_vault_failure(tmp_path,confirmed,isolated_callback):
    p=candidate();file=tmp_path/'profile.json';file.write_text(json.dumps(p));threads=[];errors=[];calls=[]
    def browser(url):
        def send():
            req=Request(p['browser_origin']+'/complete',method='POST',
                data=json.dumps({'id_token':'synthetic.jwt','authorization_code':'synthetic-code','accepted':True}).encode(),
                headers={'Content-Type':'application/json','Origin':p['browser_origin'],'X-Poppy-Login':urlsplit(url).fragment})
            try:
                with urlopen(req,timeout=5):errors.append('Unexpected login success')
            except HTTPError as error:
                if error.code!=400:errors.append(error.code)
                error.close()
            except Exception as error:errors.append(type(error).__name__)
        thread=threading.Thread(target=send);threads.append(thread);thread.start();return True
    def exchange_fn(*args):
        calls.append('exchange');return {'session_token':'a'*43,'expires_at':'2099-01-01T00:00:00Z'}
    def save(*args):raise OSError('secret OS diagnostic')
    def revoke(*args):
        calls.append('revoke')
        if not confirmed:raise TimeoutError('secret network diagnostic')
        return {'revoked':True}
    with pytest.raises(ApiError,match='new_session_revoked_' if confirmed else 'revocation_unconfirmed'):
        login('https://api.example.test',profile_path=file,save_session=save,open_browser=browser,exchange_fn=exchange_fn,revoke_session=revoke)
    for thread in threads:thread.join(timeout=10)
    assert not errors and calls==['exchange','revoke']


def test_occupied_callback_fails_before_browser_or_exchange(monkeypatch,tmp_path):
    import tools.poppy_browser_login as module
    file=tmp_path/'profile.json';file.write_text(json.dumps(candidate()))
    calls=[]
    def occupied(*args):raise OSError('private system diagnostic')
    monkeypatch.setattr(module,'LoginHTTPServer',occupied)
    with pytest.raises(ValueError,match='No browser was opened and no API request was sent') as caught:
        login('https://api.example.test',profile_path=file,save_session=lambda *args:calls.append('save'),
              open_browser=lambda *args:calls.append('browser'),exchange_fn=lambda *args:calls.append('exchange'))
    assert calls==[] and 'private system diagnostic' not in str(caught.value)


def test_callback_server_rejects_second_listener():
    from http.server import BaseHTTPRequestHandler
    from tools.poppy_browser_login import LoginHTTPServer
    with LoginHTTPServer(('127.0.0.1',0),BaseHTTPRequestHandler) as first:
        with pytest.raises(OSError):
            with LoginHTTPServer(first.server_address,BaseHTTPRequestHandler):pass
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
            assert first.socket.getsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE)==1


@pytest.mark.parametrize('origin',[
    'http://0.0.0.0:8767','http://localhost:8767','https://127.0.0.1:8767',
    'http://127.0.0.1:80','http://127.0.0.1:65536','http://127.0.0.1:8767/',
    'http://127.0.0.1:8767?x=1','http://user@127.0.0.1:8767',
    'http://127.0.0.1:8767#fragment','http://127.0.0.1:8767\\@example.test',None,
])
def test_callback_rejects_non_exact_loopback_origins(origin):
    from tools.poppy_browser_login import callback_address
    with pytest.raises(ValueError):callback_address(origin)


def test_alternate_callback_binds_selected_port_and_preserves_origin(tmp_path):
    import tools.poppy_browser_login as module
    from http.server import BaseHTTPRequestHandler
    with module.LoginHTTPServer(('127.0.0.1',0),BaseHTTPRequestHandler) as reserved:
        port=reserved.server_address[1]
    p={**candidate(),'browser_origin':f'http://127.0.0.1:{port}'}
    file=tmp_path/'profile.json';file.write_text(json.dumps(p))
    calls=[]
    # Browser must execute concurrently with the callback's request loop.
    def async_browser(url):
        assert url.startswith(p['browser_origin']+'/#')
        def request():
            req=Request(p['browser_origin']+'/complete',method='POST',
                data=json.dumps({'id_token':'synthetic.jwt','authorization_code':'synthetic-code','accepted':True}).encode(),
                headers={'Content-Type':'application/json','Origin':p['browser_origin'],
                         'X-Poppy-Login':urlsplit(url).fragment})
            try:
                with urlopen(req,timeout=3) as response:calls.append(response.status)
            except Exception as error:calls.append(type(error).__name__)
        worker=threading.Thread(target=request);threads.append(worker);worker.start();return True
    threads=[]
    assert login('https://api.example.test',profile_path=file,open_browser=async_browser,
        exchange_fn=lambda *args:{'session_token':'a'*43,'expires_at':'2099-01-01T00:00:00Z'},
        save_session=lambda *args:None)['logged_in'] is True
    for worker in threads:worker.join(timeout=5)
    assert calls==[200]


def test_cli_displays_safe_port_conflict_diagnostic(monkeypatch,tmp_path,capsys):
    from types import SimpleNamespace
    import tools.poppy_browser_login as module
    import tools.poppy_credentials as credentials
    from tools.poppy_cloud import main
    file=tmp_path/'profile.json';file.write_text(json.dumps(candidate()))
    calls=[]
    monkeypatch.setattr(credentials,'SessionVault',lambda origin:SimpleNamespace(save=lambda receipt:calls.append('save')))
    def occupied(*args):raise OSError('private system diagnostic')
    monkeypatch.setattr(module,'LoginHTTPServer',occupied)
    assert main(['--url','https://api.example.test','login','--profile',str(file)])==1
    output=capsys.readouterr()
    assert '127.0.0.1:8765' in output.err
    assert 'No browser was opened and no API request was sent' in output.err
    assert 'private system diagnostic' not in output.err and not output.out and calls==[]


def test_deployment_profile_rejects_other_api_before_browser_or_exchange(tmp_path):
    p={**candidate(),'api_origin':'https://api.example.test'}
    file=tmp_path/'profile.json';file.write_text(json.dumps(p));calls=[]
    with pytest.raises(ApiError,match='login_profile_api_origin_mismatch'):
        login('https://other.example.test',profile_path=file,
              save_session=lambda *a:calls.append('save'),open_browser=lambda *a:calls.append('browser'),
              exchange_fn=lambda *a:calls.append('exchange'))
    transport=Transport()
    with pytest.raises(ApiError,match='login_profile_api_origin_mismatch'):
        exchange('https://other.example.test',p,{},opener=transport)
    assert calls==[] and transport.calls==[]
