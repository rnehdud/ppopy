"""Browser Google login without iOS. Local callback is not an AWS substitute.

The fixed loopback origin must be registered for the existing Google web client.
Provider secrets stay on AWS; the local process forwards one-use credentials to
the separately deployed CLI login route and stores only the app session in the
OS vault. This module ships disabled until an exact deployment profile exists.
"""
import hmac
import json
import os
import secrets
import socket
import time
import webbrowser
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError,URLError
from urllib.parse import urlsplit

from tools.poppy_cloud import Client,NoRedirect,parse_json,ApiError
from tools.poppy_credentials import validate_session_receipt

PROFILE=Path(__file__).resolve().parents[1]/'skin_engine/config/poppy_browser_login.json'


def deployment_origin(origin,p):
    base=Client(origin,'x'*43).base
    if p.get('api_origin') is not None and p['api_origin']!=base:
        raise ApiError(None,'login_profile_api_origin_mismatch_no_browser_or_api_request')
    return base


class LoginHTTPServer(HTTPServer):
    """Never share the OAuth callback port with another local application."""
    allow_reuse_address=False
    allow_reuse_port=False

    def server_bind(self):
        if os.name=='nt':
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


def callback_address(origin):
    """Only an explicit IPv4 loopback origin on an unprivileged port is allowed.

    The selected origin must also be registered in Google OAuth; changing this
    local address does not register or approve a Google redirect origin.
    """
    try:
        parsed=urlsplit(origin)
        port=parsed.port
        if (parsed.scheme=='http' and parsed.hostname=='127.0.0.1'
                and type(port)is int and 1024<=port<=65535
                and origin==f'http://127.0.0.1:{port}'):
            return ('127.0.0.1',port)
    except (ValueError,TypeError,AttributeError):pass
    raise ValueError('Exact http://127.0.0.1:<registered-port> callback origin required')


def profile(path=PROFILE):
    p=parse_json(Path(path).read_bytes())
    if (not isinstance(p,dict) or p.get('version')!='poppy-cli-browser-login-v1'
            or p.get('enabled') is not True
            or p.get('login_path')!='/api/v1/app/auth/cli/google'
            or type(p.get('timeout_seconds')) is not int or not 60<=p['timeout_seconds']<=600):
        raise ValueError('PC browser login is not activated in this release.')
    callback_address(p.get('browser_origin'))
    import re
    if not re.fullmatch(r'[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com',p.get('google_client_id','')):
        raise ValueError('Invalid Google client')
    n=p.get('notice_profile')
    if (not isinstance(n,dict) or set(n)!={'schema_version','age_gate','age_label','notices'}
            or n['schema_version']!='1.1.0-app-protection' or not isinstance(n['age_label'],str)
            or n['age_gate'] not in ('over_or_equal_14','over_or_equal_19')
            or not isinstance(n['notices'],list) or len(n['notices'])!=3 or not all(isinstance(x,dict) for x in n['notices'])
            or {x.get('key') for x in n['notices']}!={'service_terms','general_personal_information','sensitive_information'}):
        raise ValueError('Exact published notices required')
    for item in n['notices']:
        if (set(item)!={'key','version','title','summary','url'} or not all(isinstance(x,str) and x for x in item.values())
                or item['url'] not in ('https://miraylab.com/terms/','https://miraylab.com/privacy/')):
            raise ValueError('Exact first-party notices required')
    return p


