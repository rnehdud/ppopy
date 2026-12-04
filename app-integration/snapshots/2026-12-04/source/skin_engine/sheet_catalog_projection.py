"""Add source-linked sheet records to a local catalog without granting verification."""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from . import config_loader
from .catalog_build import build_product, split_ingredients, normalize

ROOT = Path(__file__).resolve().parent.parent


def _rows(snapshot, tab):
    table = snapshot['tabs'].get(tab)
    if not table or not table['values']:
        return []
    header = table['values'][0]
    if any(not name for name in header) or len(header) != len(set(header)):
        raise ValueError('Invalid source header: ' + tab)
    result = []
    for number, row in enumerate(table['values'][1:], 2):
        if not any(value not in (None, '') for value in row):
            continue
        result.append({'data': {name: row[i] if i < len(row) else None for i, name in enumerate(header)},
                       'unheaded_cells': [{'column_1based': i + 1, 'value': value}
                                          for i, value in enumerate(row)
                                          if i >= len(header) and value not in (None, '')],
                       'ref': {'row': number}})
    return result


def _load_source(dataset, spec):
    path = ROOT / spec['path']
    blob = path.read_bytes()  # missing or modified source must fail closed
    if hashlib.sha256(blob).hexdigest() != spec['sha256']:
        raise ValueError('Sheet catalog source hash mismatch: ' + dataset)
    snap = json.loads(blob)
    window = snap.get('read_window', {})
    fixed = window.get('modified_time_unchanged') is True
    if not fixed and window.get('method') == 'two_chrome_exports_equal_values':
        recheck_blob = (ROOT / window['recheck_path']).read_bytes()
        recheck = json.loads(recheck_blob)
        fixed = (hashlib.sha256(recheck_blob).hexdigest() == window.get('recheck_sha256')
                 and recheck.get('source_id') == spec['source_id']
                 and recheck.get('read_only') is True
                 and {k: v['values'] for k, v in snap['tabs'].items()}
                 == {k: v['values'] for k, v in recheck['tabs'].items()})
    if (snap.get('dataset') != dataset or snap.get('source_id') != spec['source_id']
            or snap.get('read_only') is not True or not fixed):
        raise ValueError('Sheet catalog source capture is not fixed: ' + dataset)
    # Preserve the pinned capture; apply only individually audited cell revisions.
    # These are corrections to this source, not a second product catalog.
    reviews = spec.get('reviewed_rows', {})
    if reviews:
        table = snap['tabs']['사람_기본']['values']
        header = table[0]
        seen = set()
        for row in table[1:]:
            pid = row[header.index('제품ID')] if row else None
            review = reviews.get(pid)
            if review is None:
                continue
            name_index = header.index('제품명')
            raw_index = header.index('전성분원문')
            if (pid in seen or row[name_index] != review['original_name']
                    or hashlib.sha256(str(row[raw_index]).encode()).hexdigest() != review['raw_sha256']):
                raise ValueError('Reviewed sheet row no longer matches: ' + str(pid))
            evidence = ROOT / review['evidence_path']
            if hashlib.sha256(evidence.read_bytes()).hexdigest() != review['evidence_sha256']:
                raise ValueError('Reviewed sheet evidence hash mismatch: ' + str(pid))
            if review.get('single_name'):
                row[name_index] = review['single_name']
            seen.add(pid)
        if seen != set(reviews):
            raise ValueError('Reviewed sheet rows missing: ' + dataset)
    return snap


def _category(dataset, basic, extras, policy):
    categories = policy['categories'][dataset]
    explicit = categories.get(str(basic.get('제품유형') or '').strip(), categories.get('*'))
    if explicit:
        return explicit
    if dataset == 'sunscreen':
        # SPF value must be explicitly present; a category name or a set offer is
        # not evidence for an unlabelled neighbouring product.
        for row in extras:
            value = str(row['data'].get('SPF표시원문') or '')
            if re.fullmatch(r'(?i)(?:SPF\s*)?\d+(?:\.\d+)?\+?', value.strip()):
                return policy['sunscreen_category_when_spf_reported']
    return None


