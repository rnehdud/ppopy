import json

import pytest

from skin_engine.kb_preview.evidence_pipeline import registry
from skin_engine.member_sheet_catalog import catalog
from skin_engine.sheet_catalog_projection import _rows
from tools.build_member_sheet_catalog import ROOT, shared_label_text


def observations():
    snapshot = json.loads((ROOT / 'data/product_import_20261112/cleanser.json').read_bytes())
    raw = next(r['data']['전성분원문'] for r in _rows(snapshot, '사람_기본') if r['data']['제품ID'] == 'CLN-0126')
    review = json.loads((ROOT / 'skin_engine/kb_preview/source_reconciliation_v3.json').read_bytes())['CLN-0126']
    return {'issues': [], 'historical_field_review':review}, {
        'component_scope_unresolved':False, 'validation':{'passed':True,'unresolved_segments':[]}, 'raw':raw}


@pytest.mark.parametrize('change', ['truncated','different_ingredient','quantity','different_option','other_version','multicomponent'])
def test_changed_source_or_scope_cannot_release_label(change):
    row, formula = observations()
    assert shared_label_text(row, formula, registry()) == formula['raw']
    review = row['historical_field_review']
    if change == 'truncated':
        formula['raw'] = formula['raw'].rsplit(',',1)[0]
    elif change == 'different_ingredient':
        formula['raw'] = formula['raw'].replace('정제수','글리세린')
    elif change == 'quantity':
        review['other_observation']['raw'] += '(1%)'
    elif change == 'different_option':
        review['comparison']['identity_check']['option'] = False
    elif change == 'other_version':
        review['comparison']['identity_check']['formula_version'] = False
    else:
        formula['component_scope_unresolved'] = True
    assert shared_label_text(row, formula, registry()) is None


def test_existing_id_retains_label_only_scope():
    products,_ = catalog()
    row = products['SHEET-CLEANSER-CLN-0126-bf02d4174afa1ea3']
    assert row['formula_status'] == 'shared_label'
    assert row['ingredient_disclosure'] is None and not row['facts']
