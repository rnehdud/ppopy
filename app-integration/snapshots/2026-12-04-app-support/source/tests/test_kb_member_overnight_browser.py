"""Member React component -> actual member HTTP dispatch -> disposable PostgreSQL."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread,Lock
from pathlib import Path
import subprocess,os,json,time
from test_kb_member_rounds import round_case,review,worker,public_member,public_vault


def test_member_context_correct_save_reopen_browser(round_case,tmp_path):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.member_http import KbMemberCandidateDispatcher,compose_kb_member_routes
    from skin_engine.kb_preview.release_catalog import SignupScopedReleaseBridge
    from skin_engine.app_public_member_composition import compose_public_member_routes
    from tools.p3_a04_migration import split_sql_statements
    h,_,_,model=round_case
    for sql in split_sql_statements(Path('db/app/0082_routine_weekly_plan_dev.sql').read_text()):h.db.execute(sql)
    context=issue(h.environment)
    routes=handlers(lambda *_:(_ for _ in ()).throw(AssertionError('unexpected path')))
    routes.update(compose_kb_member_routes(context=context,client_factory=lambda n:h.kms if n=='kms' else h.rds,
        bridge=SignupScopedReleaseBridge(tmp_path/'held.zip'),model=model))
    routes.update(compose_public_member_routes(context=context,client_factory=lambda _:h.rds))
    app=KbMemberCandidateDispatcher(context=context,routes=routes)
    build=Path('build/member-overnight-browser');build.mkdir(parents=True,exist_ok=True)
    command=['frontend/node_modules/.bin/esbuild','tools/review_tests/member_overnight_entry.tsx','--bundle','--jsx=automatic',
        '--outfile=build/member-overnight-browser/app.js','--loader:.png=dataurl','--loader:.svg=dataurl',
        '--define:import.meta.env={"VITE_MEMBER_ROUTINE_AFA":"1"}']
    built=subprocess.run(command,env={**os.environ,'NODE_PATH':str(Path('frontend/node_modules').resolve())},capture_output=True,text=True)
    assert built.returncode==0,built.stderr
    lock=Lock();requests=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_GET(self):
            if self.path=='/api/v1/app/portfolio':return self.portfolio()
            if self.path in ('/','/review'):data=b'<html lang="ko"><meta charset="utf-8"><link rel="stylesheet" href="/app.css"><div id="root"></div><script src="/app.js"></script></html>';kind='text/html'
            elif self.path in ('/app.js','/app.css'):data=(build/self.path[1:]).read_bytes();kind='text/javascript' if self.path.endswith('.js') else 'text/css'
            else:self.send_response(404);self.end_headers();return
            self.send_response(200);self.send_header('Content-Type',kind);self.end_headers();self.wfile.write(data)
        def do_PUT(self):
            if self.path!='/api/v1/app/portfolio':
                self.send_response(404);self.end_headers();return
            self.portfolio()
        def portfolio(self):
            with lock:
                raw=self.rfile.read(int(self.headers.get('Content-Length','0'))).decode() if self.command=='PUT' else None
                e=event(self.command,self.path,raw)
                e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN,'accept':'application/json; portfolio=1.3.0'}
                result=app.dispatch(e)
                self.send_response(result['statusCode']);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(result['body'].encode())
        def do_POST(self):
            with lock:
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                e=event('POST',self.path,json.dumps(dict(version='poppy-kb-member-v1',**payload)))
                e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
                started=time.perf_counter();count=len(h.rds.calls);result=app.dispatch(e)
                requests.append(dict(command=payload['command'],status=result['statusCode'],milliseconds=round((time.perf_counter()-started)*1000,3),sdk_calls=len(h.rds.calls)-count))
                self.send_response(result['statusCode']);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(result['body'].encode())
    server=ThreadingHTTPServer(('127.0.0.1',int(os.environ.get('MEMBER_PREVIEW_PORT','0'))),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        result=subprocess.run(['node','tools/review_tests/member_overnight_browser.cjs'],env={**os.environ,'MEMBER_BROWSER_URL':f'http://127.0.0.1:{server.server_port}'},capture_output=True,text=True,timeout=75)
        (build/'result.log').write_text(result.stdout+result.stderr)
        (build/'proof.json').write_text(json.dumps(dict(requests=requests,model_calls=model.calls,production=False),indent=2))
        assert result.returncode==0,result.stdout+result.stderr
        assert all(r['status']==200 for r in requests)
        assert model.calls==0
        assert [r['command'] for r in requests]==['draft','active','start_afa','answer','answer','answer','answer','answer','finish','list_summaries','read']
        hold=int(os.environ.get('MEMBER_PREVIEW_HOLD_SECONDS','0'))
        assert 0<=hold<=43200
        if hold:
            print(f'SYNTHETIC_MEMBER_PREVIEW http://127.0.0.1:{server.server_port}/',flush=True)
            time.sleep(hold)
    finally:server.shutdown();server.server_close();thread.join(3)
