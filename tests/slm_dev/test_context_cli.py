"""Real loopback CLI/API round trip; explicitly fake model, no cloud/GPU."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[2]


def test_context_cli_login_demo_and_raw_export(tmp_path):
    received=[]
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            raw=json.dumps({'choices':[{'message':{'content':'모의 HTTP 응답이에요. 실제 모델 추론이 아니에요.'}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    model=ThreadingHTTPServer(('127.0.0.1',0),Model)
    thread=threading.Thread(target=model.serve_forever,daemon=True)
    thread.start()
    with socket.socket() as candidate:
        candidate.bind(('127.0.0.1',0))
        port=candidate.getsockname()[1]
    env={**os.environ,'PPOPY_SLM_BASE_URL':f'http://127.0.0.1:{model.server_port}/v1',
         'PPOPY_SLM_MODEL':'MOCK-NOT-QWEN','PPOPY_CONTEXT_TEST_PASSWORD':secrets.token_urlsafe(24),
         'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'}
    base=f'http://127.0.0.1:{port}'
    session=tmp_path/'session.json'
    log=(tmp_path/'api.log').open('wb')
    process=None
    def cli(*args):
        result=subprocess.run([sys.executable,'-m','tools.slm_dev','--url',base,
            '--session-file',str(session),*args],cwd=ROOT,env=env,capture_output=True,
            encoding='utf-8',timeout=60)
        assert result.returncode==0,result.stderr
        assert env['PPOPY_CONTEXT_TEST_PASSWORD'] not in result.stdout+result.stderr
        return result.stdout
    try:
        process=subprocess.Popen([sys.executable,'-m','tools.slm_user_context_server','--port',str(port),
            '--directory',str(tmp_path/'database')],cwd=ROOT,env=env,stdout=log,stderr=log,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        for _ in range(100):
            if process.poll() is not None:
                raise AssertionError((tmp_path/'api.log').read_text(encoding='utf-8'))
            try:
                with urlopen(base+'/health',timeout=.2) as response:
                    assert not json.load(response)['real_member_db_connected']
                break
            except OSError:
                time.sleep(.1)
        else:
            raise AssertionError('Temporary local context API did not become ready')
        cli('register','dev-context-cli','--password-env','PPOPY_CONTEXT_TEST_PASSWORD')
        assert 'token' not in json.loads(cli('login','dev-context-cli','--password-env','PPOPY_CONTEXT_TEST_PASSWORD'))
        cli('demo','--request-key','context-demo')
        raw=json.loads(cli('context'))
        assert received and raw['history_injected_into_slm']
        call=raw['turns'][-1]['slm_calls'][0]
        wire=json.loads(received[-1]['messages'][1]['content'])
        assert call['user_context_projection']['model_input']==wire
        for field in ['mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs']:
            assert wire[field]==call['request'][field]
        exported=tmp_path/'export.json'
        cli('--output',str(exported),'export')
        assert json.loads(exported.read_text(encoding='utf-8'))['reviews'][0]['id']==raw['id']
        n=len(received)
        cli('context')
        assert len(received)==n
        cli('logout')
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        log.close()
        model.shutdown()
        model.server_close()
        thread.join(timeout=5)
