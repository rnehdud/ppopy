"""Synthetic PG17 request profiling; no member payloads or credentials in report."""
from collections import Counter
import hashlib,json,time,os
from pathlib import Path
import pytest
from test_kb_member_population_scope import scoped_case,review,worker,public_vault,public_member
from poppy_postgres17 import postgres17
from test_kb_member_completion import body
from skin_engine.kb_preview import member_completion as completion,member_rounds as rounds

pytestmark=pytest.mark.usefixtures('postgres17')

@pytest.fixture
def profile_case(request,monkeypatch):
    if os.environ.get('PPOPY_PROFILE_AUTH26_TRANSACTIONS')=='1':
        from zipfile import ZipFile
        from skin_engine import app_public_data_api as api, miray_closed_loop_domain_test as domain
        archive=Path('build/member-afa-rc/sealed-auth26.zip')
        assert hashlib.sha256(archive.read_bytes()).hexdigest()=='4f735fdcaf2e8ca4d94ef836c097406c0a1b26490dbc9fde420494421f7e3675'
        with ZipFile(archive) as z:
            for module, cls in ((api,api._PublicDataApiTransport),(domain,domain._DomainLoopStore)):
                scope=dict(vars(module))
                exec(compile(z.read(module.__name__.replace('.','/')+'.py'),module.__file__,'exec'),scope)
                original=scope[cls.__name__]
                if module is api:
                    monkeypatch.setattr(cls,'_begin',original._begin)
                    monkeypatch.setattr(api.PublicRequestDataApi,'begin_read_only',original.begin_read_only)
                else:
                    monkeypatch.setattr(cls,'transaction',original.transaction)
    if os.environ.get('PPOPY_PROFILE_STRUCTURAL_BASELINE')=='1':
        from zipfile import ZipFile
        from skin_engine.kb_preview import member_http
        from skin_engine import app_public_data_api
        archive=Path('build/kb-routine-flow-20261112/final/source/closed-candidate.zip')
        assert hashlib.sha256(archive.read_bytes()).hexdigest()=='710aded4e952dadb58f1ffbe0ac4abc9c6e62ccb6c528ed483f7cefb8a8b174c'
        with ZipFile(archive) as z:
            for module in (completion,rounds,member_http):
                scope=dict(module.__dict__)
                exec(compile(z.read(module.__name__.replace('.','/')+'.py'),module.__file__,'exec'),scope)
                for name,value in scope.items():
                    if (getattr(value,'__globals__',None) is scope
                            or (isinstance(value,type) and value.__module__==module.__name__)):
                        monkeypatch.setattr(module,name,value)
            # Retain the exact adapter type/capabilities; only this template
            # function differs from the frozen source for this comparison.
            scope=dict(app_public_data_api.__dict__)
            exec(compile(z.read('skin_engine/app_public_data_api.py'),app_public_data_api.__file__,'exec'),scope)
            monkeypatch.setattr(app_public_data_api,'_loop_snapshot_templates',scope['_loop_snapshot_templates'])
    if os.environ.get('PPOPY_PROFILE_PREVIOUS_FLOW')=='1':
        from zipfile import ZipFile
        from skin_engine.kb_preview import member_http
        archive=Path('build/kb-structure-latency-20261112/final/source/closed-candidate.zip')
        assert hashlib.sha256(archive.read_bytes()).hexdigest()=='f92c382fda11611fc705225d563052ebcf1c9e5e8b21a122b936c194928a21c6'
        # Use the original functions and types, including old HTTP closures.
        # Everything else (products, policy, disposable DB, instrumentation)
        # remains the same for the paired experiment.
        with ZipFile(archive) as z:
            for module in (completion,rounds,member_http):
                scope=dict(module.__dict__)
                exec(compile(z.read(module.__name__.replace('.','/')+'.py'),module.__file__,'exec'),scope)
                for name,value in scope.items():
                    if (getattr(value,'__globals__',None) is scope
                            or (isinstance(value,type) and value.__module__==module.__name__)):
                        monkeypatch.setattr(module,name,value)
    legacy=os.environ.get('PPOPY_PROFILE_BASELINE_HTTP')
    if legacy:
        import skin_engine.kb_preview.member_http as module
        scope=dict(module.__dict__)
        exec(compile(Path(legacy).read_bytes(),module.__file__,'exec'),scope)
        for name in ('compose_kb_member_routes','KbMemberCandidateDispatcher'):
            monkeypatch.setattr(module,name,scope[name])
    return request.getfixturevalue('scoped_case')

