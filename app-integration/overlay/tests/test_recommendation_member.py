from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from skin_engine.kb_preview import member_rounds as rounds, member_completion
from skin_engine.kb_preview import recommendation_explanations as explain
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
from skin_engine.app_quota_operation import _issue_server_quota_operation_context
from test_recommendation_plan import candidate
import json
import pytest


def test_real_member_plan_round(round_case):
    h, invoke, payload, model = round_case
    raw=invoke(rounds.start,dict(payload,command='start_afa',context={'goal':'review','concern':'friction','discomfort':'none'}))
    assert raw['statusCode']==200, [repr(e) for e in h.errors]
    first=body(raw)
    assert 'recommendation_plan' in first['display']


@pytest.mark.parametrize('fault',['none','timeout','cancel','basis_change'])
@pytest.mark.parametrize('contract',['v1','v2','v3'])
def test_R02_R20_R24_real_claim_publish_save_recovery(round_case,tmp_path,monkeypatch,fault,contract):
    h,_,p,_=round_case
    b=ReleaseCatalogBridge(tmp_path/'held.zip')
    monkeypatch.setitem(explain.policy(),'generation_enabled',True)
    from skin_engine.config_loader import load
    monkeypatch.setitem(load('afa_context'), 'new_reviews_enabled', contract == 'v3')
    class Provider:
        calls=0
        identity={'model':'mock','revision':'test','adapter':None}
        def __call__(self,request):
            self.calls+=1
            if fault=='timeout':raise TimeoutError('synthetic')
            if fault=='cancel':
                assert h.work(inspect=lambda w,a:rounds.cancel(w,a,operation))['statusCode']==200
            if fault=='basis_change':b.engine.legacy.sources['synthetic-withdrawal']={'status':'withdrawn'}
            if contract in ('v2','v3'):
                from skin_engine.kb_preview.recommendation_slots import receipt
                return receipt(request,json.dumps({'items':[{'slot':s,'text':'확인된 사용에 한정한 설명입니다.'} for s in request.slots]}))
            return candidate(request)
    provider=Provider()
    if contract=='v2':provider.contract='poppy-explanation-slots-v2'
    if contract=='v3':provider.identity={**provider.identity,'contract':'poppy-explanation-context-v3'}
    model=explain.ExplanationChoice(provider)
    def invoke(fn,payload):return h.work(inspect=lambda w,a:fn(w,b,model,a,payload))
    first=body(invoke(rounds.start,dict(p,command='start_afa',context={'goal':'review','concern':'friction','discomfort':'none'})))
    operation=_issue_server_quota_operation_context(first['operation_ref'],'routine_review')
    turn=first
    for _ in range(30):
        if not turn['display']['questions']:break
        q=turn['display']['questions'][0]
        value=next(v for v in ('strong','ordinary','none','unknown','skipped') if v in q['options'])
        raw=invoke(rounds.answer,dict(command='answer',operation_ref=operation.operation_ref,step=turn['step'],path=q['path'],value=value))
        if raw['statusCode']==200 and body(raw).get('display',{}).get('questions'):
            assert provider.calls==0
        if fault=='basis_change' and provider.calls:
            assert raw['statusCode']!=200
            b.engine.legacy.sources.pop('synthetic-withdrawal')
            pending=body(h.work(read=True,inspect=lambda w,a:rounds.state(w,b,a,operation)))
            assert pending['status']=='selection_pending'
            restored=body(h.work(inspect=lambda w,a:rounds.recover_selection(w,b,a,operation,pending['pending_step'])))
            assert provider.calls==1 and restored['display']['explanation_trace']['calls']==0
            return
        if fault=='cancel' and provider.calls:
            assert raw['statusCode']!=200
            state=body(h.work(read=True,inspect=lambda w,a:rounds.state(w,b,a,operation)))
            assert state['status']=='cancelled'
            return
        assert raw['statusCode']==200,[repr(e) for e in h.errors]
        turn=body(raw)
    assert provider.calls==1
    saved=body(h.work(inspect=lambda w,a:rounds.finish(w,b,a,dict(operation_ref=operation.operation_ref,step=turn['step']))))
    assert saved['result']==turn['display']
    restored=body(h.work(read=True,inspect=lambda w,a:member_completion.read(w,**a,operation=operation)))
    assert restored==saved and provider.calls==1
    assert all(x['status']=='TEMPLATE' for x in saved['result']['recommendation_view']['explanations'])


def test_R28_http_client_cannot_supply_plan_or_policy(round_case,tmp_path):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.member_http import KbMemberCandidateDispatcher,compose_kb_member_routes
    h,_,p,model=round_case
    context=issue(h.environment)
    routes=handlers(lambda *_:None)
    routes.update(compose_kb_member_routes(context=context,client_factory=lambda n:h.kms if n=='kms' else h.rds,
        bridge=ReleaseCatalogBridge(tmp_path/'held.zip'),model=model))
    app=KbMemberCandidateDispatcher(context=context,routes=routes)
    for key in ['recommendation_plan','generation_enabled','model','recommendation_contract']:
        e=event('POST','/api/v1/app/kb/intake',json.dumps(dict(version='poppy-kb-member-v1',**p,**{key:True})))
        e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
        assert app.dispatch(e)['statusCode']==400
