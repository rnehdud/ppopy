"""Real HTTP contract tests with synthetic users, real AFA/RAG and a recording generator."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.slm_dev_server import create_app, POLICY
from tools.slm_dev import Client, private_json
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.slm.rule_fallback import RuleBaselineFallback
from fastapi.testclient import TestClient
import pytest


class Generator:
    def __init__(self):
        self.calls = []

    async def generate(self, request):
        self.calls.append(request.model_dump(mode='json'))
        return RuleBaselineFallback().build(request, reason='network_error')


@pytest.fixture
def setup(tmp_path):
    generator = Generator()
    factory = lambda: ControlPlaneV3(slm_client=generator)
    app = create_app(tmp_path / 'server', hub_factory=factory)
    client = TestClient(app, base_url='http://127.0.0.1')
    return client, app.state.store, generator, factory


def login(client, name='dev-geonil'):
    credentials = {'username': name, 'password': 'synthetic-password-123'}
    assert client.post('/dev/v1/users', json=credentials).status_code in (201, 409)
    response = client.post('/dev/v1/sessions', json=credentials)
    assert response.status_code == 200, response.text
    return {'Authorization': 'Bearer ' + response.json()['token']}


def start(client, headers, key='start-1', **kwargs):
    response = client.post('/dev/v1/reviews', headers=headers, json={
        'request_key': key, 'data_kind': 'synthetic_only', **kwargs})
    assert response.status_code == 200, response.text
    return response.json()


def answer(client, headers, record, choice='unknown', qid=None, key=None):
    question = (record['response']['questions'] or [None])[0]
    payload = {'request_key': key or f"{record['id']}:{record['revision']}", 'expected_revision': record['revision'],
               'choice_selection': {'turn_index': record['response']['trace']['turn_index'],
                                    'question_id': qid or question['id'], 'choice_id': choice}}
    return client.post(f"/dev/v1/reviews/{record['id']}/turns", headers=headers, json=payload), payload


def finish(client, headers, record):
    for _ in range(100):
        if record['response']['status'] != 'awaiting_user':
            return record
        q = record['response']['questions'][0]
        ids = {x['id'] for x in q['choices']}
        value = {'method.friction': 'strong', 'method.drying': 'rubbing_strongly'}.get(q['id'].split('|')[-1])
        if value not in ids:
            value = 'ordinary' if 'ordinary' in ids else 'unknown'
        response, _ = answer(client, headers, record, value)
        assert response.status_code == 200, response.text
        record = response.json()
    pytest.fail('did not finish')


def test_accounts_auth_isolation_and_credential_storage(setup):
    client, store, generator, _ = setup
    a, b = login(client), login(client, 'dev-takgeon')
    assert client.get('/dev/v1/reviews').status_code == 401
    row = start(client, a)
    assert client.get(f"/dev/v1/reviews/{row['id']}", headers=b).status_code == 404
    assert client.get(f"/dev/v1/reviews/{row['id']}/context", headers=b).status_code == 404
    assert client.get('/dev/v1/reviews', headers=b).json()['reviews'] == []
    assert client.post('/dev/v1/sessions', json={'username':'dev-geonil','password':'incorrect-password'}).status_code == 401
    assert client.post('/dev/v1/users', json={'username':'real@email.test','password':'synthetic-password-123'}).status_code == 422
    assert client.post('/dev/v1/users', json={'username':'dev-short','password':'short'}).status_code == 422
    assert b'synthetic-password-123' not in store.path.read_bytes()
    assert a['Authorization'][7:].encode() not in store.path.read_bytes()
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert store.path.parent.stat().st_mode & 0o777 == 0o700
    assert client.delete('/dev/v1/sessions/current', headers=a).status_code == 200
    assert client.get('/dev/v1/me', headers=a).status_code == 401
    assert client.get('/dev/v1/me', headers=b).status_code == 200
    assert not generator.calls


@pytest.mark.parametrize('fixture', ['default', 'virtual_user_01_cleansing_sun', 'virtual_user_02_moisturizing_dry', 'virtual_user_03_recent_breakout_hold'])
def test_complete_persisted_context_and_exact_slm_request(setup, fixture):
    client, _, generator, _ = setup
    headers = login(client)
    record = finish(client, headers, start(client, headers, fixture=fixture))
    assert record['response']['status'] in ('completed', 'held')
    assert len(generator.calls) == 1
    data = client.get(f"/dev/v1/reviews/{record['id']}/context", headers=headers).json()
    assert data['turns'][-1]['slm_calls'][0]['request'] == generator.calls[0]
    assert data['questionnaire_history'] == data['routine_input']['afa_review']['history']
    assert all(not t['slm_calls'] for t in data['turns'][:-1])
    assert not data['history_injected_into_slm']
    assert data['training_label_status'] == 'unreviewed_synthetic_not_ground_truth'
    assert data['response']['saved'] is False  # Original team wire contract unchanged.
    assert data['persisted_in'] == 'local_synthetic_database'
    assert not ({'kb_judgments','recommendation_plan'} & generator.calls[0].keys())
    assert data['turns'][-1]['slm_calls'][0]['response_before_guardrail']['fallback_used']
    again = client.get(f"/dev/v1/reviews/{record['id']}/context", headers=headers).json()
    assert again == data and len(generator.calls) == 1


def test_restart_restore_and_reopen_do_not_replay_model(setup, tmp_path):
    client, store, generator, factory = setup
    headers = login(client)
    first = start(client, headers)
    partial, _ = answer(client, headers, first, 'unknown')
    assert partial.status_code == 200
    app2 = create_app(store.path.parent, hub_factory=factory)
    client2 = TestClient(app2, base_url='http://127.0.0.1')
    assert client2.get(f"/dev/v1/reviews/{first['id']}", headers=headers).json() == partial.json()
    final = finish(client2, headers, partial.json())
    assert len(generator.calls) == 1
    app3 = create_app(store.path.parent, hub_factory=factory)
    client3 = TestClient(app3, base_url='http://127.0.0.1')
    assert client3.get(f"/dev/v1/reviews/{first['id']}", headers=headers).json() == final
    assert len(generator.calls) == 1


def test_idempotent_start_turn_and_stale_conflicts(setup):
    client, _, generator, _ = setup
    headers = login(client)
    first = start(client, headers)
    assert start(client, headers) == first
    response, body = answer(client, headers, first, 'stop', 'afa.stop')
    assert response.status_code == 200
    assert len(generator.calls) == 1
    url = f"/dev/v1/reviews/{first['id']}/turns"
    assert client.post(url, headers=headers, json=body).json() == response.json()
    assert len(generator.calls) == 1
    body['request_key'] = 'new-key'
    assert client.post(url, headers=headers, json=body).status_code == 409
    body['request_key'] = f"{first['id']}:{first['revision']}"
    body['choice_selection']['choice_id'] = 'unknown'
    assert client.post(url, headers=headers, json=body).status_code == 409
    assert len(generator.calls) == 1


def test_bad_turn_is_not_persisted_and_expired_token_denied(setup):
    client, store, generator, _ = setup
    headers = login(client)
    first = start(client, headers)
    response, body = answer(client, headers, first, 'invented')
    assert response.status_code == 400
    assert client.get(f"/dev/v1/reviews/{first['id']}", headers=headers).json() == first
    body['choice_selection']['turn_index'] += 10
    assert client.post(f"/dev/v1/reviews/{first['id']}/turns", headers=headers, json=body).status_code == 409
    with store.connection() as db:
        db.execute('UPDATE sessions SET expires=0')
    assert client.get('/dev/v1/reviews', headers=headers).status_code == 401


def test_runtime_change_blocks_resume_but_preserves_history(setup):
    client, store, _, _ = setup
    headers = login(client)
    first = start(client, headers)
    with store.connection() as db:
        row = db.execute('SELECT snapshot FROM reviews').fetchone()
        snapshot = json.loads(row[0])
        snapshot['runtime_fingerprint'] = 'old-code'
        db.execute('UPDATE reviews SET snapshot=?', (json.dumps(snapshot),))
    response, _ = answer(client, headers, first)
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'runtime_changed_start_new_review'
    assert client.get(f"/dev/v1/reviews/{first['id']}/context", headers=headers).status_code == 200


def test_multiple_historical_reviews_and_pagination(setup):
    client, _, generator, _ = setup
    headers = login(client)
    a, b = start(client, headers, 'a'), start(client, headers, 'b')
    rows = client.get('/dev/v1/reviews?limit=1', headers=headers).json()
    assert rows['reviews'][0]['id'] == b['id'] and rows['next_offset'] == 1
    rows = client.get('/dev/v1/reviews?limit=1&offset=1', headers=headers).json()
    assert rows['reviews'][0]['id'] == a['id'] and rows['next_offset'] is None
    assert client.get('/dev/v1/reviews?limit=0', headers=headers).status_code == 422
    assert client.get('/dev/v1/reviews?offset=-1', headers=headers).status_code == 422
    assert not generator.calls


def test_real_catalog_can_start_without_ios(setup):
    client, _, _, _ = setup
    headers = login(client)
    product = client.get('/dev/v1/catalog?q=센카', headers=headers).json()['products'][0]
    selection = {k: product[k] for k in ('product_id','version')}
    first = start(client, headers, products=[{**selection, 'schedule':'evening'}])
    context = client.get(f"/dev/v1/reviews/{first['id']}/context", headers=headers).json()
    assert product['product_id'] in context['product_catalog']
    assert context['routine_input']['rows'][0]['schedule'] == 'evening'


@pytest.mark.parametrize('change', [{'data_kind':'real_user'}, {'production_enabled':True}, {'fixture':'../../secret'}])
def test_invalid_source_and_mode_blocked(setup, change):
    client, _, generator, _ = setup
    headers = login(client)
    response = client.post('/dev/v1/reviews', headers=headers, json={
        'request_key':'invalid', 'data_kind':'synthetic_only', **change})
    assert response.status_code == 422
    assert client.get('/dev/v1/reviews', headers=headers).json()['reviews'] == []
    assert not generator.calls


def test_browser_origin_host_and_body_boundaries(setup):
    client, _, _, _ = setup
    assert client.get('/health', headers={'Origin':'https://example.test'}).status_code == 403
    assert client.get('/health', headers={'Host':'example.test'}).status_code == 400
    assert client.post('/dev/v1/sessions', content=b'x'*(POLICY['max_request_bytes']+1)).status_code == 413
    response = client.post('/dev/v1/sessions', json={'password':'do-not-echo-secret'})
    assert response.status_code == 422 and 'do-not-echo' not in response.text
    assert client.get('/health').headers['cache-control'] == 'no-store'
    assert client.get('/v3/turns').status_code == 404  # No unprotected parallel history route.


def test_client_rejects_remote_targets_and_private_export(tmp_path):
    for url in ('https://example.test', 'http://127.0.0.1@example.test', 'http://localhost/path', 'http://localhost?token=x'):
        with pytest.raises(ValueError):
            Client(url, tmp_path / 'session.json')
    target = tmp_path / 'export.json'
    private_json(target, {'synthetic':True}, overwrite=False)
    assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        private_json(target, {'replacement':True}, overwrite=False)
    assert json.loads(target.read_text()) == {'synthetic':True}


def test_source_question_requires_matching_scope(setup):
    client, _, generator, _ = setup
    headers = login(client)
    response = client.post('/dev/v1/reviews', headers=headers, json={
        'request_key':'bad-source', 'data_kind':'synthetic_only', 'source_question':'synthetic question'})
    assert response.status_code == 422
    assert not generator.calls


def test_correct_past_answer_preserves_original_turns(setup):
    client, _, generator, _ = setup
    headers = login(client)
    record = finish(client, headers, start(client, headers))
    original = client.get(f"/dev/v1/reviews/{record['id']}/context", headers=headers).json()
    control = next(c for c in original['controls'] if c['path'].endswith('|method.friction'))
    response, _ = answer(client, headers, record, 'gentle', control['path'])
    assert response.status_code == 200, response.text
    updated = client.get(f"/dev/v1/reviews/{record['id']}/context", headers=headers).json()
    assert updated['turns'][:-1] == original['turns']
    assert [control['path'],'gentle'] in updated['questionnaire_history']


def test_weather_region_survives_resume_and_exact_model_input_is_persisted(tmp_path):
    import httpx
    from datetime import datetime, timezone
    from beauty_agent.weather import KMAWeatherProvider
    now = datetime(2026, 12, 1, 1, tzinfo=timezone.utc).timestamp()
    calls, generator = [], Generator()
    def weather_handler(request):
        calls.append(request)
        return httpx.Response(200, json={'region':'seoul', 'temperature':5, 'humidity':40,
            'observedAt':(now-3600)*1000, 'uv':[{'time':(now-3600)*1000,'index':2}]})
    provider = KMAWeatherProvider(transport=httpx.MockTransport(weather_handler), clock=lambda: now)
    factory = lambda: ControlPlaneV3(slm_client=generator, weather_provider=provider)
    directory = tmp_path / 'weather-server'
    client = TestClient(create_app(directory, hub_factory=factory), base_url='http://127.0.0.1')
    headers = login(client)
    record = start(client, headers, weather_region='seoul')
    assert not calls and not generator.calls
    # Reload the server before answering: selected region must survive the checkpoint.
    client = TestClient(create_app(directory, hub_factory=factory), base_url='http://127.0.0.1')
    record = finish(client, headers, record)
    assert len(calls) == len(generator.calls) == 1
    wire = generator.calls[0]
    assert wire['weather_context']['region'] == 'seoul'
    assert wire['weather_context']['temperature_c'] == 5
    data = client.get(f"/dev/v1/reviews/{record['id']}/context", headers=headers).json()
    assert data['turns'][-1]['slm_calls'][0]['request']['weather_context'] == wire['weather_context']
    assert len(calls) == 1  # Reopening history is not a new weather/model request.
