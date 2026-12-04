"""Verify the separate UI uses the teammate's API unchanged, synthetic inputs only."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.control_plane_preview import create_app, AGENT_ROOT
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.control_plane_api import create_control_plane_app
from beauty_agent.slm.rule_fallback import RuleBaselineFallback
from beauty_agent.v3_contracts import RuntimeTurnResponseV3
from fastapi.testclient import TestClient
import pytest


class RecordingGenerator:
    def __init__(self):
        self.requests = []
    async def generate(self, request):
        self.requests.append(request.model_dump(mode='json'))
        return RuleBaselineFallback().build(request, reason='network_error')


def test_api_schema_is_unchanged():
    team = create_control_plane_app(ControlPlaneV3()).openapi()
    preview = create_app(ControlPlaneV3()).openapi()
    # Additive /preview/start; all original routes and schemas stay exact.
    for path, contract in team['paths'].items():
        assert preview['paths'][path] == contract
    for name, schema in team['components']['schemas'].items():
        assert preview['components']['schemas'][name] == schema
    assert set(preview['paths']) - set(team['paths']) == {
        '/preview/start', '/preview/catalog', '/preview/auth/google/status',
        '/preview/auth/google/login', '/preview/auth/google/callback',
        '/preview/auth/google/disconnect', '/preview/daily/recommendation', '/preview/daily/cache',
        '/preview/daily/presets', '/preview/daily/preset',
        '/proactive/run', '/proactive/mirror/latest',
        '/preview/ios-bridge/turn',
        '/preview/ios-bridge/sample',
        '/preview/routine/proposal', '/preview/routine/approve',
    }
    client = TestClient(create_app(ControlPlaneV3()))
    for path in ('/', '/client.mjs', '/app.mjs', '/style.css'):
        assert client.get(path).status_code == 200
    assert client.get('/health').json()['persistence'] == 'none'
    assert client.post('/v3/turns', json={'request_id':'private-mode','deployment_context':'production'}).status_code == 422


@pytest.mark.parametrize('fixture', sorted((AGENT_ROOT / 'data/fixtures/virtual_users').glob('*.json')), ids=lambda p:p.stem)
def test_complete_fixture_through_real_team_http_without_plan(fixture):
    generator = RecordingGenerator()
    hub = ControlPlaneV3(fixture_path=fixture, slm_client=generator)
    client = TestClient(create_app(hub))
    session_id = fixture.stem
    response = client.post('/v3/turns',json={'request_id':session_id})
    turns = []
    for _ in range(80):
        assert response.status_code == 200, response.text
        turn = RuntimeTurnResponseV3.model_validate(response.json()).model_dump(mode='json')
        turns.append(turn)
        assert turn['saved'] is False and turn['production_enabled'] is False
        assert 'recommendation_plan' not in json.dumps(turn)
        if turn['status'] != 'awaiting_user': break
        assert generator.requests == []  # Question quick replies do not invoke the SLM.
        q = turn['questions'][0]
        options = {c['id'] for c in q['choices']}
        choice = 'ordinary' if 'ordinary' in options else 'unknown'
        assert choice in options
        response = client.post('/v3/turns', json={'request_id':session_id, 'choice_selection':{
            'turn_index':q['turn_index'],'question_id':q['id'],'choice_id':choice}})
    else: pytest.fail('fixture did not terminate within test bound')
    assert turn['status'] in ('completed','held')
    assert len(generator.requests) == 1
    assert not ({'recommendation_plan','kb_judgments','explanation_slots'} & generator.requests[0].keys())
    assert set(generator.requests[0]) == {'mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs','reference_question','timeout_seconds','max_response_bytes','user_context','weather_context'}
    assert generator.requests[0]['weather_context'] is None  # No region: no invented default weather.
    output = ROOT/'outputs/control-plane-compatible'
    output.mkdir(parents=True, exist_ok=True)
    (output/f'{fixture.stem}.json').write_text(json.dumps(turns,ensure_ascii=False,indent=2)+'\n')


def test_stop_control_uses_team_cli_contract():
    client = TestClient(create_app(ControlPlaneV3()))
    q = client.post('/v3/turns',json={'request_id':'stop-example'}).json()['questions'][0]
    response = client.post('/v3/turns',json={'request_id':'stop-example','choice_selection':{
        'turn_index':q['turn_index'],'question_id':'afa.stop','choice_id':'stop'}})
    assert response.status_code == 200
    assert response.json()['status'] in ('completed','held')
    assert response.json()['saved'] is False


@pytest.mark.parametrize('goal', ['review', 'comfort', 'combination', 'detail'])
def test_purpose_reaches_afa_before_first_question_and_survives_reply(goal):
    from skin_engine.kb_preview.member_afa import _environment
    hub = ControlPlaneV3()
    client = TestClient(create_app(hub))
    original_assess = hub._afa_assess
    observed = []
    def assess(bridge, doc):
        observed.append(_environment(bridge, doc)['context']['goal'])
        return original_assess(bridge, doc)
    hub._afa_assess = assess
    response = client.post('/preview/start',json={'request_id':'purpose-'+goal,'goal':goal})
    assert response.status_code == 200, response.text
    turn = response.json()
    assert observed == [goal]
    q = turn['questions'][0]
    follow = client.post('/v3/turns',json={'request_id':turn['request_id'],'choice_selection':{
        'turn_index':q['turn_index'],'question_id':q['id'],'choice_id':'unknown'}})
    assert follow.status_code == 200
    assert observed == [goal, goal]
    session = hub._sessions[turn['request_id']]
    assert session.doc['context']['goal'] == goal
    assert session.doc['context']['discomfort'] == 'none'  # Synthetic fixture, not inferred from purpose.
    assert 'recommendation_plan' not in follow.text
    duplicate = client.post('/preview/start',json={'request_id':turn['request_id'],'goal':'detail'})
    assert duplicate.status_code == 409
    assert session.doc['context']['goal'] == goal


@pytest.mark.parametrize('payload', [
    {'request_id':'bad'}, {'request_id':'bad','goal':'invented'},
    {'request_id':'bad','goal':'review','deployment_context':'production'},
    {'request_id':'bad','goal':'review','observations':{'skin':'private'}},
])
def test_invalid_purpose_does_not_create_session(payload):
    hub = ControlPlaneV3()
    client = TestClient(create_app(hub))
    response = client.post('/preview/start',json=payload)
    assert response.status_code == 422
    assert hub.get_session_snapshot('bad') is None
