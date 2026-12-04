"""Record curated, evidence-bound display names for matched legacy offers."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PAIRS = {
 '라운드랩-137180': 'SHEET-SKINCARE-CRM-0067',
 '파티온-219609': 'SHEET-SKINCARE-CRM-0562',
 '토리든-258297': 'SHEET-SKINCARE-CRM-0496',
 '에스트라-261864': 'SHEET-SKINCARE-CRM-0026',
 '비플레인-260522': 'SHEET-CLEANSER-CLN-0001',
 '제로이드-255984': 'SHEET-CLEANSER-CLN-0441',
 '에스네이처-190494': 'SHEET-CLEANSER-CLN-0430',
 '구달-219553': 'SHEET-SUNSCREEN-SUN-0012',
 '제로이드-253724': 'SHEET-SUNSCREEN-SUN-0394',
 '달바-200614': 'SHEET-SUNSCREEN-SUN-0111',
 '비플레인-249802': 'SHEET-SUNSCREEN-SUN-0238',
}


def main():
    path = ROOT / 'skin_engine/config/catalog_single_names.json'
    data = json.loads(path.read_text())
    evidence = json.loads((ROOT / 'docs/launch_evidence/ledger/P3-A05-bundle-formula-candidates-20261112.json').read_text())
    by_id = {x['legacy_product_id']: x for x in evidence['matches']}
    text = (ROOT / 'frontend/src/catalogSingleProductNames.ts').read_text()
    mapping = {json.loads(a): json.loads(b) for a, b in re.findall(r'^\s*(".*?"): (".*?"),$', text, re.M)}
    existing = {x['product_id'] for x in data['names']}
    for pid, source_id in PAIRS.items():
        row = by_id[pid]
        sources = [x for x in row['candidates'] if x['product_id'] == source_id]
        if len(sources) != 1 or row['original_offer_name'] not in mapping:
            raise ValueError('Missing exact reviewed evidence: ' + pid)
        if pid not in existing:
            data['names'].append({'product_id': pid, 'original_name': row['original_offer_name'],
                'single_name': mapping[row['original_offer_name']], 'evidence': 'exact_formula_distinct_listing',
                'source_product_id': source_id, 'source_name': sources[0]['name']})
    notices = json.loads((ROOT / 'docs/launch_evidence/ledger/P3-A05-three-official-notice-recheck-20261112.json').read_text())
    for row in notices['results']:
        pid = row['product_id']
        if row['legacy_name'] not in mapping or not row['exact_ordered_sequence_found_in_notice']:
            raise ValueError('Missing official notice evidence: ' + pid)
        if pid not in existing:
            data['names'].append({'product_id': pid, 'original_name': row['legacy_name'],
                'single_name': mapping[row['legacy_name']], 'evidence': 'archived_official_notice_exact'})
    capture_path = ROOT / 'docs/launch_evidence/ledger/P3-A05-numbuzin-28-bundle-recheck-20261112.json'
    capture = json.loads(capture_path.read_text())
    if capture['legacy_name'] not in mapping or mapping[capture['legacy_name']] != capture['single_name']:
        raise ValueError('Missing captured official source mapping')
    if capture['product_id'] not in existing:
        from hashlib import sha256
        data['names'].append({'product_id': capture['product_id'], 'original_name': capture['legacy_name'],
            'single_name': capture['single_name'], 'evidence': 'archived_automated_official_capture',
            'evidence_sha256': sha256(capture_path.read_bytes()).hexdigest()})
    data['version'] = '2026-11-12-4'
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    print('display labels:', len(data['names']))


if __name__ == '__main__':
    main()
