import hashlib
import json

import pytest

from skin_engine.ax.catalog_automation import create_build_context
from skin_engine.catalog_verification import catalog_verified
from skin_engine.product_fulfillment import is_catalog_entry_eligible
from skin_engine.sheet_catalog_projection import append_sheet_catalog, _load_source
from skin_engine.catalog_build import build_product
from skin_engine.catalog_display_names import project_display_names
from tools.sheet_whitespace_formula_audit_20261112 import candidate


def source():
    return {
        'dataset': 'skincare', 'source_id': 'sheet-id', 'read_only': True,
        'read_window': {'modified_time_unchanged': True},
        'tabs': {
            '사람_기본': {'values': [
                ['제품ID', '브랜드', '제품명', '제품유형', '전성분원문', '전성분확인상태', '화장품제조업자', '책임판매업자'],
                ['CRM-1', '브랜드', '제품 50ml', '크림', '정제수, 글리세린, 1,2-헥산다이올', '확인완료', '제조사', '판매사'],
                ['CRM-2', '브랜드', '전성분 미확인', '크림', None, None, None, None],
            ]},
            '사람_추가정보': {'values': [['제품ID'], ['CRM-1']]},
            '사람_판매가격': {'values': [['제품ID', '판매가_원'], ['CRM-1', 20000]]},
        },
    }


def test_sheet_records_remain_unverified_and_do_not_take_offer_price(monkeypatch):
    monkeypatch.setattr('skin_engine.sheet_catalog_projection._load_source', lambda *_: source())
    policy = {'enabled_for_local_catalog_build': True, 'production_publishing_enabled': False,
              'sources': {'skincare': {'source_id': 'sheet-id', 'path': 'snapshot.json', 'sha256': 'hash'}},
              'categories': {'skincare': {'크림': 'moisturizer'}},
              'sunscreen_category_when_spf_reported': 'sunscreen'}
    original = {'product': {'product_id': 'legacy', 'verified_by_owner': True, 'name': '기존'}}
    result, report = append_sheet_catalog([original], create_build_context(), policy)
    assert result[0] == original
    entry = result[1]
    assert entry['product']['product_id'] == 'SHEET-SKINCARE-CRM-1'
    assert entry['product']['verified_by_owner'] is False
    assert not catalog_verified(entry)
    assert not is_catalog_entry_eligible(entry)
    assert not entry['product']['price_krw']
    assert entry['product']['sheet_source']['observations_by_tab']['사람_판매가격'][0]['data']['판매가_원'] == 20000
    assert entry['product']['sheet_source']['manufacturer_as_reported'] == '제조사'
    assert entry['product']['sheet_source']['responsible_seller_as_reported'] == '판매사'
    assert [x['token_raw'] for x in entry['ingredients_raw']] == ['정제수', '글리세린', '1,2-헥산다이올']
    assert report['added'] == 2
    assert report['deferred'][0]['source_id'] == 'CRM-2'
    assert result[2]['ingredients_raw'] == []
    assert result[2]['product']['sheet_source']['formula_projection_status'] == 'formula_missing'
    assert not is_catalog_entry_eligible(result[2])


def test_missing_or_changed_snapshot_fails_closed(tmp_path):
    path = tmp_path / 'source.json'
    path.write_text(json.dumps(source(), ensure_ascii=False))
    spec = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'source_id': 'sheet-id'}
    assert _load_source('skincare', spec)['source_id'] == 'sheet-id'
    path.write_text('{}')
    with pytest.raises(ValueError, match='hash mismatch'):
        _load_source('skincare', spec)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        _load_source('skincare', spec)


