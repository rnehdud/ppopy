"""Find dictionary-supported tokenization candidates without asserting verification."""
from hashlib import sha256
import json
from pathlib import Path
import re

from skin_engine.catalog_build import normalize

ROOT = Path(__file__).resolve().parents[1]


def candidate(raw, terms):
    tokens = raw.split()
    if len(tokens) < 2 or any(re.search(r'[()\[\]{}%]', t) or normalize(t) not in terms for t in tokens):
        return None
    # A dictionary term spanning adjacent words makes the boundaries ambiguous.
    if any(normalize(''.join(tokens[i:j])) in terms
           for i in range(len(tokens)) for j in range(i + 2, len(tokens) + 1)):
        return None
    # Keep exact spelling and separators independently of the candidate tokens.
    spans = [(m.start(), m.end()) for m in re.finditer(r'\S+', raw)]
    if [raw[a:b] for a, b in spans] != tokens:
        raise ValueError('Lossless source span mismatch')
    return {'tokens': tokens, 'character_spans': spans}


def main():
    lexicon = ROOT / 'data/mfds_ingredient_lexicon.json'
    blob = lexicon.read_bytes()
    terms = set(json.loads(blob)['terms'])
    catalog = json.loads((ROOT / 'build/catalog.json').read_text())
    result = []
    for e in catalog['products']:
        p = e['product']
        source = p.get('sheet_source') or {}
        if source.get('formula_projection_status') != 'formula_tokenization_unconfirmed':
            continue
        raw = source['raw_formula_as_reported']
        proposed = candidate(raw, terms)
        result.append({'product_id': p['product_id'], 'source_snapshot_sha256': source['snapshot_sha256'],
                       'raw_sha256': sha256(raw.encode()).hexdigest(),
                       'dictionary_candidate': proposed, 'dictionary_match_uses_normalized_tokens': True,
                       'formula_verified': False, 'recommendation_eligibility_granted': False})
    out = ROOT / 'docs/launch_evidence/ledger/P3-A05-sheet-whitespace-candidates-20261112.json'
    payload = {'schema': 'whitespace-candidates-v1', 'lexicon_sha256': sha256(blob).hexdigest(),
               'method': 'unique whitespace boundaries with normalized independent dictionary terms; candidate only',
               'rows': result}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'rows': len(result), 'candidates': sum(bool(x['dictionary_candidate']) for x in result),
                      'output': str(out)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
