"""Reconcile one stored official fact capture with the exact legacy formula."""
from hashlib import sha256
import json
from pathlib import Path

from skin_engine.catalog_build import normalize, read_rows, split_ingredients

ROOT = Path(__file__).resolve().parents[1]


def main():
    capture_path = ROOT / 'build/public_fact_pipeline/numbuzin/batch-000022/official-numbuzin-auto-28.json'
    capture_bytes = capture_path.read_bytes()
    capture = json.loads(capture_bytes)
    candidates = capture['candidates']
    if len(candidates) != 1:
        raise ValueError('Expected exactly one source candidate')
    c = candidates[0]
    facts = c['facts']
    if (c['ingredient_source_type'] != 'official_brand_public_factual' or c['warnings']
            or facts['product_name'] != '1번 판토텐산 액티브업 수딩세럼 50ml'
            or facts['volume_or_weight'] != '50ml' or facts['full_ingredients'] != c['raw_ingredient_text']):
        raise ValueError('Source scope or facts differ')
    master = ROOT / 'data/제품카탈로그_입력.xlsx'
    row = next(x for x in read_rows(master) if x['product_id'] == '넘버즈인-207225')
    left = split_ingredients(row['full_ingredients'])
    right = split_ingredients(c['raw_ingredient_text'])
    if len(left) != 55 or left != right:
        raise ValueError('Ordered exact formula mismatch')
    lexicon_path = ROOT / 'data/mfds_ingredient_lexicon.json'
    terms = set(json.loads(lexicon_path.read_text())['terms'])
    unknown = [item for item in right if normalize(item) not in terms]
    if unknown:
        raise ValueError('Independent lexicon check requires review')
    out = ROOT / 'docs/launch_evidence/ledger/P3-A05-numbuzin-28-bundle-recheck-20261112.json'
    result = {'product_id': row['product_id'], 'legacy_name': row['name'],
        'single_name': '넘버즈인 1번 판토텐산 액티브업 수딩세럼 50ml',
        'source_capture': str(capture_path.relative_to(ROOT)), 'source_capture_sha256': sha256(capture_bytes).hexdigest(),
        'source_url': c['ingredient_source_url'], 'source_obtained_at': c['source_obtained_at'],
        'response_body_sha256': c['response_body_sha256'], 'source_product_name': facts['product_name'],
        'source_volume': facts['volume_or_weight'], 'ordered_token_count': len(right),
        'ordered_tokens': right, 'exact_ordered_tokens_equal': True, 'dictionary_unmatched_raw_tokens': [],
        'dictionary_sha256': sha256(lexicon_path.read_bytes()).hexdigest(),
        'master_sha256': sha256(master.read_bytes()).hexdigest(),
        'legacy_raw_sha256': sha256(row['full_ingredients'].encode()).hexdigest(),
        'current_market_version_confirmed': False, 'new_owner_attestation': False,
        'recommendation_eligibility_granted': False}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print('exact ordered tokens:', len(right), 'dictionary gaps:', len(unknown))


if __name__ == '__main__':
    main()
