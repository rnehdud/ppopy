from copy import deepcopy
import json
from pathlib import Path

import pytest

from skin_engine.catalog_care_roles import classify, normalize, attach_profiles


def entry(tokens, *, name='제품', anchor=None, owner=None):
    return {'product': {'product_id':'test', 'name':name, 'category':'serum',
        'ingredient_status':'verified', 'normalized_ingredient_hash':'formula-a',
        'ingredient_count_effective':len(tokens), 'anchor_rank':anchor,
        'aha_role_owner_decision':owner}, 'product_ingredients':[],
        'ingredients_raw':[{'position':i, 'effective_position':i,
                            'name_raw':t, 'token_raw':t} for i,t in enumerate(tokens,1)]}


def test_citric_only_never_becomes_exfoliation_even_with_aha_name():
    result = classify(entry(['시트릭애씨드', '정제수'], name='AHA 토너'))
    assert result['citric_only']
    assert not result['care_roles']


def test_primary_acid_position_and_anchor_determine_actual_role():
    front = entry(['정제수', '락틱애씨드', '판테놀', '글리세린', '세라마이드', '소듐하이알루로네이트', '향료', '페녹시에탄올'], anchor=8)
    assert classify(front)['care_roles'] == ['aha_exfoliating']
    late = entry(['정제수', '판테놀', '향료', '페녹시에탄올', '락틱애씨드'], anchor=4)
    assert not classify(late)['care_roles']
    assert classify(late)['ingredient_matches']['aha'][0]['rank'] == 5


def test_explicit_purpose_preserves_low_position_acid_and_mandelic():
    assert classify(entry(['정제수', '향료', '만델릭애씨드'], name='만델릭 애시드 10% + HA'))['care_roles'] == ['aha_exfoliating']


def test_owner_negative_is_not_overridden_by_name_or_rank():
    row = entry(['락틱애씨드', '정제수'], name='각질 토너', owner={'active_aha_role':False})
    assert not classify(row)['care_roles']
    row['product']['aha_role_owner_decision']['active_aha_role'] = True
    assert classify(row)['role_evidence'][0]['basis'] == 'preserved_owner_role_decision'


def test_direct_low_concentration_not_promoted_by_rank():
    row = entry(['락틱애씨드', '정제수'])
    row['product_ingredients']=[{'ingredient_key':'aha','pct_value':0.1,'pct_basis':'active'}]
    assert not classify(row)['care_roles']


def test_exact_identities_not_uv_filter_fragrance_or_copper_salts():
    row = entry(['부틸옥틸살리실레이트','에칠헥실살리실레이트','벤질살리실레이트',
                 '카퍼글루코네이트','카퍼설페이트','트라이펩타이드-1','글리시레티닉애씨드'])
    assert not classify(row)['ingredient_matches']
    assert not classify(row)['care_roles']


def test_low_rank_retinol_and_copper_and_fullwidth_annotation():
    row = entry(['정제수','판테놀','향료','레티놀(0.1%)','카퍼트라이펩타이드-1(1％)'], anchor=3)
    assert classify(row)['care_roles'] == ['copper_peptide','retinoid']
    assert normalize('카퍼트라이펩타이드-1(1％)') == '카퍼트라이펩타이드1'


@pytest.mark.parametrize('name,tokens,roles', [
    ('바하 각질 토너',['살리실릭애씨드'],['bha_exfoliating']),
    ('모이스처 크림',['살리실릭애씨드'],[]),
    ('PHA 각질 토너',['글루코노락톤'],['pha_exfoliating']),
    ('LHA 각질 토너',['카프릴로일살리실릭애씨드'],['lha_exfoliating']),
    ('비타민C 세럼',['아스코빅애씨드','아스코빌글루코사이드'],['vitamin_c_derivative','vitamin_c_pure']),
    ('보습 크림',['레티닐팔미테이트'],[]),
])
def test_purpose_and_exact_ingredient_are_both_required(name,tokens,roles):
    assert classify(entry(tokens,name=name))['care_roles'] == roles


