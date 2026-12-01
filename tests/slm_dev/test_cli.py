"""CLI through a real loopback server, persistent restart and local mock model HTTP."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]


def test_cli_workflow_with_restart_and_openai_http(tmp_path):
    calls = []

    class ModelHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            body = json.dumps({'choices':[{'message':{'content':'확인된 정보 범위에서만 안내합니다.'}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    model = ThreadingHTTPServer(('127.0.0.1', 0), ModelHandler)
    thread = threading.Thread(target=model.serve_forever, daemon=True)
    thread.start()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    env = {k:v for k,v in os.environ.items() if not k.startswith(('PPOPY_SLM_', 'PPOPY_AFA_'))}
    env['PPOPY_DEV_TEST_PASSWORD'] = secrets.token_urlsafe(24)
    env['PPOPY_SLM_BASE_URL'] = f'http://127.0.0.1:{model.server_port}/v1'
    env['PPOPY_SLM_MODEL'] = 'local-test-double-not-qwen'
    session = tmp_path / 'client/session.json'
    directory = tmp_path / 'server'

    def serve():
        process = subprocess.Popen([sys.executable, '-m', 'tools.slm_dev_server', '--port', str(port),
                                    '--directory', str(directory)], cwd=ROOT, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(100):
            if process.poll() is not None:
                raise AssertionError(process.stderr.read().decode())
            try:
                with urlopen(base + '/health', timeout=0.2) as response:
                    assert json.load(response)['real_member_db_connected'] is False
                return process
            except OSError:
                time.sleep(0.1)
        process.terminate()
        process.wait(timeout=10)
        raise AssertionError('server did not become ready')

    def cli(*args, file=session, expected=0):
        result = subprocess.run([sys.executable, '-m', 'tools.slm_dev', '--url', base,
                                 '--session-file', str(file), *args], cwd=ROOT, env=env,
                                text=True, capture_output=True, timeout=60)
        assert result.returncode == expected, result.stderr
        assert env['PPOPY_DEV_TEST_PASSWORD'] not in result.stdout + result.stderr
        return result

    process = None
    try:
        process = serve()
        cli('register', 'dev-cli', '--password-env', 'PPOPY_DEV_TEST_PASSWORD')
        credentials = cli('login', 'dev-cli', '--password-env', 'PPOPY_DEV_TEST_PASSWORD')
        assert 'token' not in json.loads(credentials.stdout)
        assert session.stat().st_mode & 0o777 == 0o600
        final = json.loads(cli('demo', '--request-key', 'cli-demo').stdout)
        assert final['response']['status'] in ('held','completed')
        assert len(calls) == 1
        assert calls[0]['model'] == 'local-test-double-not-qwen'
        assert json.loads(cli('demo', '--request-key', 'cli-demo').stdout) == final
        assert len(calls) == 1
        assert len(json.loads(cli('history').stdout)['reviews']) == 1
        context = json.loads(cli('context').stdout)
        assert context['turns'][-1]['slm_calls'][0]['response_before_guardrail']['provider'] == 'openai_compat'
        assert context['questionnaire_history']
        target = tmp_path / 'export.json'
        cli('--output', str(target), 'export')
        assert json.loads(target.read_text())['reviews'] == [context]
        cli('--output', str(target), 'export', expected=1)
        other = tmp_path / 'other/session.json'
        cli('register','dev-other','--password-env','PPOPY_DEV_TEST_PASSWORD',file=other)
        cli('login','dev-other','--password-env','PPOPY_DEV_TEST_PASSWORD',file=other)
        assert json.loads(cli('history',file=other).stdout)['reviews'] == []
        cli('context','--review',final['id'],file=other,expected=1)
        process.terminate()
        process.wait(timeout=10)
        process = serve()
        assert json.loads(cli('context').stdout) == context
        assert len(calls) == 1
        cli('logout')
        cli('history',expected=1)
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        model.shutdown()
        model.server_close()
        thread.join(timeout=5)


def test_cli_forwards_only_app_weather_context(tmp_path, monkeypatch):
    from tools.slm_dev import Client, main
    context=tmp_path/'app-context.json'
    context.write_text(json.dumps({'weather_region':'busan'}))
    calls=[]
    def call(self,method,route,body=None,**kwargs):
        calls.append((route,body))
        return {'id':'synthetic-weather-review'}
    monkeypatch.setattr(Client,'call',call)
    assert main(['--session-file',str(tmp_path/'session.json'),'start','--app-context',str(context)])==0
    assert calls[0][1]['weather_region']=='busan'
    context.write_text(json.dumps({'weather_region':'busan','latitude':35.18}))
    assert main(['--session-file',str(tmp_path/'session.json'),'start','--app-context',str(context)])==1
    assert len(calls)==1
