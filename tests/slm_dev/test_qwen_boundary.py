import asyncio
import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from tools.qwen35_server import POLICY, create_app
from tools.control_plane_preview import AGENT_ROOT
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.v3_contracts import SLMRequest, SLMResponse, ReferenceChunk
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail

KEY = 'synthetic-key-for-local-test-only-12345'


class FakeModel:
    calls = 0

    def generate(self, payload, cancelled, deadline):
        self.calls += 1
        return {'choices': [{'message': {'content': '테스트 안내'}, 'finish_reason': 'stop'}]}


def test_model_boundary_auth_model_role_and_origin():
    with TestClient(create_app(api_key=KEY, backend_factory=FakeModel), base_url='http://localhost') as client:
        assert client.get('/health').status_code == 401
        client.headers['Authorization'] = 'Bearer ' + KEY
        assert client.get('/health').json()['actual_generations'] == 0
        payload = {'model': POLICY['model'], 'messages': [
            {'role': 'system', 'content': 'test'}, {'role': 'user', 'content': 'synthetic'}]}
        assert client.post('/v1/chat/completions', json=payload, headers={'Origin': 'http://localhost'}).status_code == 403
        assert client.post('/v1/chat/completions', json={**payload, 'model': '/arbitrary/path'}).status_code == 422
        assert client.post('/v1/chat/completions', json={**payload, 'stream': True}).status_code == 422
        assert client.post('/v1/chat/completions', json=payload).status_code == 200
        assert client.get('/health').json()['actual_generations'] == 1


@pytest.mark.parametrize('finish', ['length', 'content_filter', 'tool_calls', None])
def test_qwen_does_not_display_incomplete_generation(finish):
    def response(req):
        assert '3~6문장' in json.loads(req.content)['messages'][0]['content']
        return httpx.Response(200, json={'choices': [{'message': {'content': '불완전한 안내'}, 'finish_reason': finish}]})
    client = OpenAICompatSLMClient('http://localhost', POLICY['model'], prompt_profile='qwen35-grounded-v1',
                                   transport=httpx.MockTransport(response))
    result = asyncio.run(client.generate(SLMRequest(mode='solution')))
    assert result.fallback_used and result.fallback_reason == 'invalid_response'
    assert '불완전한 안내' not in result.content


def test_busy_request_rejected_without_second_model_call():
    started, release = threading.Event(), threading.Event()
    class Slow(FakeModel):
        def generate(self, *args):
            started.set()
            assert release.wait(3)
            return super().generate(*args)
    with TestClient(create_app(api_key=KEY, backend_factory=Slow), base_url='http://localhost') as client:
        headers = {'Authorization': 'Bearer ' + KEY}
        payload = {'model': POLICY['model'], 'messages': [
            {'role': 'system', 'content': 'test'}, {'role': 'user', 'content': 'synthetic'}]}
        first = []
        thread = threading.Thread(target=lambda: first.append(client.post('/v1/chat/completions', json=payload, headers=headers)))
        thread.start()
        assert started.wait(2)
        try:
            assert client.post('/v1/chat/completions', json=payload, headers=headers).status_code == 429
        finally:
            release.set()
            thread.join(3)
        assert first[0].status_code == 200
        assert client.get('/health', headers=headers).json()['actual_generations'] == 1


@pytest.mark.parametrize(('content', 'flag'), [
    ('눈이 따가워요 [eye.symptoms_now]', 'unrecognized_citation'),
    ('붉은 자리가 계속돼요 [1].', 'unrecognized_citation'),
    ('세안이나 도포는 중단하고 관망하세요.', 'hold_action_added'),
    ('해당 부위에 제품을 도포하지 마시고 확인받으세요.', 'hold_action_added'),
])
def test_strict_guard_rejects_observed_hold_failures(content, flag):
    result = HardSafetyGuardrail(strict_evidence=True).validate(
        SLMRequest(mode='hold'), SLMResponse(mode='hold', content=content))
    assert flag in result.flags
    assert result.safe_response.fallback_used


def test_strict_guard_requires_citation_when_rag_is_supplied():
    request = SLMRequest(mode='solution', allowed_evidence_refs=['ref:cleansing-001'], rag_chunks=[ReferenceChunk(
        evidence_ref='ref:cleansing-001', text='synthetic evidence', source_url='https://example.org',
        locator='synthetic', checked_on='2026-12-01', limitations='synthetic only')])
    result = HardSafetyGuardrail(strict_evidence=True).validate(request, SLMResponse(mode='solution', content='근거 없는 안내'))
    assert result.flags == ['missing_evidence_citation']


def test_caller_deadline_stops_worker_before_releasing_lease():
    class Cancellable(FakeModel):
        def generate(self, payload, cancelled, deadline):
            self.calls += 1
            assert cancelled.wait(2)
            raise TimeoutError('cancelled')
    with TestClient(create_app(api_key=KEY, backend_factory=Cancellable), base_url='http://localhost') as client:
        client.headers.update({'Authorization': 'Bearer ' + KEY, 'X-Ppopy-Timeout-Ms': '350'})
        payload = {'model': POLICY['model'], 'messages': [
            {'role': 'system', 'content': 'test'}, {'role': 'user', 'content': 'synthetic'}]}
        assert client.post('/v1/chat/completions', json=payload).status_code == 504
        assert client.get('/health').json()['busy'] is False
        assert client.get('/health').json()['actual_generations'] == 1


def test_transport_fallback_is_not_reclassified_as_missing_citation():
    from beauty_agent.slm.rule_fallback import RuleBaselineFallback
    request = SLMRequest(mode='solution', allowed_evidence_refs=['ref:cleansing-001'], rag_chunks=[ReferenceChunk(
        evidence_ref='ref:cleansing-001', text='synthetic evidence', source_url='https://example.org',
        locator='synthetic', checked_on='2026-12-01', limitations='synthetic only')])
    response = RuleBaselineFallback().build(request, reason='timeout')
    result = HardSafetyGuardrail(strict_evidence=True).validate(request, response)
    assert result.safe_response.fallback_reason == 'timeout'
    assert result.flags == []
