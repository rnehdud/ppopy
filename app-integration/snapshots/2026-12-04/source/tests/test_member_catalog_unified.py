import json
from copy import deepcopy
import pytest
from skin_engine.member_catalog import from_source
from skin_engine.member_sheet_catalog import catalog, merge_search, RESOURCE, HISTORY
from skin_engine.canonical_catalog import load
from tools.build_canonical_catalog import compile_catalog


@pytest.fixture
def registry():
    # Exact currently receipted legacy source, not the mixed offline build.
    from zipfile import ZipFile
    from pathlib import Path
    p = Path('build/member-afa-rc/sealed-auth26.zip')
    with ZipFile(p) as z:
        source = json.loads(z.read('public-engine-catalog.json'))
    return from_source(source), source


def test_all_ids_and_versions_preserved_and_history_not_searchable(registry):
    unified, source = registry
    active = json.loads(RESOURCE.read_bytes()); history = json.loads(HISTORY.read_bytes())
    legacy_ids = {p['product']['product_id'] for p in source['products']}
    assert set(unified.products) == legacy_ids | active.keys() | history.keys()
    assert unified.active_ids == {pid for pid,row in load()["records"].items() if row["active"]}
    sheets, _ = catalog()
    assert all({k:v for k,v in unified.products[pid].items() if k!="name"} == {k:v for k,v in p.items() if k!="name"} for pid,p in sheets.items())
    for pid in list(history)[:3]:
        assert pid not in {p['product_id'] for p in unified.search(pid)['candidates']}


def test_search_matches_existing_ranking_and_ingredient_resolution(registry):
    unified, source = registry
    for query in ['라운드랩', '독도 로션', '웰라쥬', '에어핏', '선크림', '세타필']:
        result=unified.search(query,include_ingredients=False)
        assert result['candidates']
        for row in result['candidates']:
            assert row['product_id'] in unified.active_ids
            assert row['name']==unified.products[row['product_id']]['name']
            assert '기획' not in row['name']
            assert row['requires_user_confirmation'] is True
    for pid in list(unified.active_ids & set(catalog()[0]))[:20]:
        result = unified.search(pid)['candidates'][0]
        assert result['product_id'] == pid
        assert result['ingredient_disclosure'] is None  # unverified observations are not public verified disclosure
        assert result['recommendation_eligible'] is False


def test_cache_has_no_cross_version_alias_or_mutable_response(registry):
    unified, source = registry
    assert from_source(source) is unified
    changed = deepcopy(source); changed['products'][0]['product']['name'] += ' 다른 버전'
    with pytest.raises(ValueError,match="rebuild"):
        from_source(changed)
    query = next(iter(unified.active_ids & set(catalog()[0])))
    result = unified.search(query); result['candidates'][0]['name'] = 'modified'
    assert unified.search(query)['candidates'][0]['name'] != 'modified'


def test_collision_fails_instead_of_overwriting_evidence(registry):
    _,source=registry
    sheet=json.loads(RESOURCE.read_bytes())
    changed=deepcopy(source);changed['products'][0]['product']['product_id']=next(iter(sheet))
    with pytest.raises(ValueError,match='collision'):
        compile_catalog(changed,{'products':[]},sheet,{})


def test_routine_bridge_uses_one_registry_without_changing_product_versions(registry):
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge, _parse_catalog
    from skin_engine.member_sheet_catalog import connect
    _, source = registry
    bridge=ReleaseCatalogBridge.__new__(ReleaseCatalogBridge)
    bridge._initialize(_parse_catalog(json.dumps(source).encode()))
    original=deepcopy(bridge.engine.catalog)
    connect(bridge)
    assert bridge.engine.catalog is bridge.member_catalog.products
    assert all(bridge.engine.catalog[pid]["version"]==product["version"] for pid,product in original.items())
    query=next(iter(json.loads(RESOURCE.read_bytes())))
    result=bridge.search(query)
    assert [p['product_id'] for p in result['candidates']]==[query]


def test_warm_registry_does_not_cache_verification_eligibility(registry, monkeypatch):
    from skin_engine import member_catalog
    unified, source=registry
    pid=source['products'][0]['product']['product_id']
    unified._candidate(pid, True)
    # Simulate the live evidence validator observing expiry/revocation after
    # index construction. Static search text must not extend that authority.
    monkeypatch.setattr(member_catalog,'verification_status',lambda entry:'review_required')
    monkeypatch.setattr(member_catalog,'is_catalog_entry_eligible',lambda entry:False)
    candidate=unified._candidate(pid, True)
    assert candidate['ingredient_evidence_status']=='review_required'
    assert candidate['recommendation_eligible'] is False
    assert candidate['source_url'] is None and candidate['ingredient_disclosure'] is None