def append_sheet_catalog(products, context, policy=None):
    """Return new products and a report; sources never confer owner/PASS status.

    Only the source row's own formula is compiled. Different source IDs and old
    catalog IDs stay separate, and set prices and quantities are never copied.
    """
    policy = policy or config_loader.load('sheet_catalog_projection')
    if policy['production_publishing_enabled'] is not False:
        raise ValueError('Sheet catalog projection has no production authorization')
    if not policy['enabled_for_local_catalog_build']:
        return products, {'enabled': False}
    result = list(products)
    ids = {p['product']['product_id'] for p in products}
    counts, deferred = Counter(), []
    by_goods = defaultdict(set)
    sheet_entries = {}
    for dataset, spec in policy['sources'].items():
        snap = _load_source(dataset, spec)
        basics = defaultdict(list)
        extras = defaultdict(list)
        observations = defaultdict(lambda: defaultdict(list))
        for r in _rows(snap, '사람_기본'):
            if r['data'].get('제품명') or r['data'].get('전성분원문'):
                basics[str(r['data'].get('제품ID') or '').strip()].append(r)
        for tab in ('사람_추가정보', '사람_판매가격', '성분함량_선택', 'AI_전성분추출'):
            for r in _rows(snap, tab):
                source_id = str(r['data'].get('제품ID') or '').strip()
                if tab == '사람_추가정보':
                    extras[source_id].append(r)
                id_fields = {'제품ID', '판매ID', '관측ID', '제품명', '제품명_자동참조'}
                if source_id and (r['unheaded_cells'] or any(
                        value not in (None, '') for key, value in r['data'].items() if key not in id_fields)):
                    observations[source_id][tab].append({'row': r['ref']['row'], 'data': r['data'],
                                                          'unheaded_cells': r['unheaded_cells']})
        source_goods = defaultdict(set)
        for row in _rows(snap, '사람_판매가격'):
            data = row['data']
            for field in ('가격근거URL', '올리브영상품번호'):
                match = re.search(r'(?i)A\d{12}', str(data.get(field) or ''))
                if match:
                    source_goods[str(data.get('제품ID') or '').strip()].add(match.group().upper())
        for source_id, rows in sorted(basics.items()):
            if not source_id or len(rows) != 1:
                deferred.append({'dataset': dataset, 'source_id': source_id, 'reason': 'missing_or_duplicate_source_id'})
                continue
            basic = rows[0]['data']
            review = spec.get('reviewed_rows', {}).get(source_id, {})
            category = _category(dataset, basic, extras[source_id], policy)
            name = str(basic.get('제품명') or '').strip()
            raw = str(basic.get('전성분원문') or '').strip()
            if not name:
                deferred.append({'dataset': dataset, 'source_id': source_id,
                                 'reason': 'name_missing',
                                 'name': name, 'formula_present': bool(raw), 'category': category})
                continue
            pid = 'SHEET-' + dataset.upper() + '-' + source_id
            if pid in ids:
                raise ValueError('Sheet catalog product ID collision: ' + pid)
            draft = {'product_id': pid, 'name': name, 'brand': str(basic.get('브랜드') or ''),
                     'category': category, 'form': '', 'full_ingredients': raw,
                     'source_url': str(basic.get('제품_전성분근거URL') or ''),
                     'source_snapshot': spec['path'], 'verified_by_owner': 'false',
                     'ingredient_status': 'reverify_required',
                     'legal_source_status': 'legal_review_required',
                     'operational_use_status': 'blocked_by_owner_policy', 'status': 'active'}
            unknown = set(config_loader.load('product_sheet_import')['unknown_values'])
            reason = ('multiple_formula_scopes' if review.get('scope') == 'multi_product_offer' else
                      'category_unconfirmed' if not category else
                      'formula_missing' if raw in unknown else
                      'multiple_formula_scopes' if basic.get('처방구성유형') == '2개 성분 목록 표제 구분' else
                      'formula_tokenization_unconfirmed' if len(split_ingredients(raw)) < 2 else None)
            entry = None if reason else build_product(draft, rows[0]['ref']['row'], context)
            if entry is None:
                # Search-only fallback: preserve the source text but do not split
                # whitespace into ingredients or invent an unknown category.
                reason = reason or 'compiler_rejected_formula'
                entry = {'product': {'product_id': pid, 'name': name,
                         'brand': str(basic.get('브랜드') or ''), 'category': category or '',
                         'status': 'active', 'form': '', 'verified_by_owner': False,
                         'source_url': str(basic.get('제품_전성분근거URL') or ''),
                         'price_krw': None, 'ingredient_status': 'reverify_required',
                         'legal_source_status': 'legal_review_required',
                         'operational_use_status': 'blocked_by_owner_policy'},
                         'ingredients_raw': [], 'product_ingredients': [],
                         'ingredient_markers': [], 'ingredient_footnotes': []}
                deferred.append({'dataset': dataset, 'source_id': source_id, 'reason': reason,
                                 'name': name, 'formula_present': bool(raw), 'category': category})
            entry['product']['sheet_source'] = {
                'dataset': dataset, 'spreadsheet_id': spec['source_id'],
                'source_product_id': source_id, 'source_row': rows[0]['ref']['row'],
                'snapshot_sha256': spec['sha256'],
                'original_formula_status': basic.get('전성분확인상태'),
                'basic_as_reported': deepcopy(basic),
                'raw_formula_as_reported': raw,
                'formula_projection_status': reason or 'unverified_token_projection',
                'manufacturer_as_reported': basic.get('화장품제조업자'),
                'responsible_seller_as_reported': basic.get('책임판매업자'),
                'unheaded_cells': deepcopy(rows[0]['unheaded_cells']),
                'observations_by_tab': deepcopy(observations[source_id]),
                'identity_and_version_confirmed': False,
                'cross_source_deduplicated': False,
            }
            if review:
                entry['product']['sheet_source']['reviewed_correction'] = deepcopy(review)
            if review.get('scope') == 'multi_product_offer':
                entry['product']['catalog_scope'] = 'multi_product_offer'
            # The information above is provenance, never an owner attestation.
            result.append(entry)
            sheet_entries[pid] = entry
            match = re.search(r'(?i)A\d{12}', str(basic.get('제품_전성분근거URL') or ''))
            if match:
                source_goods[source_id].add(match.group().upper())
            for goods in source_goods[source_id]:
                by_goods[goods].add(pid)
            ids.add(pid)
            counts[dataset] += 1
    renamed, linked = [], []
    for index, entry in enumerate(products):
        product = entry['product']
        old_name = str(product.get('name') or '')
        if not re.search(r'기획|세트', old_name):
            continue
        goods_match = re.search(r'(?i)A\d{12}', str(product.get('source_url') or ''))
        candidates = by_goods.get(goods_match.group().upper(), set()) if goods_match else set()
        if len(candidates) != 1:
            continue
        sheet = sheet_entries[next(iter(candidates))]
        new_name = sheet['product']['name']
        if re.search(r'기획|세트|증정|\b1\s*\+\s*1\b', new_name):
            continue
        old_tokens = [normalize(x.get('token_raw') or '') for x in entry.get('ingredients_raw', [])]
        new_tokens = [normalize(x.get('token_raw') or '') for x in sheet.get('ingredients_raw', [])]
        if len(old_tokens) < 2 or old_tokens != new_tokens:
            continue
        link = {'legacy_product_id': product['product_id'], 'old_offer_name': old_name,
                'single_product_name': new_name, 'source_product_id': sheet['product']['product_id'],
                'same_listing_goods_number': goods_match.group().upper(),
                'ordered_formula_tokens_equal': True, 'sku_or_version_equivalence_confirmed': False}
        sheet['product'].setdefault('legacy_offer_candidates', []).append(link)
        linked.append(link)
        # An owner attestation is bound to the original whole entry. Do not
        # mutate that entry or imply the owner attested to a new product name.
        if product.get('verified_by_owner') is True:
            continue
        revised = deepcopy(entry)
        p = revised['product']
        offer_fields = ('name', 'price_krw', 'price_tier', 'price_tier_source', 'price_per_ml',
                        'volume_ml', 'volume_ml_primary', 'volume_components')
        p['original_offer'] = {key: deepcopy(p.get(key)) for key in offer_fields}
        p['name'] = new_name
        p['search_aliases'] = list(dict.fromkeys([*(p.get('search_aliases') or []), old_name]))
        for key in ('price_krw', 'price_tier', 'price_tier_source', 'price_per_ml',
                    'volume_ml', 'volume_ml_primary', 'volume_components'):
            p[key] = None
        p['single_name_evidence'] = {
            'source_product_id': sheet['product']['product_id'],
            'same_listing_goods_number': goods_match.group().upper(),
            'ordered_formula_tokens_equal': True,
            'sku_or_version_equivalence_confirmed': False,
            'verified_by_owner': False,
        }
        result[index] = revised
        renamed.append({'product_id': p['product_id'], 'old_offer_name': old_name,
                        'single_product_name': new_name, 'source_product_id': sheet['product']['product_id']})
    return result, {'enabled': True, 'added_by_dataset': dict(counts), 'added': sum(counts.values()),
                    'deferred': deferred, 'verified_by_owner_added': 0,
                    'recommendation_eligibility_granted': 0, 'production_publishing_enabled': False,
                    'single_product_names_applied': renamed, 'legacy_offer_candidates_linked': linked}
