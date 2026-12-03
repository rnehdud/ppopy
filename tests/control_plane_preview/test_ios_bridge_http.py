from fastapi.testclient import TestClient
from tools.control_plane_preview import create_app
from beauty_agent.control_plane import ControlPlaneV3


def test_ios_bridge_is_additive_and_does_not_accept_plan_as_model_input():
    hub=ControlPlaneV3()
    client=TestClient(create_app(hub))
    data={'request_id':'ios-http','context_as_of':'2026-12-03T09:00:00+09:00',
          'field_context':{'schema':'synthetic-v1','portfolio_revision':1,'facts':{},
             'routine':[{'row_id':'r1','product_id':'unverified-ios-product','schedule':'morning','site':'face'}],
             'judgment':{'status':'COMPLETE'},'recommendation':{'secret':'NEVER_FORWARD'}}}
    response=client.post('/preview/ios-bridge/turn',json=data)
    assert response.status_code==200,response.text
    body=response.json()
    assert body['status'] in {'held','awaiting_user'}
    assert body['saved'] is False and body['production_enabled'] is False
    assert 'NEVER_FORWARD' not in str(hub._sessions['ios-http'].ios_projection)
    assert client.post('/preview/ios-bridge/turn',json=data).status_code==422


def test_full_ios_sample_uses_rag_history_and_post_model_guardrail():
    from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
    from beauty_agent.v3_contracts import SLMResponse
    class WrongDateModel:
        def __init__(self):self.requests=[]
        async def generate(self,request):
            self.requests.append(request)
            return SLMResponse(mode=request.mode,content=(
                '### 핵심 안내\n8일 전 보고를 바탕으로 설명해요.\n\n'
                '### 근거 및 이유\n확인된 근거만 참고해요.\n\n'
                '### 확인이 필요한 한계\n미확인 값은 단정하지 않아요.'))
    model=WrongDateModel();hub=ControlPlaneV3(slm_client=model)
    client=TestClient(create_app(hub,catalog=Catalog(DEFAULT_CATALOG_ROOT)))
    payload=client.get('/preview/ios-bridge/sample').json()
    response=client.post('/preview/ios-bridge/turn',json=payload)
    assert response.status_code==200,response.text
    body=response.json()
    assert body['status']=='completed',body
    assert len(model.requests)==1 and model.requests[0].rag_chunks
    assert model.requests[0].user_context['previous_reports'][0]['days_ago']==3
    assert 'relative_date_mismatch' in body['trace']['guardrail_flags']
    assert body['trace']['slm_fallback_used'] is True
    assert 'synthetic_ignored' not in str(model.requests[0].model_dump())
