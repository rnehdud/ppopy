"""Generate reproducible synthetic routine inputs from real catalog products."""
import argparse
import hashlib
import json
from pathlib import Path
import random

from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT


def generate(catalog, *, count=20, size=4, seed=42):
    if not 1 <= count <= 10000 or not 1 <= size <= min(12, len(catalog.products)):
        raise ValueError('Use count 1–10000 and size 1–12, within the available catalog')
    rng = random.Random(seed)
    pool = sorted(catalog.products)
    for i in range(count):
        yield {
            'request_id': f'synthetic-{catalog.version[:12]}-{seed}-{size}-{i+1}',
            'goal': rng.choice(['review', 'comfort', 'combination', 'detail']),
            'deployment_context': 'synthetic_test',
            'products': [dict(product_id=pid, version=catalog.products[pid]['version'],
                              schedule=rng.choice(['morning', 'evening', 'both']))
                         for pid in rng.sample(pool, size)],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog-root', type=Path, default=DEFAULT_CATALOG_ROOT)
    parser.add_argument('--count', type=int, default=20)
    parser.add_argument('--size', type=int, default=4)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--output', type=Path, default=Path('outputs/synthetic-routines.jsonl'))
    args = parser.parse_args()
    catalog = Catalog(args.catalog_root)
    try:
        rows = list(generate(catalog, count=args.count, size=args.size, seed=args.seed))
    except ValueError as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    # Explicit output; refuse to overwrite an existing dataset accidentally.
    with args.output.open('x', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True)+'\n')
    manifest = dict(kind='synthetic_routine_inputs', catalog_sha256=catalog.version,
                    seed=args.seed, count=args.count, products_per_routine=args.size,
                    personal_records=False, observations_generated=False,
                    clinical_reference_labels=False,
                    dataset_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest())
    args.output.with_suffix('.manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(f'Wrote {len(rows)} synthetic routine inputs to {args.output}')


if __name__ == '__main__':
    main()
