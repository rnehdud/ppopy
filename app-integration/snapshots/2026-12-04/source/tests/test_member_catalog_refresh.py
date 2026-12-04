import json
from skin_engine import member_sheet_catalog as member


def test_current_and_historical_versions_resolve_without_duplicate_search():
    active = json.loads(member.RESOURCE.read_bytes())
    history = json.loads(member.HISTORY.read_bytes())
    products, index = member.catalog()
    assert not active.keys() & history.keys()
    assert set(products) == set(active) | set(history)
    assert {p[0] for p in index} == set(active)
    for pid, row in history.items():
        assert products[pid]['version'] == row['version']
        result = member.merge_search(pid, {'candidates': []})
        assert not result['candidates']
    new = next(p for p in active if 'CRM-1940-' in p)
    result = member.merge_search(new, {'candidates': []})
    assert result['candidates'][0]['product_id'] == new
    assert result['candidates'][0]['recommendation_eligible'] is False


def test_multiformula_observation_never_exposes_joined_formula():
    products, _ = member.catalog()
    p = next(v for k,v in products.items() if 'CRM-1941-' in k)
    assert p['formula_status'] == 'unconfirmed'
    assert p['ingredient_disclosure'] is None
    assert not p['facts']