def page(p):
    # Only public config enters HTML. State, provider tokens and app bearer are
    # never embedded in the page source, query string, console or browser store.
    config=json.dumps({'client':p['google_client_id'],'notices':p['notice_profile']['notices'],
                       'age':p['notice_profile']['age_label']},ensure_ascii=False).replace('<','\\u003c')
    return ('''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>뽀피 PC 로그인</title><style>body{font:17px system-ui;max-width:560px;margin:40px auto;padding:20px;color:#17294a}button{font:inherit;padding:14px;background:#2463eb;color:white;border:0;border-radius:8px}label{display:block;margin:20px 0}input{margin-right:10px}small{display:block;line-height:1.6}button:disabled{opacity:.5}p{line-height:1.6}</style>
<h1>뽀피 PC 로그인</h1><p>앱에서 사용하던 Google 계정으로 로그인해 주세요. 이 PC에서 본인의 제품·문진·루틴을 조회하고 변경할 수 있어요.</p>
<div id="notices"></div><button id="continue">동의하고 Google 로그인</button><div id="google"></div>
<button id="grant" hidden>같은 계정으로 PC 연결 완료</button><p id="status" role="status"></p>
<script>const config='''+config+''';
const state=location.hash.slice(1);history.replaceState(null,"",location.pathname);
const text=(id,s)=>document.getElementById(id).textContent=s;let idToken=null,used=false;
const notices=document.getElementById('notices');
function check(label,summary,url){const row=document.createElement('label'),box=document.createElement('input');box.type='checkbox';box.required=true;row.append(box,document.createTextNode(label));if(summary){const small=document.createElement('small');small.textContent=summary;row.append(small);}if(url){const a=document.createElement('a');a.textContent='내용 보기';a.href=url;a.target='_blank';a.rel='noopener noreferrer';row.append(a);}notices.append(row);}
check(config.age);for(const n of config.notices)check(n.title+' (필수)',n.summary,n.url);
document.getElementById('continue').onclick=()=>{if(![...notices.querySelectorAll('input')].every(x=>x.checked)){text('status','각 항목을 읽고 직접 선택해 주세요.');return;}if(!/^[A-Za-z0-9_-]{43}$/.test(state)||!window.google){text('status','CLI에서 로그인을 다시 시작해 주세요.');return;}
google.accounts.id.initialize({client_id:config.client,callback:r=>{idToken=r.credential;document.getElementById('grant').hidden=false;text('status','Google 계정을 확인했어요. 같은 계정으로 PC 연결을 완료해 주세요.');},auto_select:false});
google.accounts.id.renderButton(document.getElementById('google'),{theme:'outline',size:'large'});document.getElementById('continue').hidden=true;};
document.getElementById('grant').onclick=()=>{if(used||!idToken)return;const button=document.getElementById('grant');button.disabled=true;
google.accounts.oauth2.initCodeClient({client_id:config.client,scope:'openid email profile',include_granted_scopes:false,ux_mode:'popup',
callback:async r=>{if(!r.code){button.disabled=false;text('status','연결을 완료하지 못했어요.');return;}used=true;try{const resp=await fetch('/complete',{method:'POST',headers:{'Content-Type':'application/json','X-Poppy-Login':state},body:JSON.stringify({id_token:idToken,authorization_code:r.code,accepted:true}),redirect:'error',cache:'no-store',credentials:'omit'});idToken=null;if(!resp.ok)throw Error();text('status','로그인했어요. 이 창을 닫고 CLI로 돌아가 주세요.');}catch{ idToken=null;text('status','로그인 결과를 확인하지 못했어요. CLI에서 새 로그인을 시작해 주세요.');}},error_callback:()=>{button.disabled=false;text('status','로그인을 취소했어요.');}}).requestCode();};
</script><script src="https://accounts.google.com/gsi/client" async defer></script></html>''').encode()


def exchange(origin,p,payload,*,opener=None):
    base=deployment_origin(origin,p)
    http=opener or build_opener(ProxyHandler({}),NoRedirect())
    def post(path,body,token=None):
        headers={'Content-Type':'application/json','Accept':'application/json','Cache-Control':'no-store'}
        if token:headers['Authorization']='Bearer '+token
        req=Request(base+path,method='POST',headers=headers,data=json.dumps(body).encode())
        try:
            with http.open(req,timeout=30) as response:return Client._read(response)
        except HTTPError as exc:
            exc.close()
            raise ApiError(None,'login_failed_or_unconfirmed_start_new_login') from None
        except (URLError,TimeoutError,OSError):
            raise ApiError(None,'login_failed_or_unconfirmed_start_new_login') from None
    n=p['notice_profile']
    protected=post('/api/v1/app/auth/protection-session',{
        'schema_version':n['schema_version'],'age_gate':n['age_gate'],
        'accepted_notices':{x['key']:x['version'] for x in n['notices']}})
    if not isinstance(protected,dict):raise ValueError('Invalid protection response')
    token=protected.get('session_token')
    Client(base,token)  # Validate before sending provider credentials.
    return post(p['login_path'],{k:payload[k] for k in ('id_token','authorization_code')},token)


def revoke_new_session(origin,token):
    return Client(origin,token).call('logout')


