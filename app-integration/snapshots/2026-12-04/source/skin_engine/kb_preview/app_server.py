"""Explicit loopback app API. Start separately from legacy preview server."""
import argparse,json,secrets
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from .app_store import DevelopmentStore,Conflict,Unauthorized

def make_server(port=62009,directory=None,agent_transport=None,dialogue_enabled=False,*,choice_only=None,catalog_package=None,question_selector=None,afa_enabled=False,frontend_port=62010):
    bridge=None
    if catalog_package:
        from .release_catalog import ReleaseCatalogBridge
        from ..member_catalog import connect
        bridge=connect(ReleaseCatalogBridge(catalog_package))
    if choice_only is None:
        choice_only = agent_transport is None and not dialogue_enabled
    editorial = None
    if choice_only and agent_transport is None:
        from skin_engine.dev_kb_editorial import ReviewedCopy
        from .app_bridge import AppBridge
        bridge = bridge or AppBridge()
        try:
            editorial = ReviewedCopy(bridge)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            import warnings
            warnings.warn(f'Using canonical KB copy: editorial snapshot unavailable ({type(exc).__name__})')
    default_name='kb-release-catalog-development' if catalog_package else 'kb-app-development'
    store=DevelopmentStore(directory or Path(__file__).resolve().parents[2]/'build'/default_name,agent_transport=agent_transport,dialogue_enabled=dialogue_enabled,choice_only=choice_only,bridge=bridge,question_selector=question_selector,editorial=editorial,afa_enabled=afa_enabled)
    csrf=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,code,data):
            raw=json.dumps(data,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def trusted(self):
            return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')
        def do_GET(self):
            if not self.trusted():return self.reply(403,{'error':'Loopback required'})
            if self.path=='/api/kb-app/bootstrap':return self.reply(200,{'csrf':csrf,'production_enabled':False,'actual_llm_enabled':getattr(store.agent_transport,'mode',None)=='local_llm','external_llm_enabled':False,'offline_luna_copy':editorial is not None})
            if self.path=='/api/kb-app/catalog':
                try:store.owner(self.headers.get('X-Dev-Session'))
                except Unauthorized:return self.reply(401,{'error':'Development session required'})
                topics = [
                    {'id': key, 'role': judge.role, 'label': judge.config['label']}
                    for key, judge in store.afa_topics.items()
                ] if afa_enabled else []
                products = list(store.bridge.engine.catalog.values())
                if catalog_package:
                    products = [{key: row[key] for key in ('id','name','brand','category','source','evidence_status')}
                                for row in products]
                return self.reply(200,{'csrf':csrf,'choice_only':choice_only,'afa_enabled':afa_enabled,'whole_afa_enabled':afa_enabled,'afa_topics':topics,'release_catalog':bool(catalog_package),'products':products,'onboarding_scenarios':[],'feedback_categories':[]})
            return self.reply(404,{'error':'Unknown route'})
        def do_POST(self):
            if not self.trusted() or self.headers.get('X-KB-Token')!=csrf:return self.reply(403,{'error':'Local token required'})
            if self.headers.get('Origin') not in (None,f'http://127.0.0.1:{frontend_port}',f'http://localhost:{frontend_port}'):return self.reply(403,{'error':'Local app origin required'})
            try:
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=2_000_000:raise ValueError('Size limit')
                data=json.loads(self.rfile.read(n));action=self.path.removeprefix('/api/kb-app/')
                if not self.path.startswith('/api/kb-app/'):raise ValueError('Unknown route')
                if action=='login':return self.reply(200,store.login(data['account']))
                return self.reply(200,store.call(self.headers.get('X-Dev-Session'),action,data))
            except Unauthorized as e:return self.reply(401,{'error':str(e)})
            except Conflict as e:return self.reply(409,{'error':str(e)})
            except json.JSONDecodeError:return self.reply(400,{'error':'요청 형식을 확인해 주세요.'})
            except (ValueError,KeyError,TypeError,StopIteration) as e:return self.reply(400,{'error':str(e)})
            except (OSError, RuntimeError):return self.reply(503,{'error':'저장 또는 판단 처리에 실패했어요. 점검을 다시 열어 주세요.', 'retryable':True})
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.store=store;return server

def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=62009);p.add_argument('--directory');p.add_argument('--local-qwen',action='store_true');p.add_argument('--model-path');p.add_argument('--qwen-actions',action='store_true');p.add_argument('--qwen-adapter');p.add_argument('--qwen-night-budget',action='store_true');p.add_argument('--dialogue',action='store_true');p.add_argument('--choice-only',action='store_true');p.add_argument('--catalog-package');p.add_argument('--gguf-server',help='Pinned local llama-server for finite choices')
    p.add_argument('--afa', action='store_true', help='Enable the scoped development routine reviews')
    p.add_argument('--frontend-port',type=int,default=62010)
    a=p.parse_args()
    if a.gguf_server and not (a.local_qwen and a.choice_only and a.model_path):
        p.error('--gguf-server requires --local-qwen --choice-only and --model-path')
    if a.choice_only and (a.dialogue or a.qwen_actions or a.qwen_adapter or a.qwen_night_budget):p.error('--choice-only uses the base model and finite answer selection')
    if (a.qwen_adapter or a.qwen_night_budget) and not (a.qwen_actions or a.dialogue):p.error('Adapter/experiment budget requires --qwen-actions')
    if a.qwen_actions and not a.local_qwen:p.error('--qwen-actions requires --local-qwen')
    with ExitStack() as stack:
        transport=None
        if a.gguf_server:
            from .gguf_choice import LocalGgufChoice
            transport=LocalGgufChoice(a.gguf_server,a.model_path)
        elif a.local_qwen:
            from .local_qwen import LocalQwenTransport
            if a.choice_only:
                from .qwen_dialogue_transport import DialogueQwenTransport
                transport=DialogueQwenTransport(a.model_path)
            elif a.dialogue:
                from .qwen_dialogue_transport import DialogueQwenTransport
                from .qwen_dialogue_experiment import Budget
                budget=Budget();stack.enter_context(budget.workload())
                transport=DialogueQwenTransport(a.model_path,adapter_path=a.qwen_adapter,budget=budget)
            elif a.qwen_actions:
                from .qwen_action_transport import ActionQwenTransport
                budget=None
                if a.qwen_night_budget:
                    from .qwen_night import ROOT,BUILD
                    from .qwen_budget import Budget
                    budget=Budget(ROOT/'budget.json',BUILD)
                    stack.enter_context(budget.workload())
                transport=ActionQwenTransport(a.model_path,adapter_path=a.qwen_adapter,budget=budget)
            else:transport=LocalQwenTransport(a.model_path)
        server=make_server(a.port,a.directory,transport,a.dialogue,choice_only=(a.choice_only or (not a.local_qwen and not a.dialogue)),catalog_package=a.catalog_package,afa_enabled=a.afa,frontend_port=a.frontend_port);print(f'Poppy development app API http://127.0.0.1:{server.server_port}; model={getattr(transport,"mode","code_policy")}',flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()
if __name__=='__main__':main()
