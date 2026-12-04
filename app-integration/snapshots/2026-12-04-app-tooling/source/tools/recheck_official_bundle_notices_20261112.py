"""Recheck three saved official notice pages without changing source decisions."""
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from pypdf import PdfReader
from skin_engine.catalog_build import normalize, read_rows, split_ingredients
from tools.source_compare import discover_official_files, _compact_text

ROOT = Path(__file__).resolve().parents[1]
SPEC = {
 '닥터지-255752': (1, '7d7c82087cb6c9b6bd9967a633325bab1c98b468495b821b5dce9dc742e14a73', '70ml'),
 '넘버즈인-189837': (31, '7993888c2f9cdb0b9ab80d8850d86bed75f28f1197e0f9a5498b4e0ed4eec83b', '30ml'),
 '썸바이미-216574': (16, '534a6dab7a62773d4250785552acdd815427af7ecd2fc78ece9fe404e11aa598', '150ml'),
}


def main():
    master = ROOT / 'data/제품카탈로그_입력.xlsx'
    rows = {x['product_id']: x for x in read_rows(master)}
    files = discover_official_files()
    lexicon_path = ROOT / 'data/mfds_ingredient_lexicon.json'
    lexicon = set(json.loads(lexicon_path.read_text())['terms'])
    results = []
    for pid, (page, expected_hash, volume) in SPEC.items():
        paths = files[pid]
        if len(paths) != 1 or sha256(paths[0].read_bytes()).hexdigest() != expected_hash:
            raise ValueError('Official snapshot hash mismatch: ' + pid)
        raw = rows[pid]['full_ingredients']
        text = unicodedata.normalize('NFC', PdfReader(str(paths[0])).pages[page - 1].extract_text() or '')
        compact = _compact_text(text)
        if _compact_text(raw) not in compact or '모든성분' not in compact:
            raise ValueError('Source notice or ordered sequence missing: ' + pid)
        if volume not in re.sub(r'\s+', '', text).lower():
            raise ValueError('Exact size missing: ' + pid)
        ingredients = split_ingredients(raw)
        results.append({'product_id': pid, 'legacy_name': rows[pid]['name'], 'official_page': page,
            'official_snapshot': str(paths[0].relative_to(ROOT)), 'official_sha256': expected_hash,
            'legacy_raw_sha256': sha256(raw.encode()).hexdigest(), 'ordered_token_count': len(ingredients),
            'exact_ordered_sequence_found_in_notice': True, 'size_as_reported': volume,
            'dictionary_unmatched_raw_tokens': [t for t in ingredients if normalize(t) not in lexicon],
            'historical_capture_date': '2026-08-12', 'current_market_version_confirmed': False,
            'verified_by_owner_newly': False})
    out = ROOT / 'docs/launch_evidence/ledger/P3-A05-three-official-notice-recheck-20261112.json'
    out.write_text(json.dumps({'schema': 'official-notice-recheck-v1',
        'master_sha256': sha256(master.read_bytes()).hexdigest(),
        'dictionary_sha256': sha256(lexicon_path.read_bytes()).hexdigest(), 'results': results},
        ensure_ascii=False, indent=2) + '\n')
    print([(x['product_id'], x['ordered_token_count'], len(x['dictionary_unmatched_raw_tokens'])) for x in results])


if __name__ == '__main__':
    main()
