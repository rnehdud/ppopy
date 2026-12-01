from types import SimpleNamespace
import json

from tools.control_plane_preview import AGENT_ROOT
from beauty_agent.slm.context import project
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.v3_contracts import SLMRequest
from beauty_agent.rag.query_builder import build_query


def test_scopes_raw_unknown_reasons_and_configured_frequency_are_preserved():
    session = SimpleNamespace(doc={
        'rows': [{'id': 'r1', 'product_id': 'p1', 'schedule': 'both', 'frequency': 6}],
        'product_versions': {'p1': 'v1'}, 'context': {'goal': 'review', 'discomfort': 'none'},
        'context_confirmation': {'goal': 'review'},
        'afa_review': {'history': [['r1~morning|method.friction', 'strong'],
            ['r1~evening|method.friction', 'gentle'], ['r1|skin.dryness', 'user_does_not_remember'],
            ['r2|skin.dryness', 'user_refused'], ['afa.stop', 'stop'], ['plan.choice', 'buy']]},
        'app_observations': {}, 'recommendation_plan': {'decision': 'must_not_cross'}},
        last_controls=[], last_afa_result={'stop_trigger': 'USER_STOP', 'decisions': [{'secret': 'must_not_cross'}]})
    observations, context = project(session)
    assert observations['r1~morning|method.friction'].value == 'strong'
    assert observations['r1~evening|method.friction'].value == 'gentle'
    assert 'method.friction' not in observations
    assert observations['r1|skin.dryness'].state == 'unknown'
    assert observations['r2|skin.dryness'].state == 'declined'
    assert context['scoped_answers']['r1|skin.dryness']['raw_value'] == 'user_does_not_remember'
    assert context['routine_configuration'][0]['frequency'] == 6
    assert context['configuration_is_actual_execution'] is False
    assert context['confirmed_profile'] == {'goal': 'review'}
    assert all(r['observed_at'] is None for r in context['scoped_answers'].values())
    request = SLMRequest(mode='solution', confirmed_observations=observations, context=context)
    wire = build_messages(request)[1]['content']
    assert 'must_not_cross' not in wire and 'plan.choice' not in wire
    assert json.loads(wire)['context']['stop_reason'] == 'USER_STOP'
    query = build_query(observations, [])
    assert 'strong' in query and 'gentle' in query and '피부 마찰' in query


def test_absent_optional_context_preserves_legacy_model_input():
    request = SLMRequest(mode='hold')
    assert 'context' not in request.model_dump()
    assert 'context' not in json.loads(build_messages(request)[1]['content'])


def test_developer_api_prepares_retriever_once_not_per_turn(tmp_path):
    from tools.slm_dev_server import create_app
    from beauty_agent.control_plane import ControlPlaneV3
    from fastapi.testclient import TestClient
    calls = []
    def factory():
        calls.append(True)
        return ControlPlaneV3()
    with TestClient(create_app(tmp_path, hub_factory=factory), base_url='http://localhost') as client:
        credentials = {'username': 'dev-qwen', 'password': 'synthetic-passphrase-only'}
        assert client.post('/dev/v1/users', json=credentials).status_code == 201
        token = client.post('/dev/v1/sessions', json=credentials).json()['token']
        client.headers['Authorization'] = 'Bearer ' + token
        for i in range(2):
            start = client.post('/dev/v1/reviews', json={'request_key': f'start-{i}', 'data_kind': 'synthetic_only'}).json()
            q = start['response']['questions'][0]
            answer = client.post(f"/dev/v1/reviews/{start['id']}/turns", json={'request_key': f'answer-{i}',
                'expected_revision': start['revision'], 'choice_selection': {'turn_index': q['turn_index'],
                'question_id': q['id'], 'choice_id': 'unknown'}})
            assert answer.status_code == 200
    assert calls == [True]


def test_opt_in_team_preview_displays_guarded_slm_solution_as_primary():
    import asyncio
    from beauty_agent.control_plane import ControlPlaneV3
    from beauty_agent.v3_contracts import RuntimeTurnRequestV3, ChoiceSelectionV3, SLMResponse
    from tools.control_plane_review import ReviewHub
    seen = []
    class Generator:
        async def generate(self, request):
            seen.append(request)
            return SLMResponse(mode=request.mode, content='모델이 생성한 테스트 안내예요.', model='test')
    hub = ReviewHub(ControlPlaneV3(slm_client=Generator(), preserve_slm_context=True))
    async def run():
        response = await hub.handle_turn(RuntimeTurnRequestV3(request_id='primary'))
        for _ in range(100):
            if response.status != 'awaiting_user':
                return response
            q = response.questions[0]
            choices = {c.id for c in q.choices}
            answer = {'method.friction': 'strong', 'method.drying': 'rubbing_strongly'}.get(q.id.split('|')[-1])
            if answer not in choices:
                answer = 'ordinary' if 'ordinary' in choices else 'unknown'
            response = await hub.handle_turn(RuntimeTurnRequestV3(request_id='primary',
                choice_selection=ChoiceSelectionV3(turn_index=q.turn_index, question_id=q.id, choice_id=answer)))
        raise AssertionError('Did not finish')
    response = asyncio.run(run())
    assert response.message == '모델이 생성한 테스트 안내예요.'
    assert len(seen) == 1 and seen[0].context is not None
    assert 'recommendation_plan' not in seen[0].model_dump_json()
    refs = [c.evidence_ref for c in seen[0].rag_chunks]
    assert 'ref:cleansing-011' in refs


def test_context_query_preserves_unknowns_in_model_input_but_does_not_search_boilerplate():
    from beauty_agent.rag.query_builder import build_context_query
    from beauty_agent.v3_contracts import ConfirmedContext
    context = ConfirmedContext(scoped_answers={
        'a': {'state': 'known', 'variable_id': 'method.drying', 'question': '제품 · 저녁 · 세안 후 물기는 어떻게 닦나요?',
              'answer_label': '강하게 비벼 닦아요', 'raw_value': 'rubbing_strongly'},
        'b': {'state': 'unknown', 'variable_id': 'sun.coverage_gaps', 'question': '노출 부위?',
              'answer_label': '잘 모르겠어요', 'raw_value': 'unknown'}})
    query = build_context_query(context)
    assert '강하게 비벼' in query and '제품' not in query and '모르겠' not in query
    assert context.scoped_answers['b']['raw_value'] == 'unknown'


def test_resume_fingerprint_tracks_model_contract_but_not_api_key(monkeypatch):
    from tools.slm_dev_server import runtime_fingerprint
    before = runtime_fingerprint()
    monkeypatch.setenv('PPOPY_SLM_API_KEY', 'rotated-test-key')
    assert runtime_fingerprint() == before
    monkeypatch.setenv('PPOPY_SLM_PROMPT_PROFILE', 'qwen35-reviewed-v1')
    assert runtime_fingerprint() != before
