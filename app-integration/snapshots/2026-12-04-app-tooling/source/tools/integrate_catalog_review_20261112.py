"""Build a source-preserving catalog review view; never publishes or edits inputs."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'build/product-sheet-import/prepared-20261112.json'
LEGACY = ROOT / 'build/catalog.json'
OUT = ROOT / 'build/product-sheet-import/catalog-review-20261112.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    incoming = json.loads(SOURCE.read_text())
    original = json.loads(LEGACY.read_text())
    if incoming.get('production_enabled') is not False:
        raise ValueError('Only development imports are permitted')
    sheets = {p['key']: p for p in incoming['products']}
    candidates = defaultdict(list)
    for c in incoming['comparisons']:
        if c['existing_origin'] == 'build/catalog.json':
            candidates[c['existing_id']].append(c)
    legacy = []
    for entry in original['products']:
        p = entry['product']
        pid, name = p['product_id'], p['name']
        group = candidates[pid]
        # An importer match and exact ingredient sequence yield a naming candidate;
        # neither establishes a single SKU nor authorizes a merge.
        exact = [c for c in group if c['token_sequence_equal']]
        candidate = sheets[exact[0]['incoming']]['name'] if len(group) == len(exact) == 1 else None
        promotional = any(word in name for word in ('기획', '세트', '더블', '듀오'))
        if candidate and any(word in candidate for word in ('기획', '세트', '더블', '듀오')):
            candidate = None
        legacy.append({
            'key': 'legacy:' + pid,
            'original_entry': entry,
            'source_offer_name': name if promotional else None,
            'single_product_name_candidate': candidate if promotional else None,
            'name_status': ('candidate_requires_identity_version_check' if candidate else 'requires_single_product_review') if promotional else 'original_name',
            'candidate_sheet_links': group,
            'single_item_price_and_quantity': None if promotional else 'see_original_entry',
        })
    result = {
        'schema': 'catalog-source-preserving-review-v1',
        'scope': 'local review only; no release, production mapping or identity merge',
        'source_import_id': incoming['import_id'],
        'input_sha256': {'prepared': sha(SOURCE), 'legacy_catalog': sha(LEGACY)},
        'legacy_products': legacy,
        'sheet_products': incoming['products'],
        'formula_observations': incoming['formulas'],
        'offers': incoming['offers'],
        'concentrations': incoming['concentrations'],
        'join_issues': incoming['join_issues'],
        'comparisons': incoming['comparisons'],
        'source_manifests': incoming['source_manifests'],
        'production_enabled': False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n')
    counts = Counter(x['name_status'] for x in legacy)
    print(json.dumps({'legacy': len(legacy), 'sheet': len(sheets), 'name_status': counts,
                      'offers': len(incoming['offers']), 'concentrations': len(incoming['concentrations']),
                      'output': str(OUT), 'sha256': sha(OUT)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