def test_reviewed_name_requires_exact_source_formula_and_evidence(tmp_path):
    path = tmp_path / 'source.json'
    path.write_text(json.dumps(source(), ensure_ascii=False))
    original = path.read_bytes()
    evidence = tmp_path / 'review.json'
    evidence.write_text('{"verified_by_automation": true}')
    review = {'original_name': '제품 50ml', 'single_name': '확인한 단품 50ml',
              'raw_sha256': hashlib.sha256('정제수, 글리세린, 1,2-헥산다이올'.encode()).hexdigest(),
              'evidence_path': str(evidence),
              'evidence_sha256': hashlib.sha256(evidence.read_bytes()).hexdigest()}
    spec = {'path': str(path), 'sha256': hashlib.sha256(original).hexdigest(),
            'source_id': 'sheet-id', 'reviewed_rows': {'CRM-1': review}}
    fixed = _load_source('skincare', spec)
    assert fixed['tabs']['사람_기본']['values'][1][2] == '확인한 단품 50ml'
    assert fixed['tabs']['사람_기본']['values'][1][4] == source()['tabs']['사람_기본']['values'][1][4]
    assert path.read_bytes() == original
    review['raw_sha256'] = 'changed'
    with pytest.raises(ValueError, match='no longer matches'):
        _load_source('skincare', spec)
    review['raw_sha256'] = hashlib.sha256('정제수, 글리세린, 1,2-헥산다이올'.encode()).hexdigest()
    evidence.write_text('{}')
    with pytest.raises(ValueError, match='evidence hash mismatch'):
        _load_source('skincare', spec)


