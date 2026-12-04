import asyncio
import json
from pathlib import Path
import sys

import httpx

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'courses/ai-applications/experiments/cos-agent'))
from beauty_agent.control_plane_api import build_hub_from_env
from beauty_agent.v3_contracts import SLMRequest


def test_http_daily_uses_separate_base_alias_and_briefing_prompt(monkeypatch):
    monkeypatch.setenv('PPOPY_INFERENCE_BACKEND','openai')
    monkeypatch.setenv('PPOPY_SLM_BASE_URL','http://solution.test/v1')
    monkeypatch.setenv('PPOPY_SLM_MODEL','ppopy-qwen35-9b-epoch1-checkpoint-280')
    monkeypatch.setenv('PPOPY_DAILY_SLM_BASE_URL','http://daily.test/v1')
    monkeypatch.setenv('PPOPY_DAILY_SLM_MODEL','ppopy-qwen35-9b-base')
    monkeypatch.delenv('PPOPY_SLM_MAX_TOKENS',raising=False)
    hub=build_hub_from_env()
    captured=[]
    def handler(request):
        body=json.loads(request.content)
        captured.append((request.url.host,body))
        return httpx.Response(200,json={'choices':[{'message':{'content':'확인된 범위만 안내해요.'}}]})
    hub.slm_client._transport=httpx.MockTransport(handler)
    hub.daily_slm_client._transport=httpx.MockTransport(handler)
    request=SLMRequest(mode='solution',user_context={'previous_reports':[]})
    asyncio.run(hub.slm_client.generate(request))
    asyncio.run(hub.daily_slm_client.generate(request))
    assert [host for host,_ in captured]==['solution.test','daily.test']
    assert [body['model'] for _,body in captured]==[
        'ppopy-qwen35-9b-epoch1-checkpoint-280','ppopy-qwen35-9b-base']
    assert all(body['max_tokens']==512 and not body['chat_template_kwargs']['enable_thinking']
               for _,body in captured)
    assert '읽기 전용 일일 브리핑' not in captured[0][1]['messages'][0]['content']
    assert '읽기 전용 일일 브리핑' in captured[1][1]['messages'][0]['content']
    assert hub.retriever is not None and hub.guardrail is not None


def test_one_model_can_serve_two_distinct_role_prompts(monkeypatch):
    monkeypatch.setenv('PPOPY_INFERENCE_BACKEND','openai')
    monkeypatch.setenv('PPOPY_SLM_BASE_URL','http://one-model.test/v1')
    monkeypatch.setenv('PPOPY_DAILY_SLM_BASE_URL','http://one-model.test/v1')
    for key in ('PPOPY_SLM_MODEL','PPOPY_DAILY_SLM_MODEL'):
        monkeypatch.setenv(key,'ppopy-qwen35-9b-epoch1-checkpoint-280')
    hub=build_hub_from_env();bodies=[]
    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200,json={'choices':[{'message':{'content':'확인된 범위만 안내해요.'}}]})
    for client in (hub.slm_client,hub.daily_slm_client):client._transport=httpx.MockTransport(handler)
    request=SLMRequest(mode='solution',user_context={'previous_reports':[]})
    asyncio.run(hub.slm_client.generate(request));asyncio.run(hub.daily_slm_client.generate(request))
    assert bodies[0]['model']==bodies[1]['model']=='ppopy-qwen35-9b-epoch1-checkpoint-280'
    assert bodies[0]['messages'][0]!=bodies[1]['messages'][0]
    assert bodies[0]['messages'][1]==bodies[1]['messages'][1]
