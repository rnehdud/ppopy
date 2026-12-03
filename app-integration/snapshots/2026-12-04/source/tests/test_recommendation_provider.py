"""Real HTTP transport against a local synthetic endpoint, no external calls."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread
import json
import pytest
from skin_engine.kb_preview.recommendation_explanations import OpenAICompatibleExplanation,ProviderFailure,validate_request,ExplanationContractError,policy


@pytest.mark.parametrize('mode',['ok','redirect','truncated','oversize'])
def test_bounded_provider_transport(mode):
    received=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            if mode=='redirect':
                self.send_response(302);self.send_header('Location','/must-not-follow');self.end_headers();return
            data=json.dumps({'choices':[{'finish_reason':'length' if mode=='truncated' else 'stop',
                'message':{'content':'synthetic-response'}}]}).encode()
            if mode=='oversize':data=b'x'*65537
            self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        provider=OpenAICompatibleExplanation(endpoint=f'http://127.0.0.1:{server.server_port}/v1/chat/completions',model='synthetic',api_key='',revision='test')
        request={'contract':policy()['contract'],'prompt_version':policy()['prompt_version'],'plan_id':'synthetic','plan_revision':'v1','units':[]}
        if mode=='ok':assert provider(request)=='synthetic-response'
        else:
            with pytest.raises(ProviderFailure):provider(request)
        assert len(received)==1 and received[0]['stream'] is False
        assert received[0]['messages'][0]['role']=='system'
    finally:server.shutdown();server.server_close();thread.join()


def test_R29_old_global_solution_hold_contract_is_not_reinterpreted():
    with pytest.raises(ExplanationContractError):validate_request({'mode':'hold','confirmed_observations':{},'rag_chunks':[]})