def test_double_export_requires_matching_values_and_recheck_hash(tmp_path):
    snap = source()
    repeat = tmp_path / 'repeat.json'
    repeat.write_text(json.dumps(snap))
    snap['read_window'] = {'method': 'two_chrome_exports_equal_values',
                          'recheck_path': str(repeat),
                          'recheck_sha256': hashlib.sha256(repeat.read_bytes()).hexdigest()}
    path = tmp_path / 'source.json'
    path.write_text(json.dumps(snap))
    spec = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'source_id': 'sheet-id'}
    assert _load_source('skincare', spec)['source_id'] == 'sheet-id'
    changed = source()
    changed['tabs']['사람_기본']['values'][1][4] = '다른 원문'
    repeat.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match='not fixed'):
        _load_source('skincare', spec)
    snap['read_window']['recheck_sha256'] = hashlib.sha256(repeat.read_bytes()).hexdigest()
    path.write_text(json.dumps(snap))
    spec['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='not fixed'):
        _load_source('skincare', spec)


def test_two_labeled_formula_lists_are_preserved_without_joint_tokenization(monkeypatch):
    snap = source()
    snap['tabs']['사람_기본']['values'][0].append('처방구성유형')
    snap['tabs']['사람_기본']['values'][1].append('2개 성분 목록 표제 구분')
    raw = '[화이트]정제수, 글리세린 [워터]정제수, 판테놀'
    snap['tabs']['사람_기본']['values'][1][4] = raw
    monkeypatch.setattr('skin_engine.sheet_catalog_projection._load_source', lambda *_: snap)
    policy = {'enabled_for_local_catalog_build': True, 'production_publishing_enabled': False,
              'sources': {'skincare': {'source_id': 'sheet-id', 'path': 'snapshot.json', 'sha256': 'hash'}},
              'categories': {'skincare': {'크림': 'moisturizer'}},
              'sunscreen_category_when_spf_reported': 'sunscreen'}
    result, _ = append_sheet_catalog([], create_build_context(), policy)
    assert result[0]['ingredients_raw'] == []
    assert result[0]['product']['sheet_source']['raw_formula_as_reported'] == raw
    assert result[0]['product']['sheet_source']['formula_projection_status'] == 'multiple_formula_scopes'


def test_single_name_requires_unique_listing_and_exact_formula(monkeypatch):
    snap = source()
    basic = snap['tabs']['사람_기본']['values']
    basic[0].append('제품_전성분근거URL')
    basic[1].append('https://example.com/product?goodsNo=A000000123456')
    monkeypatch.setattr('skin_engine.sheet_catalog_projection._load_source', lambda *_: snap)
    policy = {'enabled_for_local_catalog_build': True, 'production_publishing_enabled': False,
              'sources': {'skincare': {'source_id': 'sheet-id', 'path': 'snapshot.json', 'sha256': 'hash'}},
              'categories': {'skincare': {'크림': 'moisturizer'}},
              'sunscreen_category_when_spf_reported': 'sunscreen'}
    ctx = create_build_context()
    original = build_product({'product_id': 'old', 'name': '제품 50ml 기획 (+50ml)',
                              'brand': '브랜드', 'category': 'moisturizer',
                              'source_url': 'https://example.com/product?goodsNo=A000000123456',
                              'full_ingredients': '정제수, 글리세린, 1,2-헥산다이올',
                              'price_krw': '20000', 'volume_ml': '50+50'}, 1, ctx)
    result, report = append_sheet_catalog([original], ctx, policy)
    assert original['product']['name'] == '제품 50ml 기획 (+50ml)'
    assert result[0]['product']['name'] == '제품 50ml'
    assert result[0]['product']['price_krw'] is None
    assert result[0]['product']['original_offer']['price_krw'] == '20000'
    assert result[0]['product']['single_name_evidence']['sku_or_version_equivalence_confirmed'] is False
    assert len(report['single_product_names_applied']) == 1
    original['product']['verified_by_owner'] = True
    held, held_report = append_sheet_catalog([original], create_build_context(), policy)
    assert held[0] == original
    assert len(held_report['legacy_offer_candidates_linked']) == 1
    assert held[1]['product']['legacy_offer_candidates'][0]['legacy_product_id'] == 'old'
    original['product']['verified_by_owner'] = False
    basic[1][4] = '정제수, 판테놀, 1,2-헥산다이올'
    changed, report = append_sheet_catalog([original], create_build_context(), policy)
    assert changed[0] == original
    assert report['single_product_names_applied'] == []


def test_whitespace_candidates_preserve_numeric_commas_and_refuse_ambiguity():
    raw = '정제수  1,2-헥산다이올 글리세린'
    terms = {'정제수', '12헥산다이올', '글리세린'}
    result = candidate(raw, terms)
    assert result['tokens'] == ['정제수', '1,2-헥산다이올', '글리세린']
    assert [raw[a:b] for a, b in result['character_spans']] == result['tokens']
    assert candidate(raw, terms | {'정제수12헥산다이올'}) is None
    assert candidate('정제수 미등록', terms) is None


def test_display_names_require_the_exact_source_link(monkeypatch):
    policy = {'version': 'test', 'names': [{'product_id': 'old', 'original_name': '세럼 기획',
              'single_name': '세럼', 'evidence': 'exact_listing_and_ordered_tokens'}]}
    monkeypatch.setattr('skin_engine.catalog_display_names.config_loader.load',
                        lambda name: policy if name == 'catalog_single_names' else {'targets': []})
    monkeypatch.setattr('skin_engine.catalog_display_names.read_rows', lambda _: [])
    source = {'legacy_offer_candidates_linked': [{'legacy_product_id': 'old', 'old_offer_name': '세럼 기획',
              'single_product_name': '세럼', 'ordered_formula_tokens_equal': True}]}
    entry = {'product': {'product_id': 'old', 'name': '세럼 기획', 'verified_by_owner': True}}
    before = json.dumps(entry, ensure_ascii=False)
    projected = project_display_names([entry], source)
    assert projected['names']['old']['name'] == '세럼'
    assert projected['names']['old']['formula_version_confirmed'] is False
    assert json.dumps(entry, ensure_ascii=False) == before
    source['legacy_offer_candidates_linked'][0]['ordered_formula_tokens_equal'] = False
    assert project_display_names([entry], source)['rejected'] == ['old']


def test_cross_listing_label_fails_closed_when_formula_or_name_changes(monkeypatch):
    policy = {'version': 'test', 'names': [{'product_id': 'old', 'original_name': '세럼 50ml 기획',
        'single_name': '세럼 50ml', 'evidence': 'exact_formula_distinct_listing',
        'source_product_id': 'new', 'source_name': '세럼 50ml'}]}
    monkeypatch.setattr('skin_engine.catalog_display_names.config_loader.load',
                        lambda name: policy if name == 'catalog_single_names' else {'targets': []})
    monkeypatch.setattr('skin_engine.catalog_display_names.read_rows', lambda _: [])
    ingredients = [{'token_raw': x} for x in ('정제수', '글리세린', '1,2-헥산다이올', '판테놀')]
    old = {'product': {'product_id': 'old', 'name': '세럼 50ml 기획'}, 'ingredients_raw': ingredients}
    new = {'product': {'product_id': 'new', 'name': '세럼 50ml'}, 'ingredients_raw': list(ingredients)}
    report = {'legacy_offer_candidates_linked': []}
    assert project_display_names([old, new], report)['names']['old']['name'] == '세럼 50ml'
    new['ingredients_raw'] = ingredients[:-1] + [{'token_raw': '나이아신아마이드'}]
    assert project_display_names([old, new], report)['rejected'] == ['old']