def test_unrelated_unknown_token_does_not_erase_exact_match_but_scope_conflict_blocks():
    row=entry(['정제수','레티놀','미등록표기'])
    row['product']['sheet_source']={'formula_projection_status':'unverified_token_projection'}
    result=classify(row,sheet_status='unconfirmed')
    assert result['care_roles']==['retinoid']
    assert not result['verified_formula_for_decision']
    assert not classify(row,sheet_status='conflict')['care_roles']
    row['product']['sheet_source']['formula_projection_status']='multiple_formula_scopes'
    assert not classify(row,sheet_status='unconfirmed')['care_roles']


def test_real_catalog_reproducible_original_unchanged_and_citric_excluded():
    entries=json.loads(Path('build/catalog.json').read_bytes())['products']
    sheets=json.loads(Path('skin_engine/config/member_sheet_catalog.json').read_bytes())
    before=deepcopy(entries); before_sheets=deepcopy(sheets)
    attach_profiles(entries,sheets)
    assert entries==before
    assert sheets==before_sheets
    profiles=[e['product']['care_profile'] for e in entries]
    assert all('aha_exfoliating' not in r['care_roles'] for r in profiles if r['citric_only'])
    mandelic=next(e['product'] for e in entries if e['product']['product_id']=='SHEET-SKINCARE-CRM-0150')
    assert 'aha_exfoliating' in mandelic['care_profile']['care_roles']
    copper=next(e['product'] for e in entries if '멀티-펩타이드 + 카퍼' in e['product']['name'])
    assert 'copper_peptide' in copper['care_profile']['care_roles']


def test_inline_enrichment_preserves_fields_and_is_atomic_on_mismatch():
    rows=[entry(['레티놀'])]
    original=deepcopy(rows)
    attach_profiles(rows,{})
    enriched=deepcopy(rows)
    assert rows[0]['product'].pop('care_profile')['care_roles']==['retinoid']
    assert rows==original
    sheet=entry(['레티놀']); sheet['product'].update(product_id='SHEET-TEST-X',sheet_source={})
    enriched.append(sheet)
    before=deepcopy(enriched)
    with pytest.raises(ValueError,match='identity'):
        attach_profiles(enriched,{'SHEET-TEST-X-v':{'name':'different'}})
    assert enriched==before


def test_registry_reads_inline_without_files_and_returns_copy(monkeypatch):
    from skin_engine.member_catalog import MemberCatalog
    registry=MemberCatalog.__new__(MemberCatalog)
    profile=classify(entry(['레티놀']))
    registry.products={'p':{'care_profile':profile},'old':{}}
    registry.active_ids={'p','old'}
    def no_io(*a,**kw):
        raise AssertionError('Profile access must not read a file')
    monkeypatch.setattr(Path,'read_bytes',no_io)
    monkeypatch.setattr(Path,'read_text',no_io)
    assert registry.care_profile('p')==profile
    registry.care_profile('p')['care_roles'].clear()
    assert registry.care_profile('p')['care_roles']==['retinoid']
    assert registry.care_profile('old') is None
    assert registry.care_profile('missing') is None


def test_sheet_adapter_checks_inline_formula_version():
    from skin_engine.member_sheet_catalog import _catalog_bytes
    version='a'*64; pid='SHEET-TEST-X-'+version[:16]
    row=dict(name='제품',brand='브랜드',category='serum',status='usable',text='정제수, 레티놀',features={},version=version,
             care_profile={'formula_version':version,'care_roles':['retinoid']})
    products,_=_catalog_bytes(json.dumps({pid:row}).encode(),b'{}')
    assert products[pid]['care_profile']==row['care_profile']
    row['care_profile']['formula_version']='b'*64
    with pytest.raises(ValueError,match='formula version'):
        _catalog_bytes(json.dumps({pid:row}).encode(),b'{}')


