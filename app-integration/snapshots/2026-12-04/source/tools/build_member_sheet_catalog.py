"""Build the public-facts extension to the receipted 164-row member catalog, offline."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from skin_engine import product_sheet_import as importer
from skin_engine.kb_preview.evidence_pipeline import compare_sources
from skin_engine.sheet_catalog_projection import _load_source, _rows

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'skin_engine/config/member_sheet_catalog.json'
HISTORY = ROOT / 'skin_engine/config/member_sheet_catalog_history.json'
FEATURES = ('product.fragrance', 'product.essential_oils', 'product.salicylic_acid_presence')


def shared_label_text(row, formula, registry):
    """Permit label display only for the exact two observations reviewed for this SKU."""
    review = row.get('historical_field_review', {})
    comparison = review.get('comparison', {})
    identity = comparison.get('identity_check', {})
    other = review.get('other_observation', {})
    if (not formula or row['issues'] or formula['component_scope_unresolved']
            or not formula['validation']['passed'] or formula['validation']['unresolved_segments']
            or comparison.get('difference_types') != ['order']
            or not all(identity.get(k) is True for k in ('product', 'option', 'market'))
            or identity.get('formula_version') is False or identity.get('confirmed_distinct_versions')
            or not other.get('raw') or not importer.web_url(other.get('url'))):
        return None
    raw = formula['raw']
    other_raw = other['raw']
    if any(mark in raw or mark in other_raw for mark in ('…', '...', '이하 생략', '일부 생략')):
        return None
    actual = compare_sources(raw, other_raw, registry, identity)
    if (actual != comparison or actual['right_sha256'] != other.get('raw_sha256')
            or actual['quantity_differences'] or actual['left_only'] or actual['right_only']):
        return None
    return raw


def project(catalog=None):
    policy = importer.read(ROOT / 'skin_engine/config/sheet_catalog_projection.json')
    if catalog is None:
        catalog = importer.read(ROOT / 'build/catalog.json')['products']
    entries = {e['product']['product_id']: e['product'] for e in catalog}
    if not entries or len(catalog) != len(entries):
        raise ValueError('Expected nonempty distinct catalog IDs')
    registry, mapping = importer.registry(), importer.policy()
    importer.validate_registry(registry)
    old = importer.read(ROOT / 'data/kb_preview/cleanser_sheet_snapshot_20261105.json')
    reviews = importer.read(ROOT / 'skin_engine/kb_preview/source_reconciliation_v3.json')
    history = {r['data']['제품ID']: dict(basic_row=r['data'], review=reviews[r['data']['제품ID']])
               for r in _rows(old, '사람_기본') if r['data'].get('제품ID') in reviews}
    records = {}
    for dataset, spec in policy['sources'].items():
        snap = _load_source(dataset, spec)
        linked = defaultdict(lambda: defaultdict(list))
        for tab in ('사람_기본', '사람_추가정보'):
            for row in _rows(snap, tab):
                row['ref'].update(sheet_id=spec['source_id'], tab=tab, range=snap['tabs'][tab]['range'],
                                  snapshot_sha256=spec['sha256'])
                if importer.meaningful(row, 'basic' if tab == '사람_기본' else 'linked'):
                    linked[row['data'].get('제품ID')][tab].append(row)
        for local_id, groups in linked.items():
            basic = groups.pop('사람_기본', [])
            if not basic:
                continue
            base = f'SHEET-{dataset.upper()}-{local_id}'
            product = entries[base]
            src = product['sheet_source']
            if (len(basic) != 1 or src['snapshot_sha256'] != spec['sha256']
                    or src['source_row'] != basic[0]['ref']['row']
                    or src['spreadsheet_id'] != spec['source_id'] or src['source_product_id'] != local_id):
                raise ValueError(f'Mismatched source identity: {base}')
            row, formulas = importer.prepare_product(snap, local_id, basic, groups, registry, mapping,
                                                     history if dataset == 'cleanser' else None)
            formula = formulas[0] if len(formulas) == 1 else None
            raw = src['raw_formula_as_reported']
            if (formula and formula['raw'] != raw) or row['name'].strip() != product['name']:
                raise ValueError(f'Catalog and source observations disagree: {base}')
            facts = row['kb_facts']
            if row['state'] == 'conflicting' or any(facts[k]['state'] == 'conflicting' for k in FEATURES):
                status = 'conflict'
            elif not formula or not importer.present(raw, mapping):
                status = 'missing'
            elif (not formula['feature_eligible'] or not formula['validation']['passed']
                  or formula['component_scope_unresolved'] or src['formula_projection_status'] in ('formula_tokenization_unconfirmed', 'multiple_formula_scopes')):
                status = 'unconfirmed'
            else:
                status = 'usable'
            fields = {k: facts[k]['value'] for k in FEATURES if status == 'usable' and facts[k]['state'] == 'known'}
            record = dict(name=product['name'], brand=product['brand'], category=product['category'],
                          status=status, text=raw if status == 'usable' or (status == 'unconfirmed' and formula
                              and not formula['component_scope_unresolved'] and formula['validation']['passed']
                              and src['formula_projection_status'] == 'unverified_token_projection') else None, features=fields)
            # Full observation digest changes even when a withheld formula changes.
            revision = importer.digest([base, record, basic[0]['data'].get('제품버전표기'),
                                        formula['raw_sha256'] if formula else None,
                                        basic[0]['data'].get('제품_전성분근거URL')])
            if status == 'conflict':
                shared = shared_label_text(row, formula, registry)
                if shared:
                    record.update(status='shared_label', text=shared)
            records[base + '-' + revision[:16]] = dict(**record, version=revision)
    expected = {k for k in entries if k.startswith('SHEET-')}
    if not expected or len(records) != len(expected) or {k.rsplit('-', 1)[0] for k in records} != expected:
        raise ValueError('Incomplete catalog projection')
    from skin_engine.catalog_care_roles import attach_profiles
    attach_profiles(catalog, records)
    return records


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    compiled = importer.read(ROOT / 'build/catalog.json')
    records = project(compiled['products'])
    data = (json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode()
    if args.check:
        if OUTPUT.read_bytes() != data:
            raise SystemExit('Committed catalog differs from source projection')
    else:
        previous = importer.read(OUTPUT) if OUTPUT.exists() else {}
        history = importer.read(HISTORY) if HISTORY.exists() else {}
        for key, row in previous.items():
            if key not in records:
                if key in history and history[key] != row:
                    raise ValueError('Historical version changed')
                history[key] = row
        for key in records.keys() & history.keys():
            if history[key] != records[key]:
                raise ValueError('Active version disagrees with history')
            del history[key]
        HISTORY.write_text(json.dumps(history, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
        OUTPUT.write_bytes(data)
    from tools.build_routine_schedule_roles import sync
    sync(importer.read(ROOT / 'build/catalog.json')['products'], records, check=args.check)
    from tools.build_catalog_care_roles import sync as sync_care_roles
    sync_care_roles(compiled, records, check=args.check)
    from tools.build_canonical_catalog import sync as sync_canonical
    sync_canonical(check=args.check)
    print(len(records), Counter(r['status'] for r in records.values()), len(data), hashlib.sha256(data).hexdigest())
