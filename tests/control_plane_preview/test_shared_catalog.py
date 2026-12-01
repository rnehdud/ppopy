"""Bundled snapshot integrity and synthetic-input compatibility, without private roots."""
import hashlib
import json

from test_preview import create_app, ControlPlaneV3, TestClient
from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
from tools.generate_preview_routines import generate


def test_bundled_factual_snapshot_is_complete_and_version_matched():
    manifest = json.loads((DEFAULT_CATALOG_ROOT / 'manifest.json').read_text())
    for name, expected in manifest['files_sha256'].items():
        assert hashlib.sha256((DEFAULT_CATALOG_ROOT / name).read_bytes()).hexdigest() == expected
    catalog = Catalog(DEFAULT_CATALOG_ROOT)
    assert len(catalog.products) == manifest['product_count'] == 2929
    assert set(json.loads((DEFAULT_CATALOG_ROOT/'product-sources.json').read_text())) == set(catalog.products)
    assert not manifest['production_enabled'] and not manifest['personal_records_included']
    assert {'toner','serum','cream','lotion','sunscreen','cleanser'} <= {p['display_category'] for p in catalog.products.values()}


def test_generated_routines_reproduce_and_start_with_unknown_user_state():
    catalog = Catalog(DEFAULT_CATALOG_ROOT)
    rows = list(generate(catalog, count=4, size=4, seed=42))
    assert rows == list(generate(catalog, count=4, size=4, seed=42))
    assert rows != list(generate(catalog, count=4, size=4, seed=43))
    hub = ControlPlaneV3()
    client = TestClient(create_app(hub, catalog=catalog))
    for row in rows:
        assert len({p['product_id'] for p in row['products']}) == 4
        response = client.post('/preview/start', json=row)
        assert response.status_code == 200, response.text
        assert response.json()['questions'][0]['id'] == 'preview.skin_state'
        doc = hub._sessions[row['request_id']].doc
        assert doc['context']['discomfort'] == 'unknown'
        assert doc['context']['concern'] == 'unknown'
        assert not doc['app_observations']