def test_legacy_adapter_preserves_original_version_when_field_is_added():
    from skin_engine.kb_preview.release_catalog import _parse_catalog
    compiled=json.loads(Path('build/catalog.json').read_bytes())
    legacy=next(e for e in compiled['products'] if not e['product'].get('sheet_source'))
    annotated=deepcopy(legacy)
    legacy['product'].pop('care_profile')
    def parse(e):
        return _parse_catalog(json.dumps({'products':[e]}).encode())[0][e['product']['product_id']]
    old=parse(legacy); new=parse(annotated)
    assert old['version']==new['version']
    assert new.pop('care_profile')==annotated['product']['care_profile']
    old['source'].pop('catalog_sha256');new['source'].pop('catalog_sha256')
    assert old==new


@pytest.mark.parametrize('token, name, expected', [
    ('나이아신아마이드(50,000ppm)', '크림', None),
    ('나이아신아마이드(50,001ppm)', '크림', 5.0001),
    ('나이아신아마이드(50,000,000ppb)', '크림', None),
    ('나이아신아마이드', '나이아신아마이드 5.0% 세럼', None),
    ('나이아신아마이드', '나이아신아마이드 10% + 징크 1%', 10),
    ('Niacinamide', '10% Niacinamide', 10),
    ('나이아신아마이드', '나이아신아마이드10 세럼 50ml', None),
    ('나이아신아마이드', '나이아신아마이드 트라넥삼산 13% 세럼', None),
    ('나이아신아마이드', '나이아신아마이드 12% 복합체', None),
    ('나이아신아마이드', '징크 10% 나이아신아마이드 세럼', None),
    ('나이아신아마이드(5%)', '나이아신아마이드 10% 세럼', None),
    ('나이아신아마이드(8%', '세럼', None),
])
def test_high_niacinamide_requires_unambiguous_direct_amount(token, name, expected):
    flag = classify(entry([token], name=name))['markers'].get('niacinamide_high')
    assert (flag['percent'] if flag else None) == expected


@pytest.mark.parametrize('raw, name, positive', [
    ('향료', '크림', True), ('향료*', '세럼', True), ('Parfum', '밤', True),
    ('Fragrance (Parfum)', '로션', True), ('라벤더오일', '로션', False),
    ('리날룰', '로션', False), ('정제수', '무향료 로션', False),
    ('향료', '향료 무첨가 로션', False),
])
def test_fragrance_positive_only(raw, name, positive):
    assert ('fragrance_present' in classify(entry([raw], name=name))['markers']) is positive


@pytest.mark.parametrize('indicator, notice, kind, cat, expected', [
    ('기능성', '화장품법에 따른 기능성 화장품 심사(또는 보고)를 필함', None, 'serum', []),
    ('해당', '미백/주름개선', '미백, 주름 개선', 'serum', ['미백','주름개선']),
    ('예', None, '여드름성 피부 완화', 'cleanser', ['여드름성 피부 완화']),
    ('기능성', '미백/주름개선', '미백', 'sunscreen', None),
    ('기능성', '미백/주름개선/자외선 차단', None, 'moisturizer', None),
    ('비해당', '해당 없음', None, 'serum', None),
    ('출처충돌', '화장품법에 따른 기능성 화장품 심사(또는 보고)를 필함', None, 'serum', None),
    (None, None, None, 'serum', None),
])
def test_functional_cosmetic_uses_product_label(indicator, notice, kind, cat, expected):
    row = entry(['나이아신아마이드(20%)'], name='미백 세럼')
    row['product'].update(category=cat, sheet_source={
        'dataset':'skincare', 'formula_projection_status':'unverified_token_projection',
        'basic_as_reported':{'기능성여부':indicator, '기능성표시근거원문':notice, '기능성종류':kind}})
    flag = classify(row, sheet_status='usable')['markers'].get('functional_cosmetic')
    assert (flag['types'] if flag else None) == expected


