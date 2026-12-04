"""Recheck the previously approved component split against unchanged master rows."""
from hashlib import sha256
import json
from pathlib import Path

from skin_engine.bundle_split import split_targets
from skin_engine.catalog_build import read_rows, split_ingredients

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / 'data/제품카탈로그_입력.xlsx'
OUT = ROOT / 'docs/launch_evidence/ledger/P3-A05-bundle-child-recheck-20261112.json'


def main():
    approval = json.loads((ROOT / 'docs/launch_evidence/ledger/p1a07_bundle_child_approval.json').read_text())
    actual_hash = sha256(MASTER.read_bytes()).hexdigest()
    if actual_hash != approval['master_postapply_sha256'] or approval['apply_state'] != 'applied_verified':
        raise ValueError('Master or prior application differs from approved evidence')
    rows = read_rows(MASTER)
    by_id = {r['product_id']: r for r in rows}
    config = json.loads((ROOT / 'skin_engine/config/bundle_split_rules.json').read_text())
    results = []
    for split in split_targets(rows, config):
        if not split.exact_lossless or split.review_reasons:
            raise ValueError('Original bundle no longer splits losslessly: ' + split.parent_product_id)
        items = []
        for part in split.components:
            child = by_id[part.proposed_product_id]
            if split_ingredients(child['full_ingredients']) != split_ingredients(part.ingredient_text_raw):
                raise ValueError('Child formula differs: ' + part.proposed_product_id)
            items.append({'product_id': child['product_id'], 'name': child['name'], 'component_label': part.label,
                          'ingredient_raw_sha256': sha256(child['full_ingredients'].encode()).hexdigest(),
                          'exact_ordered_tokens_match': True})
        results.append({'parent_id': split.parent_product_id, 'original_reassembles_exactly': True,
                        'components': items, 'current_market_version_confirmed': False})
    payload = {'schema': 'bundle-children-recheck-v1', 'master_sha256': actual_hash,
               'prior_approval': 'docs/launch_evidence/ledger/p1a07_bundle_child_approval.json',
               'human_reviews_performed_now': 0, 'current_market_version_verified': False,
               'results': results}
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    print('parent bundles:', len(results), 'child formulas:', sum(len(x['components']) for x in results))


if __name__ == '__main__':
    main()
