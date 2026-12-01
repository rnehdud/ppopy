"""Existing auth/API/AFA/RAG/guardrail, with an explicit HTTP model test double."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.slm_user_context_server import create_app
from tools.slm_dev_server import create_app as baseline_app
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.slm.user_context_adapter import project_user_context
from beauty_agent.v3_contracts import SLMRequest, RuntimeTurnRequestV3
from test_access import login, start, answer, finish


def setup_app(directory, *, context=True, fail=False):
    received = []
    def respond(request):
        received.append(json.loads(request.content))
        if fail:
            return httpx.Response(503)
        return httpx.Response(200, json={'choices':[{'message':{
            'content':'모의 HTTP 모델 응답이에요. 실제 모델 추론이 아니에요.'}}]})
    factory = lambda: ControlPlaneV3(slm_client=OpenAICompatSLMClient(
        'http://model-double.invalid', 'MOCK-NOT-QWEN', transport=httpx.MockTransport(respond)))
    app = (create_app if context else baseline_app)(directory, hub_factory=factory)
    return app, TestClient(app, base_url='http://127.0.0.1'), received


def context(client, headers, row):
    response = client.get(f"/dev/v1/reviews/{row['id']}/context", headers=headers)
    assert response.status_code == 200
    return response.json()


def normalize_core(core):
    # AFA assigns a fresh use-row ID per session; compare the corresponding
    # within-session wire against its own original core (not two random IDs).
    return {key: core[key] for key in ['mode','confirmed_observations','product_evidence',
                                      'rag_chunks','allowed_evidence_refs','distractor_refs']}


@pytest.mark.parametrize('fixture', ['default','virtual_user_01_cleansing_sun',
    'virtual_user_02_moisturizing_dry','virtual_user_03_recent_breakout_hold'])
def test_wire_adds_context_only_and_persists_raw(tmp_path, fixture):
    _, client, received = setup_app(tmp_path)
    headers = login(client)
    row = finish(client, headers, start(client, headers, fixture=fixture))
    raw = context(client, headers, row)
    call = raw['turns'][-1]['slm_calls'][0]
    wire = json.loads(received[-1]['messages'][1]['content'])
    assert set(wire) == set(normalize_core(call['request'])) | {'user_context'}
    assert {key: wire[key] for key in normalize_core(call['request'])} == normalize_core(call['request'])
    assert call['user_context_projection']['model_input'] == wire
    assert raw['history_injected_into_slm']
    assert wire['user_context']['relevant_history']
    assert all(e['occurred_at'] is None for e in wire['user_context']['relevant_history'])
    assert all(e.get('payload', {}).get('raw_choice_selection') is not None
               for e in wire['user_context']['relevant_history'] if e['event_type'] != 'recommendation_presented')
    assert row['response']['saved'] is False and row['response']['requires_approval'] is True
    assert not {'kb_judgments','kb_card_context','weather_context'} & wire.keys()


def test_account_isolation_restart_and_no_inference_on_read(tmp_path):
    app, client, received = setup_app(tmp_path)
    a, b = login(client,'dev-context-a'), login(client,'dev-context-b')
    row_a = finish(client,a,start(client,a,key='a'))
    row_b = finish(client,b,start(client,b,key='b'))
    wire = json.loads(received[-1]['messages'][1]['content'])
    assert row_a['id'] not in json.dumps(wire)
    assert client.get(f"/dev/v1/reviews/{row_a['id']}/context",headers=b).status_code == 404
    _, reopened, _ = setup_app(tmp_path)
    assert context(reopened,b,row_b)['history_injected_into_slm']
    count = len(received)
    context(client,a,row_a)
    assert len(received) == count
    assert client.delete('/dev/v1/sessions/current', headers=a).status_code == 200
    assert client.get(f"/dev/v1/reviews/{row_a['id']}/context",headers=a).status_code == 401


def test_idempotent_request_never_repeats_model_call(tmp_path):
    _, client, received = setup_app(tmp_path)
    headers = login(client)
    initial = start(client,headers)
    response,payload = answer(client,headers,initial,'stop','afa.stop')
    assert response.status_code == 200
    n = len(received)
    repeated = client.post(f"/dev/v1/reviews/{initial['id']}/turns",headers=headers,json=payload)
    assert repeated.json() == response.json() and len(received) == n


def test_http_failure_keeps_existing_fallback(tmp_path):
    _, client, _ = setup_app(tmp_path,fail=True)
    headers = login(client)
    row = finish(client,headers,start(client,headers))
    call = context(client,headers,row)['turns'][-1]['slm_calls'][0]
    assert call['response_before_guardrail']['fallback_used']
    assert call['response_before_guardrail']['fallback_reason'] == 'http_error'
    assert call['user_context_projection']['core_fields_unchanged']


def test_default_api_still_does_not_inject_context(tmp_path):
    _, client, received = setup_app(tmp_path,context=False)
    headers = login(client)
    row = finish(client,headers,start(client,headers))
    assert 'user_context' not in json.loads(received[-1]['messages'][1]['content'])
    assert not context(client,headers,row)['history_injected_into_slm']


def test_prior_same_product_review_is_history_not_execution(tmp_path):
    _,client,received=setup_app(tmp_path)
    headers=login(client)
    first=finish(client,headers,start(client,headers,key='first'))
    finish(client,headers,start(client,headers,key='second'))
    history=json.loads(received[-1]['messages'][1]['content'])['user_context']['relevant_history']
    previous=[e for e in history if e['event_id'].startswith(first['id']+':')]
    assert previous
    display=next(e for e in previous if e['event_type']=='recommendation_presented')
    assert display['payload']['execution_state']=='unknown'
    assert display['payload']['approval_state']=='unknown'
    assert display['source']=='past_team_display_not_user_fact_or_evidence'


def record(identifier='r1',version='1',at=1):
    return {'id':identifier,'revision':2,'created_at':at,'turns':[
        {'revision':1,'at':at,'input':{'choice_selection':None},'response':{'questions':[
            {'id':'row~evening|method.friction','text':'어떻게 씻나요?',
             'choices':[{'id':'strong','label':'세게 문질러요'},{'id':'gentle','label':'부드럽게 씻어요'}]}]}},
        {'revision':2,'at':at+1,'input':{'choice_selection':{'question_id':'row~evening|method.friction',
            'choice_id':'strong','turn_index':1}},'response':{}}],
        'checkpoint':{'catalog':{'p':{'id':'p','version':version}},
                      'doc':{'rows':[{'id':'row','product_id':'p','schedule':'evening'}]},'last_controls':[]}}


def test_pure_projection_exact_version_unknown_change_reason_and_budget():
    core=SLMRequest(mode='hold',product_evidence=[{'product_id':'p','version':'1'}])
    current=record()
    other=record('old-different-version','2')
    pending=RuntimeTurnRequestV3(request_id='r1',choice_selection={
        'question_id':'row~evening|method.friction','choice_id':'gentle','turn_index':2})
    before=deepcopy(current)
    projection=project_user_context(core,[other],current,pending,current['checkpoint'],as_of=4)
    events=projection['relevant_history']
    assert len(events)==2 and not any('old-different-version' in e['event_id'] for e in events)
    assert events[-1]['event_type']=='answer_replaced_reason_unspecified'
    assert events[-1]['previous_event_id']==events[0]['event_id']
    assert projection['observation_scopes']==[] and projection['changes']==[]
    assert current==before and core.confirmed_observations=={}
    limited=project_user_context(core,[],current,pending,current['checkpoint'],as_of=4,max_history_bytes=128)
    assert limited['history_selection']['truncated'] and not limited['relevant_history']


def test_future_events_are_not_used():
    core=SLMRequest(mode='hold')
    current=record(at=100)
    result=project_user_context(core,[],current,RuntimeTurnRequestV3(request_id='r1'),current['checkpoint'],as_of=4)
    assert not result['relevant_history']


@pytest.mark.parametrize('miss',[False,True])
def test_existing_tier2_scope_and_source_miss_are_preserved(tmp_path,miss):
    _,client,received=setup_app(tmp_path)
    headers=login(client)
    meta=next(e.chunk.layer2 for e in ControlPlaneV3().retriever.entries
              if e.chunk.layer2 is not None and e.chunk.layer2.unit_id=='L2U-0001')
    scope={key:getattr(meta,key) for key in ['source_id','jurisdiction','document_version','as_of']}
    scope['purpose']='source_explanation_only'
    if miss:scope['document_version']='nonexistent-version-999'
    row=finish(client,headers,start(client,headers,source_scope=[scope],
                                   source_question='systemic exposure dose SCCS'))
    if miss:
        assert not received
        assert 'tier2_source_miss' in row['response']['trace']['guardrail_flags']
    else:
        wire=json.loads(received[-1]['messages'][1]['content'])
        assert wire['reference_question']=='systemic exposure dose SCCS'
        assert wire['rag_chunks'] and all(c.get('layer2') for c in wire['rag_chunks'])
        original=context(client,headers,row)['turns'][-1]['slm_calls'][0]['request']
        assert normalize_core(wire)==normalize_core(original)
        assert wire['reference_question']==original['reference_question']
