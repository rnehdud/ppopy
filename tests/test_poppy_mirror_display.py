import json
import threading
from http.server import HTTPServer,BaseHTTPRequestHandler
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from tools.poppy_mirror_display import handler,PAGE

class Session:
    def __init__(self):self.starts=0;self.disconnects=0
    def view(self):return {'state':'idle'}
    def start(self,name):self.starts+=1
    def disconnect(self):self.disconnects+=1

def test_display_requires_local_capability_and_same_origin_for_actions():
    session=Session();key='k'*43
    server=HTTPServer(('127.0.0.1',0),BaseHTTPRequestHandler);port=server.server_address[1]
    server.RequestHandlerClass=handler(session,key,'합성 미러',port)
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    origin=f'http://127.0.0.1:{port}'
    def request(path,headers=None,method='GET',body=None):
        req=Request(origin+path,method=method,headers=headers or {},data=body)
        try:
            with urlopen(req,timeout=3) as response:return response.status,response.read(),response.headers
        except HTTPError as error:
            with error:return error.code,error.read(),error.headers
    try:
        assert request('/state')[0]==403
        assert request('/state',{'X-Poppy-Mirror':'wrong'})[0]==403
        assert request('/state',{'X-Poppy-Mirror':key,'Origin':'https://attacker.test'})[0]==403
        code,body,headers=request('/state',{'X-Poppy-Mirror':key})
        assert code==200 and json.loads(body)=={'state':'idle'}
        assert headers['Cache-Control']=='no-store' and "frame-ancestors 'none'" in headers['Content-Security-Policy']
        for supplied in ({'X-Poppy-Mirror':key,'Content-Type':'application/json'},
                         {'X-Poppy-Mirror':key,'Content-Type':'application/json','Origin':'https://attacker.test'}):
            assert request('/start',supplied,'POST',b'{}')[0]==403
        correct={'X-Poppy-Mirror':key,'Content-Type':'application/json','Origin':origin}
        assert request('/start',correct,'POST',b'{}')[0]==200
        assert request('/disconnect',correct,'POST',b'{}')[0]==200
        assert session.starts==session.disconnects==1
        assert request('/preview/saved',correct,'POST',b'{}')[0]==404
    finally:server.shutdown();server.server_close();worker.join(timeout=3)

def test_page_has_independent_freshness_and_no_credential_storage():
    assert 'localStorage' not in PAGE and 'sessionStorage' not in PAGE
    assert 'session_token' not in PAGE and 'access_token' not in PAGE and 'device_code' not in PAGE
    assert 'performance.now()>=validUntil' in PAGE
    assert 'document.hidden||busy||polling' in PAGE
    assert 'history.replaceState' in PAGE
