import json

from beauty_agent.slm.context_contract import ContextSLMRequest
from beauty_agent.slm.prompt_builder import SYSTEM_PROMPT_SOLUTION_HOLD, build_messages
from beauty_agent.slm.user_context_messages import build_user_context_messages
from beauty_agent.v3_contracts import SLMRequest


def request():
    return ContextSLMRequest(mode='solution',user_context={
        'data_kind':'synthetic_test','context_as_of':'2026-12-01T08:00:00+09:00',
        'relevant_history':[],'observation_scopes':[]},
        kb_card_context=[{'card_id':'server-audit-only','card_content':{}}])


def test_default_model_input_adds_only_user_context():
    req=request()
    messages=build_user_context_messages(req)
    wire=json.loads(messages[1]['content'])
    assert set(wire)=={'mode','confirmed_observations','product_evidence','rag_chunks',
                       'allowed_evidence_refs','distractor_refs','user_context'}
    assert wire['user_context']==req.user_context
    assert 'kb_card_context' not in messages[0]['content']
    assert 'context_contract_version' not in wire
    assert messages[0]['content'].startswith(SYSTEM_PROMPT_SOLUTION_HOLD)


def test_existing_six_input_values_are_unchanged():
    req=request()
    core=SLMRequest.model_validate(req.model_dump(include=set(SLMRequest.model_fields)))
    previous=json.loads(build_messages(core)[1]['content'])
    current=json.loads(build_user_context_messages(req)[1]['content'])
    assert {key:current[key] for key in previous}==previous


def test_context_wire_removes_server_diagnostics_without_mutating_history():
    req=request()
    req.user_context['relevant_history']=[{'event_id':'synthetic-event','executed_at':'server-clock',
        'payload':{'raw_output_file':'server-only-file','value':'strong'}}]
    wire=json.loads(build_user_context_messages(req)[1]['content'])
    assert 'executed_at' not in wire['user_context']['relevant_history'][0]
    assert 'raw_output_file' not in wire['user_context']['relevant_history'][0]['payload']
    assert req.user_context['relevant_history'][0]['executed_at']=='server-clock'
