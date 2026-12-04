"""Prepare source-preserving row data for a user-editable catalog workbook."""
import json
import re
from pathlib import Path

from skin_engine.catalog_build import read_rows, split_ingredients
from skin_engine.bundle_split import split_targets

ROOT = Path(__file__).resolve().parents[1]
OUT = Path('/tmp/skinanalysis-management-20261112/data.json')
COMPONENT_NAMES = {
    '웰라쥬-히알루로닉블루100앰플-01--component-01': ('웰라쥬 앰플', '웰라쥬 리얼 히알루로닉 블루 100 앰플 100ml'),
    '에스네이처-213171--component-01': ('에스네이처 토너', '에스네이처 아쿠아 오아시스 토너 300ml'),
    '에스네이처-202893--component-01': ('에스네이처 수분 젤크림 (원문 헤더 없음)', '에스네이처 아쿠아 오아시스 수분 젤크림 90ml'),
}


def main():
    catalog_document = json.loads((ROOT / 'build/catalog.json').read_text())
    catalog = catalog_document['products']
    display_names = catalog_document.get('single_product_display_names', {}).get('names', {})
    report = json.loads((ROOT / 'build/sheet_catalog_projection_report.json').read_text())
    links = {x['legacy_product_id']: x for x in report['legacy_offer_candidates_linked']}
    candidate_path = ROOT / 'docs/launch_evidence/ledger/P3-A05-bundle-formula-candidates-20261112.json'
    formula_candidates = ({x['legacy_product_id']: x for x in json.loads(candidate_path.read_text())['matches']}
                          if candidate_path.exists() else {})
    master = {r['product_id']: r for r in read_rows(ROOT / 'data/제품카탈로그_입력.xlsx')}
    rules = json.loads((ROOT / 'skin_engine/config/bundle_split_rules.json').read_text())
    split_links = {}
    for proposal in split_targets(master.values(), rules):
        if not proposal.exact_lossless or proposal.review_reasons:
            continue
        children = [master.get(component.proposed_product_id) for component in proposal.components]
        if all(child and split_ingredients(child['full_ingredients']) == split_ingredients(component.ingredient_text_raw)
               for child, component in zip(children, proposal.components)):
            split_links[proposal.parent_product_id] = children
    products = [['제품 ID', '원천 구분', '브랜드', '단품명', '원본 상품명', '분류', '제조업자', '책임판매업자', '전성분 상태', '단품 식별 상태', '전성분 근거 URL', '연결된 기존 제품 ID', '수정 메모']]
    formulas = [['제품 ID', '브랜드', '제품명', '전성분 원문', '원문 상태', '분리·대조 상태', '근거 URL', '수정 메모']]
    offers = [['판매 ID', '제품 ID', '제품명', '판매구성명', '구성유형', '개당용량', '용량단위', '동일제품개수', '정가_원', '판매가_원', '가격확인일', '가격근거URL', '구성확인상태', '메모', '원천 시트', '원천 행']]
    concentrations = [['제품 ID', '관측ID', '해당제_구성품명', '성분명원문', '표준성분명', '함량표기원문', '함량대상', '함량수치', '함량단위', '수치관계', '표기기준', '환산함량_pct', '환산근거', '확인상태', '근거URL', '근거파일명_위치', '원문위치', '확인시각', '근거SHA256', '확인주체_방식', '버전대조상태', '메모']]
    extras = [['제품 ID','제품명','pH표기원문','pH정보상태','SPF표시원문','PA표시원문','표시사용법','표시사용빈도','완제품시험항목','시험결과_조건','무향_무향료표시원문','추가정보근거URL','근거파일명_위치','추가정보확인일','메모','표시사용부위','표시사용량','헹굼여부','표시접촉시간','초기사용빈도','사용시주의사항원문','병용주의표시원문','보관방법표기','개봉후사용기간','사용기한표기','사용조건확인상태','항목별근거메모','용기_전달체표기']]
    bundles = [['기존 제품 ID','원본 기획상품명','단품명 후보','식별 상태','전성분 대조','연결 시트 제품 ID','전성분 원문','원래 가격_원','원래 용량','근거 URL','수정 메모']]
    for e in catalog:
        p = e['product']; pid = p['product_id']; source = p.get('sheet_source')
        name = p.get('name') or ''; brand = p.get('brand') or ''
        if source:
            raw = source.get('raw_formula_as_reported') or ''
            source_label = source['dataset']
            product_name = name
            formula_state = source.get('original_formula_status') or '미확인'
            identity = '버전·단품 확인 필요' if re.search(r'기획|세트|택\s*1', name) else '원천 단품명·버전 확인 필요'
            candidate_refs = ', '.join(x['legacy_product_id'] for x in p.get('legacy_offer_candidates', []))
            manufacturer = source.get('manufacturer_as_reported') or ''
            seller = source.get('responsible_seller_as_reported') or ''
            projection = source.get('formula_projection_status') or '미확인'
            for row in source.get('observations_by_tab', {}).get('사람_판매가격', []):
                d = row['data']
                offers.append([d.get(k) for k in ('판매ID',)] + [pid, name] + [d.get(k) for k in ('판매구성명','구성유형','개당용량','용량단위','동일제품개수','정가_원','판매가_원','가격확인일','가격근거URL','구성확인상태','메모')] + [source['dataset'], row['row']])
            for row in source.get('observations_by_tab', {}).get('성분함량_선택', []):
                d = row['data']; concentrations.append([pid] + [d.get(k) for k in concentrations[0][1:]])
            for row in source.get('observations_by_tab', {}).get('사람_추가정보', []):
                d = row['data']; extras.append([pid] + [d.get(k) for k in extras[0][1:]])
        else:
            r = master.get(pid, {}); raw = r.get('full_ingredients') or ''
            if not raw:
                raw = ', '.join(x.get('token_raw') or '' for x in e.get('ingredients_raw', []))
            source_label = '기존 카탈로그'
            is_offer = bool(re.search(r'기획|세트|더블|듀오', name))
            link = links.get(pid)
            product_name = link['single_product_name'] if link else ('' if is_offer else name)
            if pid in COMPONENT_NAMES and name == COMPONENT_NAMES[pid][0]:
                product_name = COMPONENT_NAMES[pid][1]
            display = display_names.get(pid, {})
            if display.get('evidence') in ('exact_formula_distinct_listing', 'archived_official_notice_exact', 'archived_automated_official_capture') and display.get('original_name') == name:
                product_name = display['name']
            formula_state = p.get('ingredient_status') or '미확인'
            identity = '동일 상품번호·전성분 배열 단품 후보' if link else ('단품 식별 필요' if is_offer else '기존 제품명')
            if display.get('evidence') == 'exact_formula_distinct_listing':
                identity = '단품 표시명 확인 · 제품 버전 미확정'
            elif display.get('evidence') == 'archived_official_notice_exact':
                identity = '공식 보관 고시 배열 일치 · 현행 버전 미확정'
            elif display.get('evidence') == 'archived_automated_official_capture':
                identity = '공식 보관 고시 배열 일치 · 현행 버전 미확정'
            if pid in split_links:
                identity = '구성품 원문 분리 확인·버전 확인 필요'
            candidate_refs = (link['source_product_id'] if link else
                              ', '.join(child['product_id'] for child in split_links.get(pid, [])) or
                              ', '.join(c['product_id'] for c in formula_candidates.get(pid, {}).get('candidates', [])) or
                              r.get('parent_product_id') or '')
            manufacturer = p.get('manufacturer') or ''; seller = ''
            projection = '기존 사람 입력 원문' if pid in master else '컴파일 토큰 재조합'
            if is_offer:
                offers.append(['LEGACY-' + pid, pid, product_name, name, '기존 기획상품', r.get('volume_ml'), '', '', '', p.get('price_krw'), '', p.get('source_url'), '구성 확인 필요', p.get('notes'), '기존 카탈로그', ''])
                comparison = ('정확 배열 일치·버전 미확정' if link else
                              '구성품 원문 무손실 재조립·자식 전성분 일치' if pid in split_links else
                              '공식 보관 고시 원문·순서 일치(2026-08-12)' if display.get('evidence') == 'archived_official_notice_exact' else
                              '공식 수집 원문·55성분 순서 일치(2026-09-06)' if display.get('evidence') == 'archived_automated_official_capture' else
                              '다른 출처와 전성분 배열 일치 · 제품·용량·버전 미확정' if pid in formula_candidates else '대조 필요')
                bundles.append([pid, name, product_name, identity, comparison, candidate_refs, raw, p.get('price_krw'), r.get('volume_ml'), p.get('source_url'), ''])
        url = p.get('source_url') or ''
        products.append([pid, source_label, brand, product_name, name, p.get('category'), manufacturer, seller, formula_state, identity, url, candidate_refs, ''])
        formulas.append([pid, brand, product_name or name, raw, formula_state, projection, url, ''])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    data = {'제품': products, '전성분': formulas, '판매구성': offers, '성분함량': concentrations,
            '추가정보': extras, '기획상품정리': bundles}
    OUT.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    print({name: len(rows)-1 for name, rows in data.items()})


if __name__ == '__main__':
    main()
