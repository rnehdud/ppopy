"""Local kiosk display. Run once from the device launcher; users scan its QR."""
import argparse
import hmac
import json
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler,HTTPServer

from tools.poppy_mirror import MirrorHTTP,MirrorSession,profile,PROFILE,qr_svg

PAGE='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>뽀피 스마트미러</title><style>
:root{color-scheme:light;--ink:#13253b;--muted:#56677b;--blue:#0a5bd3;--line:#e3e9f0}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--ink);font:18px/1.6 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{width:min(100%,760px);margin:0 auto;padding:28px 24px 48px}header{display:flex;align-items:baseline;justify-content:space-between;gap:20px;border-bottom:1px solid var(--line);padding-bottom:12px;margin-bottom:28px}header strong{font-size:22px}time{color:var(--muted);font-variant-numeric:tabular-nums}h1{font-size:30px;line-height:1.4;margin:0 0 14px}h2{font-size:21px;margin:26px 0 8px}p{margin:10px 0}button{font:inherit;min-height:48px;padding:10px 16px;border:1px solid var(--line);border-radius:10px;background:#fff;color:var(--blue);cursor:pointer}button:focus-visible{outline:3px solid #6c9ef0;outline-offset:3px}button:disabled{opacity:.5;cursor:default}.primary{background:var(--blue);color:#fff;border-color:var(--blue)}#qr{display:block;width:min(100%,300px);height:auto;margin:22px auto;background:#fff}#number{font-size:32px;font-weight:750;letter-spacing:.15em;font-variant-numeric:tabular-nums;text-align:center}#expiry,.muted{color:var(--muted);font-size:16px}#saved{border-top:1px solid var(--line);margin-top:24px;padding-top:16px}#saved p{white-space:pre-wrap}#actions{display:flex;flex-wrap:wrap;gap:12px;margin-top:28px}#preview{background:#edf5fe;padding:12px;margin-bottom:24px;font-size:15px}#preview button{font-size:14px;margin:4px 6px 0 0}#notice{color:#875004}[hidden]{display:none!important}
@media(min-width:900px){main{padding-top:60px}h1{font-size:36px}body{font-size:22px}}
</style><main><header><strong>뽀피</strong><time id="clock"></time></header>
<aside id="preview" hidden>합성 미리보기 · 실제 계정 연결 없음<div><button data-preview="pairing">QR 화면</button><button data-preview="saved">저장 결과</button><button data-preview="expired">만료</button><button data-preview="error">연결 오류</button></div></aside>
<h1 id="title">미러를 준비하고 있어요</h1><p id="message" role="status"></p>
<section id="pairing" hidden><img id="qr" alt="뽀피 앱에서 스캔할 연결 QR"><p class="muted">앱에 표시된 번호와 같은지 확인해 주세요.</p><p id="number"></p><p id="expiry"></p></section>
<section id="saved" hidden><p id="saved-at" class="muted"></p><h2>저장한 루틴</h2><p id="routine"></p><h2>점검 결과</h2><p id="result"></p></section>
<p id="notice"></p><div id="actions"><button id="start" class="primary" hidden>새 연결 QR 표시</button><button id="disconnect" hidden>연결 해제</button></div></main>
<script>
const key=location.hash.slice(1);history.replaceState(null,'',location.pathname);
const by=id=>document.getElementById(id);let busy=false,validUntil=0,qrUntil=0,lastState='',polling=false;
function clearPrivate(){by('saved').hidden=true;by('routine').textContent='';by('result').textContent='';by('saved-at').textContent='';validUntil=0;}
function clearQR(){by('pairing').hidden=true;by('qr').removeAttribute('src');by('number').textContent='';qrUntil=0;}
function unavailable(){clearPrivate();clearQR();by('title').textContent='연결을 확인해 주세요';by('message').textContent='지금은 개인 내용을 표시할 수 없어요. 기기 프로그램과 인터넷 연결을 확인해 주세요.';by('start').hidden=true;by('disconnect').hidden=true;}
async function request(path,method='GET'){const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),4000);try{const response=await fetch(path,{method,signal:controller.signal,cache:'no-store',credentials:'omit',redirect:'error',headers:{'X-Poppy-Mirror':key,'Content-Type':'application/json'},...(method==='POST'?{body:'{}'}:{})});if(!response.ok)throw Error();return await response.json();}finally{clearTimeout(timer);}}
function render(v){clearPrivate();clearQR();by('notice').textContent='';by('preview').hidden=!v.synthetic_preview;
const messages={idle:['미러에 연결해 주세요','연결 QR을 표시한 뒤 뽀피 앱에서 스캔해 주세요.'],starting:['QR을 준비하고 있어요','잠시 기다려 주세요.'],pairing:['뽀피 앱으로 연결해 주세요','앱에서 QR을 스캔하고 이 미러에 표시할 내용을 승인해 주세요.'],connected:['최근 저장한 루틴 점검',''],checking:['연결을 확인하고 있어요','확인될 때까지 개인 내용을 숨겼어요.'],expired:['연결 시간이 지났어요','새 QR을 표시하고 앱에서 다시 연결해 주세요.'],denied:['연결을 승인하지 않았어요','다시 연결하려면 새 QR을 표시해 주세요.'],disconnected:['연결을 해제했어요','이 미러에는 개인 내용을 표시하지 않아요.'],connection_unconfirmed:['연결을 확인하지 못했어요','앱의 연결된 미러 목록을 확인하고, 필요하면 연결을 해제한 뒤 새 QR로 다시 연결해 주세요.'],disconnect_unconfirmed:['미러의 개인 내용을 숨겼어요','서버 연결 해제는 확인하지 못했어요. 앱의 연결된 미러 목록에서 해제해 주세요.']};
const message=messages[v.state];if(!message){unavailable();return;}by('title').textContent=message[0];by('message').textContent=message[1];
by('start').hidden=!['idle','expired','denied','disconnected','connection_unconfirmed','disconnect_unconfirmed'].includes(v.state);by('disconnect').hidden=!['pairing','connected','checking'].includes(v.state);
if(v.state==='pairing'){by('pairing').hidden=false;by('qr').src='data:image/svg+xml;base64,'+btoa(v.qr_svg);by('number').textContent=v.verification_number;qrUntil=performance.now()+v.expires_in*1000;}
if(v.display){if(v.display.status==='saved'){by('saved').hidden=false;by('routine').textContent=v.display.routine;by('result').textContent=v.display.result;by('saved-at').textContent=new Date(v.display.collected_at).toLocaleString('ko-KR')+' 저장';by('message').textContent='저장 당시의 내용이에요. 현재 루틴과 다를 수 있어요.';validUntil=performance.now()+v.display_valid_seconds*1000;}else by('message').textContent=v.display.status==='empty'?'앱에서 루틴 점검을 저장하면 여기에 표시돼요.':'저장한 점검의 요약을 표시할 수 없어요. 전체 내용은 앱에서 확인해 주세요.';}
lastState=v.state;}
async function action(path){if(busy)return;busy=true;clearPrivate();clearQR();document.querySelectorAll('button').forEach(b=>b.disabled=true);try{render(await request(path,'POST'));}catch{unavailable();}finally{busy=false;document.querySelectorAll('button').forEach(b=>b.disabled=false);}}
by('start').onclick=()=>action('/start');by('disconnect').onclick=()=>action('/disconnect');document.querySelectorAll('[data-preview]').forEach(b=>b.onclick=()=>action('/preview/'+b.dataset.preview));
async function poll(){if(document.hidden||busy||polling)return;polling=true;try{render(await request('/state'));}catch{unavailable();}finally{polling=false;}}
setInterval(()=>{by('clock').textContent=new Date().toLocaleTimeString('ko-KR',{hour:'2-digit',minute:'2-digit'});if(validUntil&&performance.now()>=validUntil)unavailable();if(qrUntil){const seconds=Math.max(0,Math.ceil((qrUntil-performance.now())/1000));by('expiry').textContent='연결 가능 시간 '+Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');if(!seconds){clearQR();by('title').textContent='QR 시간이 지났어요';}}},250);
if(/^[A-Za-z0-9_-]{43}$/.test(key)){poll();setInterval(poll,1000);}else unavailable();
document.addEventListener('visibilitychange',()=>{clearPrivate();clearQR();if(!document.hidden)poll();});
</script></html>'''


def handler(session,key,name,port):
    origin=f'http://127.0.0.1:{port}'
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def setup(self):super().setup();self.connection.settimeout(5)
        def send(self,status,body,kind='application/json'):
            self.send_response(status)
            for k,v in {'Content-Type':kind,'Content-Length':str(len(body)),'Cache-Control':'no-store','Referrer-Policy':'no-referrer',
                'X-Content-Type-Options':'nosniff','Cross-Origin-Opener-Policy':'same-origin',
                'Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"}.items():self.send_header(k,v)
            self.end_headers();self.wfile.write(body)
        def authorized(self):
            values=self.headers.get_all('X-Poppy-Mirror',[])
            return (self.headers.get_all('Host')==[f'127.0.0.1:{port}'] and len(values)==1
                and hmac.compare_digest(values[0],key) and self.headers.get_all('Origin',[]) in ([],[origin]))
        def do_GET(self):
            if self.path=='/' and self.headers.get_all('Host')==[f'127.0.0.1:{port}']:
                self.send(200,PAGE.encode(),'text/html; charset=utf-8')
            elif self.path=='/state' and self.authorized():self.send(200,json.dumps(session.view(),ensure_ascii=False).encode())
            else:self.send(403,b'{}')
        def do_POST(self):
            if (not self.authorized() or self.headers.get_all('Origin')!=[origin]
                    or self.headers.get_all('Content-Type')!=['application/json']
                    or self.headers.get_all('Content-Length')!=['2'] or self.headers.get('Transfer-Encoding')
                    or self.rfile.read(2)!=b'{}'):
                self.send(403,b'{}');return
            try:
                if self.path=='/start':session.start(name)
                elif self.path=='/disconnect':session.disconnect()
                elif self.path.startswith('/preview/') and isinstance(session,PreviewSession):session.select(self.path[len('/preview/'):])
                else:self.send(404,b'{}');return
                self.send(200,json.dumps(session.view(),ensure_ascii=False).encode())
            except (ValueError,OSError):self.send(200,json.dumps(session.view(),ensure_ascii=False).encode())
    return Handler


class PreviewSession:
    """Explicitly synthetic visual fixture, never constructs a network client."""
    def __init__(self):self.state='pairing';self.svg=qr_svg('ppopy://mirror/connect#code='+'A'*32)
    def select(self,state):
        if state not in ('pairing','saved','expired','error'):raise ValueError('Unknown preview')
        self.state=state
    def tick(self):pass
    def start(self,name):self.state='pairing'
    def disconnect(self):self.state='expired'
    def view(self):
        v={'synthetic_preview':True}
        if self.state=='pairing':return {**v,'state':'pairing','qr_svg':self.svg,'verification_number':'123456','expires_in':300}
        if self.state=='saved':return {**v,'state':'connected','display_valid_seconds':20,'display':{
            'version':'poppy-mirror-display-v1','status':'saved','collected_at':'2026-12-02T14:00:00Z',
            'routine':'합성 예시: 저녁에는 사용 중인 순한 세안제로 씻고 보습제를 발라 주세요.',
            'result':'합성 예시: 불편감이 있었던 제품은 사용을 멈추고 앱에서 다시 확인해 주세요.'}}
        return {**v,'state':'expired' if self.state=='expired' else 'connection_unconfirmed'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url');parser.add_argument('--name',default='뽀피 스마트미러')
    parser.add_argument('--profile',default=PROFILE);parser.add_argument('--synthetic-preview',action='store_true')
    args=parser.parse_args(argv)
    try:
        if args.synthetic_preview:
            if args.url:raise ValueError('Synthetic preview cannot contact a server')
            session=PreviewSession();port=8766
        else:
            if not args.url:raise ValueError('Explicit API origin required')
            p=profile(args.profile);port=p['loopback_port'];session=MirrorSession(MirrorHTTP(args.url,p),p)
        key=secrets.token_urlsafe(32)
        with HTTPServer(('127.0.0.1',port),handler(session,key,args.name,port)) as server:
            server.timeout=.5
            if not webbrowser.open(f'http://127.0.0.1:{port}/#'+key):raise ValueError('Display browser did not open')
            if not args.synthetic_preview:session.start(args.name)
            print('Poppy mirror display is running. Press Ctrl+C to stop. No credentials are printed.')
            try:
                while True:server.handle_request();session.tick()
            except KeyboardInterrupt:
                try:session.disconnect()
                except ValueError:print('Remote disconnect unconfirmed; check the app device list.',file=sys.stderr)
        return 0
    except (ValueError,OSError,ImportError):
        print('Mirror could not start. Check the reviewed profile, HTTPS origin, local port and QR dependency.',file=sys.stderr)
        return 1

if __name__=='__main__':raise SystemExit(main())