def test_labeled_vitamin_c_with_unknown_form_and_missing_ingredients():
    row = entry([], name='비타민 C 나이아신아마이드 10% 세럼')
    row['product']['sheet_source'] = {'formula_projection_status':'formula_missing'}
    profile = classify(row, sheet_status='missing')
    assert not profile['care_roles']
    assert profile['markers']['niacinamide_high']['percent'] == 10
    assert profile['markers']['vitamin_c_label_only']['source'] == 'product_name'
    assert not classify(row, sheet_status='conflict')['markers']
    both = classify(entry(['아스코빅애씨드(15%)*','아스코빌글루코사이드'], name='비타 씨 세럼'))
    assert both['care_roles'] == ['vitamin_c_derivative','vitamin_c_pure']
    assert 'vitamin_c_label_only' not in both['markers']


def test_bundle_parent_does_not_inherit_ingredient_marker_from_component():
    rows = [entry(['나이아신아마이드(10%)'], name='세트'), entry(['나이아신아마이드(10%)'])]
    rows[1]['product']['product_id'] = 'test--component-02'
    attach_profiles(rows, {})
    assert not rows[0]['product']['care_profile']['markers']
    assert rows[1]['product']['care_profile']['markers']['niacinamide_high']['percent'] == 10


def test_user_corrections_are_bound_to_product_and_formula():
    from skin_engine.config_loader import load
    policy = load('catalog_care_roles')
    row = entry(['아스코빅애씨드'])
    correction = policy['product_corrections']['피지오겔-243677']
    row['product'].update(product_id='피지오겔-243677', name=correction['name'],
                          normalized_ingredient_hash=correction['formula_sha256'])
    profile = classify(row)
    assert profile['care_labels'] == ['비타민C']
    assert profile['markers']['vitamin_c_declared']['percent'] == 6
    assert 'functional_cosmetic' not in profile['markers']
    row['product']['normalized_ingredient_hash'] = 'new-formula'
    with pytest.raises(ValueError, match='requires review'):
        classify(row)


def test_archived_notice_matches_url_not_filename_and_does_not_exclude_promotion(monkeypatch, tmp_path):
    from skin_engine.catalog_care_roles import _legacy_notice, _pdf_label
    import skin_engine.regulatory_notice as notices
    file = tmp_path / 'arbitrary.pdf'
    file.write_bytes(b'fixture')
    text = ('https://example.com?goodsNo=A000123\n제품 주요 사양 여드름성 피부 완화 기능성 화장품\n'
            '화장품법에 따라 기재해야 하는 모든 성분 정제수, 살리실릭애씨드\n'
            '기능성 화장품 식품의약품안전처 심사필 여부 화장품법에 따른 기능성 화장품 심사(또는 보고)를 필함\n')
    monkeypatch.setattr(notices, 'read_pdf_text', lambda _: text)
    monkeypatch.setattr(notices, 'resolve_snapshot_path', lambda *_: file)
    product = entry(['정제수'], name='클렌저 더블 기획')['product']
    product.update(source_snapshot='arbitrary.pdf', source_url='https://example.com?goodsNo=A000123')
    _pdf_label.cache_clear()
    notice = _legacy_notice(product, set())
    assert notice['goods_id'] == 'A000123'
    assert classify(dict(entry(['정제수']), product=product), pdf_evidence=notice)['markers']['functional_cosmetic']['types'] == ['여드름성 피부 완화']
    assert _legacy_notice(product, {'arbitrary.pdf'}) is None
    product['source_url'] = 'https://example.com?goodsNo=A000124'
    assert _legacy_notice(product, set()) is None
    product['source_url'] = 'https://example.com?goodsNo=A000123'
    text = text.replace('정제수, 살리실릭애씨드', '● 클렌저: 정제수 ● 크림: 글리세린')
    _pdf_label.cache_clear()
    assert _legacy_notice(product, set()) is None
    text = text.replace('● 클렌저: 정제수 ● 크림: 글리세린', '정제수')
    text = text.replace('화장품법에 따른 기능성 화장품 심사(또는 보고)를 필함', '해당사항 없음')
    _pdf_label.cache_clear()
    assert _legacy_notice(product, set()) is None
    _pdf_label.cache_clear()


