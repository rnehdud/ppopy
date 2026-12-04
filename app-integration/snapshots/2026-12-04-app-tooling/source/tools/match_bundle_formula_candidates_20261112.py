"""Find exact formula-array matches without merging product identities."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def tokens(entry):
    return tuple(str(x.get('token_raw') or '').strip() for x in entry.get('ingredients_raw', []))


def main():
    path = ROOT / 'build/catalog.json'
    raw = path.read_bytes()
    catalog = json.loads(raw)['products']
    report = json.loads((ROOT / 'build/sheet_catalog_projection_report.json').read_text())
    already = {x['legacy_product_id'] for x in report['legacy_offer_candidates_linked']}
    groups = defaultdict(list)
    for entry in catalog:
        product = entry['product']
        source = product.get('sheet_source')
        array = tokens(entry)
        if source and source['formula_projection_status'] == 'unverified_token_projection' and len(array) > 3:
            groups[array].append(product)
    matches = []
    for entry in catalog:
        product = entry['product']
        pid, name = product['product_id'], product['name']
        if product.get('sheet_source') or pid in already or not any(x in name for x in ('기획', '세트', '더블', '듀오')):
            continue
        array = tokens(entry)
        candidates = groups.get(array, []) if len(array) > 3 else []
        if not candidates:
            continue
        matches.append({'legacy_product_id': pid, 'original_offer_name': name,
            'ordered_tokens_sha256': sha256(json.dumps(array, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest(),
            'token_count': len(array), 'exact_ordered_raw_tokens_equal': True,
            'identity_version_and_volume_confirmed': False,
            'candidates': [{'product_id': x['product_id'], 'name': x['name'],
                            'brand': x.get('brand'), 'snapshot_sha256': x['sheet_source']['snapshot_sha256']}
                           for x in candidates]})
    out = ROOT / 'docs/launch_evidence/ledger/P3-A05-bundle-formula-candidates-20261112.json'
    out.write_text(json.dumps({'schema': 'bundle-exact-formula-candidates-v1',
        'catalog_sha256': sha256(raw).hexdigest(), 'matches': matches,
        'identity_auto_merged': False, 'owner_review_performed': False}, ensure_ascii=False, indent=2) + '\n')
    print('unlinked offers with exact-array candidates:', len(matches))


if __name__ == '__main__':
    main()
