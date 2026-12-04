"""Enrich existing catalog product fields offline; no separate purpose catalog."""
import argparse
from collections import Counter
from copy import deepcopy
import csv
import json
import re
from pathlib import Path

from skin_engine.catalog_care_roles import attach_profiles

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'build/catalog.json'
MEMBER = ROOT / 'skin_engine/config/member_sheet_catalog.json'

CSV_HEADERS = ['제품ID', '제품명', '제품 특성', '향료', '기능성 여부', '확인 근거', '전성분 확인 상태']
SOURCE_LABELS = {
    'verified': '확인됨',
    'usable': '원문 확인됨',
    'unconfirmed': '일부 미확인',
    'conflict': '출처 충돌',
    'missing': '전성분 미확인',
    'shared_label': '출처 간 순서 차이',
}
AMOUNT_SOURCES = {
    'ingredient_list': '전성분 표기',
    'product_name': '제품명 표기',
    'manufacturer_declared': '제조사 명시 함량',
    'functional_report': '기능성 보고 함량',
}


def review_products(compiled):
    """Review current sheet product records, not the old commerce-offer archive.

    Runtime IDs and their historical observations remain in the same catalog.
    This selection changes only the CSV view; it is not cross-version merging.
    """
    return [entry['product'] for entry in compiled['products']
            if entry['product'].get('sheet_source') is not None
            and entry['product'].get('catalog_scope') != 'multi_product_offer']


def csv_row(product):
    profile = product['care_profile']
    markers = profile['markers']
    features = list(profile['care_labels'])
    evidence = []
    if product.get('sheet_source') is not None and re.search(r'기획|세트|증정', product['name']):
        evidence.append('단품명·구성 확인 필요: 시트 원문에 기획/세트 표기가 남아 있음')
    for role in profile['role_evidence']:
        ingredients = ', '.join(dict.fromkeys(hit['ingredient'] for hit in role['matches']))
        basis = role['basis']
        if basis == 'existing_aha_rank_and_anchor_policy':
            positions = ', '.join(f"{hit['ingredient']} {hit['rank']}/{hit['total']}번째"
                                  for hit in role['matches'])
            evidence.append(f'각질관리 판단에 사용한 전성분 순서 ({positions})')
        elif basis == 'product_name_and_exact_ingredient':
            evidence.append(f'제품명과 전성분의 {ingredients} 확인')
        elif basis == 'preserved_owner_role_decision':
            evidence.append(f'각질관리 용도 확인 기록 및 전성분의 {ingredients}')
        elif basis == 'declared_active_concentration':
            evidence.append(f'명시된 활성 성분 함량 및 전성분의 {ingredients}')
        elif basis == 'user_confirmed_product_concentration':
            evidence.append(f'사용자 확인 함량 및 전성분의 {ingredients}')
        else:
            evidence.append(f'전성분의 {ingredients} 확인')
    if 'fragrance_present' in markers:
        evidence.append(f"전성분의 {markers['fragrance_present']['ingredient']} 확인")
    if 'niacinamide_high' in markers:
        features.append('나이아신아마이드 5% 초과')
        amount = markers['niacinamide_high']
        sources = ', '.join(dict.fromkeys(AMOUNT_SOURCES[item['source']] for item in amount['evidence']))
        evidence.append(f"나이아신아마이드 {amount['percent']:g}% ({sources})")
    if 'vitamin_c_label_only' in markers:
        evidence.append('제품명에 비타민C 표시')
    if 'vitamin_c_declared' in markers:
        evidence.append(f"비타민C {markers['vitamin_c_declared']['percent']:g}% (사용자 확인)")
    functional = markers.get('functional_cosmetic')
    functional_label = ''
    if functional:
        functional_label = ', '.join(functional['types']) or '기능성(종류 미확인)'
        if functional['source'] == 'user_confirmation':
            evidence.append('기능성 표시: 사용자 정정 (2026-12-01)')
            if functional.get('archived_notice'):
                evidence.append('보관된 상품 고시의 기능성 표시 확인')
        else:
            evidence.append('제품별 기능성 표시 확인')
    elif (profile.get('product_correction') or {}).get('functional') is False:
        evidence.append('비기능성 제품 (사용자 확인)')
    return [product['product_id'], product['name'], ', '.join(dict.fromkeys(features)),
            '향료 함유' if 'fragrance_present' in markers else '',
            functional_label, '\n'.join(dict.fromkeys(evidence)), SOURCE_LABELS[profile['source_status']]]


def sync(compiled, sheets, *, check=False):
    compiled, sheets = deepcopy(compiled), deepcopy(sheets)
    attach_profiles(compiled['products'], sheets)
    if check:
        if json.loads(CATALOG.read_bytes()) != compiled or json.loads(MEMBER.read_bytes()) != sheets:
            raise ValueError('Inline care profiles differ from source catalog')
    else:
        CATALOG.write_text(json.dumps(compiled, ensure_ascii=False, indent=2) + '\n')
        MEMBER.write_text(json.dumps(sheets, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
    return compiled


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--csv', type=Path)
    args = parser.parse_args()
    compiled = json.loads(CATALOG.read_bytes())
    sheets = json.loads(MEMBER.read_bytes())
    result = sync(compiled, sheets, check=args.check)
    products = [entry['product'] for entry in result['products']]
    profiles = [p['care_profile'] for p in products]
    if args.csv:
        reviewed = review_products(result)
        if not reviewed:
            raise ValueError('No sheet product records available for the review CSV')
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(CSV_HEADERS)
            for product in reviewed:
                writer.writerow(csv_row(product))
    print(json.dumps({'products':len(products), 'review_csv_products':len(review_products(result)),
        'mapped_products':sum(bool(r['care_roles']) for r in profiles),
        'markers': dict(Counter(k for r in profiles for k in r['markers'])),
        'vitamin_c_products': sum(bool({'vitamin_c_pure','vitamin_c_derivative'}.intersection(r['care_roles']))
                                  or 'vitamin_c_label_only' in r['markers'] for r in profiles),
        'roles':dict(Counter(role for r in profiles for role in r['care_roles'])),
        'citric_only':sum(r['citric_only'] for r in profiles)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