def test_reported_five_rows_and_csv_separate_functional_from_ingredient():
    from tools.build_catalog_care_roles import csv_row
    products = json.loads(Path('build/catalog.json').read_bytes())['products']
    first = products[24]['product']
    assert first['product_id'] == '피지오겔-243677'
    assert csv_row(first)[2] == '비타민C'
    assert csv_row(first)[4] == ''
    assert '6%' in csv_row(first)[5]
    for row in (62, 72, 75, 76):
        product = products[row - 2]['product']
        assert csv_row(product)[4] == '여드름성 피부 완화'
        assert '사용자 정정' in csv_row(product)[5]


def test_separate_features_fragrance_functional_columns_without_losing_tags():
    from tools.build_catalog_care_roles import csv_row, CSV_HEADERS
    products = json.loads(Path('build/catalog.json').read_bytes())['products']
    assert CSV_HEADERS[2:5] == ['제품 특성', '향료', '기능성 여부']
    corrected = products[14]['product']
    assert corrected['product_id'] == '이니스프리-258877'
    assert csv_row(corrected)[2] == '레티놀'
    assert csv_row(corrected)[4] == '기능성(종류 미확인)'
    for item in products:
        product = item['product']; row = csv_row(product); profile = product['care_profile']
        assert len(row) == 7
        assert '향료' not in row[2]
        assert bool(row[3]) == ('fragrance_present' in profile['markers'])
        assert ('나이아신아마이드 5% 초과' in row[2]) == ('niacinamide_high' in profile['markers'])
        assert bool(row[4]) == ('functional_cosmetic' in profile['markers'])
        assert all(label in row[2] for label in profile['care_labels'])


def test_review_export_uses_sheet_names_without_merging_old_offer_formulas():
    from tools.build_catalog_care_roles import csv_row, review_products
    compiled = json.loads(Path('build/catalog.json').read_bytes())
    before = deepcopy(compiled)
    products = review_products(compiled)
    by_id = {p['product_id']: p for p in products}
    assert len(products) == 2927
    assert all(pid.startswith('SHEET-') for pid in by_id)
    for product in products:
        assert product['name'] == product['sheet_source']['basic_as_reported']['제품명'].strip()
    assert sum('단품명·구성 확인 필요' in csv_row(p)[5] for p in products) == 0
    for pid in ('SHEET-CLEANSER-CLN-0408', 'SHEET-CLEANSER-CLN-0419'):
        assert pid not in by_id
        entry = next(e for e in compiled['products'] if e['product']['product_id'] == pid)
        assert entry['product']['catalog_scope'] == 'multi_product_offer'
        assert entry['product']['sheet_source']['raw_formula_as_reported']
        assert not entry['ingredients_raw']
        assert not entry['product']['care_profile']['markers']
    retinol = by_id['SHEET-SKINCARE-CRM-0426']
    assert retinol['name'] == '이니스프리 레티놀 시카 모공 흔적 앰플 30ml'
    assert csv_row(retinol)[4] == '기능성(종류 미확인)'
    legacy = next(e['product'] for e in compiled['products'] if e['product']['product_id'] == '이니스프리-258877')
    assert legacy['normalized_ingredient_hash'] != retinol['normalized_ingredient_hash']
    vitamin = by_id['SHEET-SKINCARE-CRM-0505']
    assert csv_row(vitamin)[2] == '비타민C'
    assert '6%' in csv_row(vitamin)[5]
    assert not csv_row(vitamin)[4]
    for pid in ('SHEET-CLEANSER-CLN-0004','SHEET-CLEANSER-CLN-0441',
                'SHEET-CLEANSER-CLN-0218','SHEET-CLEANSER-CLN-0067'):
        assert csv_row(by_id[pid])[4] == '여드름성 피부 완화'
    assert compiled == before