def test_synthetic_request_profile(profile_case):
    h,bridge,model,_,p,start=profile_case
    p['context']['population']='adult'
    policy=os.environ.get('PPOPY_PROFILE_POLICY','mock')
    assert policy in ('mock','code_policy','afa')
    if policy in ('code_policy','afa'):
        from skin_engine.kb_preview.dialogue import CodePolicyChoice
        model=CodePolicyChoice()
    if policy=='afa':
        p.update(command='start_afa')
        p['context'].update(discomfort='current',concern='recent_breakout')
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.member_http import compose_kb_member_routes,KbMemberCandidateDispatcher
    runtime=issue(h.environment)
    app=KbMemberCandidateDispatcher(context=runtime,routes={**handlers(lambda *_:None),
        **compose_kb_member_routes(context=runtime,client_factory=lambda name:h.kms if name=='kms' else h.rds,bridge=bridge,model=model)})
    def request(channel,payload):
        e=event('POST','/api/v1/app/kb/'+channel,json.dumps({'version':'poppy-kb-member-v1',**payload}))
        e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
        if payload.get('command') == 'overview' and os.environ.get('PPOPY_PROFILE_PENDING_SAVES') == '1':
            e['headers']['accept'] = 'application/json; active=pending-saves'
        return app.dispatch(e)
    reports=[]
    def measure(name,fn):
        offset=len(h.rds.calls);kms_offset=len(h.kms.calls);t=time.perf_counter();reply=fn();calls=h.rds.calls[offset:]
        elapsed=time.perf_counter()-t
        value=body(reply)
        display=value.get('display',value.get('result'))
        queries=Counter(kw['sql'] for method,kw in calls if method=='execute')
        top=[{'sql_sha256':hashlib.sha256(q.encode()).hexdigest(),'template':q.splitlines()[0][:140],'calls':n} for q,n in queries.most_common(8)]
        reports.append({'name':name,'local_seconds':round(elapsed,4),'rds_calls':len(calls),
            'kms_calls':len(h.kms.calls)-kms_offset,
            'display_sha256':hashlib.sha256(json.dumps(display,sort_keys=True,separators=(',',':')).encode()).hexdigest() if display else None,
            'methods':dict(Counter(n for n,_ in calls)),'top_sql':top})
        return value
    measure('draft',lambda:request('read',{'command':'draft'}))
    measure('active',lambda:request('read',{'command':'active'}))
    supports_overview=not os.environ.get('PPOPY_PROFILE_BASELINE_HTTP') or os.environ.get('PPOPY_PROFILE_BASELINE_SUPPORTS_OVERVIEW')=='true'
    if supports_overview:
        measure('overview',lambda:request('read',{'command':'overview'}))
    turn=measure('start',lambda:request('intake',p))
    if supports_overview:
        measure('overview_active',lambda:request('read',{'command':'overview'}))
    resumed=measure('resume',lambda:request('read',dict(command='session',operation_ref=turn['operation_ref'])))
    assert resumed['step']==turn['step'] and resumed['display']==turn['display']
    if policy=='afa':
        focus=('breakout_focus','mismatch') if turn['display']['policy'] in ('member-whole-afa-v3', 'member-whole-afa-v4', 'member-whole-afa-v5', 'member-whole-afa-v6', 'member-whole-afa-v7') else ('change','frequency')
        for path,value in [('safety','ordinary'),focus]:
            assert turn['display']['questions'][0]['path']==path
            turn=measure('answer_'+path,lambda:request('intake',dict(command='answer',
                operation_ref=turn['operation_ref'],step=turn['step'],path=path,value=value)))
    elif turn['display']['questions']:
        q=turn['display']['questions'][0]
        turn=measure('answer',lambda:request('intake',dict(command='answer',operation_ref=turn['operation_ref'],step=turn['step'],path=q['path'],value='skipped')))
    saved=measure('save',lambda:request('intake',dict(command='finish',operation_ref=turn['operation_ref'],step=turn['step'])))
    assert saved['status']=='completed'
    history=measure('history',lambda:request('read',dict(command='list')))
    assert any(r['operation_ref']==turn['operation_ref'] for r in history['records'])
    measure('reopen',lambda:request('read',dict(command='read',operation_ref=turn['operation_ref'])))
    target=Path(os.environ.get('PPOPY_PROFILE_OUTPUT_DIR','build/ppopy_kb_latency_20261111'));target.mkdir(parents=True,exist_ok=True)
    kind=os.environ.get('PPOPY_PROFILE_KIND','candidate')
    assert kind in ('baseline','candidate')
    suffix={'mock':'','code_policy':'-code-policy','afa':'-afa'}[policy]
    (target/(kind+suffix+'-synthetic-pg17.json')).write_text(json.dumps({'data_kind':'synthetic','actual_AWS_timings':False,'scope':'full authenticated HTTP dispatch','choice_mode':policy,'requests':reports},ensure_ascii=False,indent=2)+'\n')