def store_login_session(origin,receipt,save_session,revoke_session=revoke_new_session):
    """Revoke only the just-issued app session after an OS vault write fails.

    A failed OS write may already have committed. Never blindly clear the vault:
    another CLI process may have saved a replacement session. Never replay an
    uncertain revocation or repeat Google code exchange.
    """
    receipt=validate_session_receipt(receipt)
    issued_token=receipt['session_token']
    try:save_session(receipt)
    except Exception:
        revoked=False
        try:revoked=revoke_session(origin,issued_token)=={'revoked':True}
        except Exception:pass
        code=('login_storage_failed_new_session_revoked_local_vault_unconfirmed' if revoked
              else 'login_storage_failed_new_session_revocation_unconfirmed')
        raise ApiError(None,code) from None


def login(origin,*,profile_path=PROFILE,save_session,open_browser=webbrowser.open,exchange_fn=exchange,
          revoke_session=revoke_new_session):
    p=profile(profile_path);deployment_origin(origin,p)
    address=callback_address(p['browser_origin'])
    authority=f'{address[0]}:{address[1]}'
    state=secrets.token_urlsafe(32);deadline=time.monotonic()+p['timeout_seconds']
    result={'attempted':False,'complete':False,'failure':None}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def setup(self):super().setup();self.connection.settimeout(5)
        def respond(self,status,body,kind='text/plain; charset=utf-8'):
            self.send_response(status)
            for key,value in {'Content-Type':kind,'Content-Length':str(len(body)),'Cache-Control':'no-store',
                'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
                'Cross-Origin-Opener-Policy':'same-origin-allow-popups',
                'Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline' https://accounts.google.com/gsi/client; style-src 'unsafe-inline' https://accounts.google.com/gsi/style; frame-src https://accounts.google.com; connect-src 'self' https://accounts.google.com; img-src https://*.googleusercontent.com https://accounts.google.com; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"}.items():self.send_header(key,value)
            try:self.end_headers();self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):pass
        def do_GET(self):
            if self.path!='/' or self.headers.get_all('Host')!=[authority]:
                self.respond(404,b'Not found');return
            self.respond(200,page(p),'text/html; charset=utf-8')
        def do_POST(self):
            if (self.path!='/complete' or self.headers.get_all('Host')!=[authority]
                or self.headers.get_all('Origin')!=[p['browser_origin']]
                or self.headers.get_all('Content-Type')!=['application/json']
                or len(self.headers.get_all('X-Poppy-Login',[]))!=1
                or not hmac.compare_digest(self.headers.get('X-Poppy-Login',''),state)
                or result['attempted'] or time.monotonic()>=deadline):
                self.respond(403,b'Forbidden');return
            try:
                lengths=self.headers.get_all('Content-Length',[])
                if len(lengths)!=1 or self.headers.get('Transfer-Encoding'):raise ValueError()
                length=int(lengths[0])
                if not 1<=length<=9216:raise ValueError()
                payload=parse_json(self.rfile.read(length))
                if (not isinstance(payload,dict) or set(payload)!={'id_token','authorization_code','accepted'}
                    or payload['accepted'] is not True or not all(isinstance(payload[k],str) and payload[k] for k in ('id_token','authorization_code'))):raise ValueError()
                result['attempted']=True
                receipt=exchange_fn(origin,p,payload)
                store_login_session(origin,receipt,save_session,revoke_session)
                result['complete']=True
                self.respond(200,b'OK')
            except Exception as error:
                if isinstance(error,ApiError):result['failure']=error.code
                self.respond(400,b'Login failed or unconfirmed; start a new login.')
    try:
        callback_server=LoginHTTPServer(address,Handler)
    except OSError:
        raise ApiError(None,f'PC login callback unavailable at {authority}. '
                         'Close the application using that port and retry. '
                         'No browser was opened and no API request was sent.') from None
    with callback_server as server:
        server.timeout=1
        if not open_browser(p['browser_origin']+'/#'+state):raise ValueError('Open browser failed')
        while not result['attempted'] and time.monotonic()<deadline:server.handle_request()
    if not result['complete']:
        if result['failure']:raise ApiError(None,result['failure']) from None
        raise ValueError('Login did not complete; start again')
    return {'logged_in':True,'credential_storage':'os_vault'}
