"""History budget and explicit synthetic record time; auth stays on real time."""
import asyncio
from copy import deepcopy
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.slm_context_pilot_simulator import SyntheticClock
from beauty_agent.slm.user_context_adapter import UserContextGenerator,project_user_context
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.v3_contracts import SLMRequest,RuntimeTurnRequestV3
from test_user_context import record
from test_access import login,start,finish
from tools.slm_user_context_server import create_app
from beauty_agent.control_plane import ControlPlaneV3
from fastapi.testclient import TestClient


def test_synthetic_clock_intersects_time_windows_and_gap_not_independent_draws():
    a,b=SyntheticClock(13),SyntheticClock(13)
    for _ in range(300):
        previous=a();a.advance();b.advance()
        assert a()==b() and 3600<=a()-previous<=864000
        hour=a.now.hour+a.now.minute/60+a.now.second/3600
        assert 6<=hour<=14 or 18<=hour<=22


def test_token_budget_rejects_before_http_and_does_not_change_current_facts():
    calls=[]
    client=OpenAICompatSLMClient('http://test.invalid','MOCK',transport=httpx.MockTransport(lambda request:calls.append(request)))
    core=SLMRequest(mode='hold');before=core.model_dump(mode='json')
    generator=UserContextGenerator(client,lambda request:{'context_as_of':'2026-12-02T00:00:00+00:00','relevant_history':[]},token_counter=lambda messages:7169)
    with pytest.raises(ValueError,match='context_token_budget_exceeded'):
        asyncio.run(generator.generate(core))
    assert calls==[] and core.model_dump(mode='json')==before


def test_token_budget_boundary_trace_and_success():
    calls=[]
    def respond(request):
        calls.append(request)
        return httpx.Response(200,json={'choices':[{'message':{'content':'모의 응답이에요.'}}]})
    client=OpenAICompatSLMClient('http://test.invalid','MOCK',transport=httpx.MockTransport(respond))
    generator=UserContextGenerator(client,lambda request:{'context_as_of':'2026-12-02T00:00:00+00:00','relevant_history':[]},token_counter=lambda messages:7168)
    result=asyncio.run(generator.generate(SLMRequest(mode='hold')))
    assert len(calls)==1 and not result.fallback_used
    assert generator.last_user_context_trace['token_budget_checked']
    assert generator.last_user_context_trace['prompt_tokens']==7168


def test_capture_display_excluded_but_real_user_choices_retained():
    current=record();current['turns'][0]['response'].update(status='completed',message='CAPTURE PLACEHOLDER')
    core=SLMRequest(mode='hold',product_evidence=[dict(product_id='p',version='1')])
    result=project_user_context(core,[],current,RuntimeTurnRequestV3(request_id='r1'),current['checkpoint'],
        as_of=5,include_previous_displays=False)
    assert result['relevant_history'] and 'CAPTURE PLACEHOLDER' not in json.dumps(result)
    assert result['history_selection']['previous_display_policy']=='excluded_capture_only_no_teacher_leakage'


def test_api_record_clock_does_not_expire_auth_and_defaults_do_not_add_time_claims(tmp_path):
    clock=lambda:2300000000.0  # A synthetic future time, not auth/session time.
    def respond(request):return httpx.Response(200,json={'choices':[{'message':{'content':'모의 응답이에요.'}}]})
    factory=lambda:ControlPlaneV3(slm_client=OpenAICompatSLMClient('http://test.invalid','MOCK',transport=httpx.MockTransport(respond)))
    app=create_app(tmp_path,hub_factory=factory,record_clock=clock,clock_kind='explicit_synthetic_record_clock')
    with TestClient(app,base_url='http://127.0.0.1') as client:
        headers=login(client)
        row=finish(client,headers,start(client,headers))
        assert row['created_at']==row['updated_at']==clock()
        response=client.get(f"/dev/v1/reviews/{row['id']}/context",headers=headers)
        assert response.status_code==200
        trace=response.json()['turns'][-1]['slm_calls'][0]['user_context_projection']
        assert trace['model_input']['user_context']['record_clock_kind']=='explicit_synthetic_record_clock'
        assert not trace['token_budget_checked']  # No tokenizer configured: do not claim an enforced token count.
