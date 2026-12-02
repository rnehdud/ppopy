"""Mirror assets are additive; the existing API is still installed first."""
from fastapi.testclient import TestClient
from tools.control_plane_preview import create_app
from beauty_agent.control_plane import ControlPlaneV3


def test_mirror_assets_and_native_module_mime():
    client = TestClient(create_app(ControlPlaneV3()))
    page = client.get('/mirror/')
    assert page.status_code == 200
    assert 'id="display"' in page.text
    for name in ('app.mjs', 'model.mjs', 'fixtures.mjs'):
        response = client.get('/mirror/' + name)
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/javascript')
    assert client.get('/').status_code == 200
    paths = client.get('/openapi.json').json()['paths']
    assert '/v3/turns' in paths and '/preview/start' in paths
    assert '/proactive/mirror/latest' in paths
    assert '/proactive/mirror/calendar' in paths


def test_mirror_calendar_endpoint_returns_events_without_touching_latest(monkeypatch):
    monkeypatch.setenv('PPOPY_PROACTIVE_API_KEY', 'cal-key')
    with TestClient(create_app(ControlPlaneV3())) as client:
        assert client.get('/proactive/mirror/calendar').status_code == 401
        headers = {'X-Ppopy-Proactive-Key': 'cal-key'}
        cal = client.get('/proactive/mirror/calendar', params={'user_id': 'u1'}, headers=headers)
        assert cal.status_code == 200
        body = cal.json()
        assert body['user_id'] == 'u1'
        assert body['source'] == 'synthetic_calendar'
        assert body['status'] == 'known'
        assert len(body['events']) == 1
        assert body['events'][0]['title'] == '합성 예시 · 한강 러닝'

        latest = client.get('/proactive/mirror/latest', params={'user_id': 'u1'}, headers=headers)
        assert latest.status_code == 200
        assert '한강 러닝' not in latest.text
