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
