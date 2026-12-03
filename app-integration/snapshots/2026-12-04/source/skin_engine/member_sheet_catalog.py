"""Offline sheet importer and compatibility entry for local research fixtures.

Application search/intake reads member_catalog, never this import source.
"""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

RESOURCE = Path(__file__).parent / 'config/member_sheet_catalog.json'
HISTORY = Path(__file__).parent / 'config/member_sheet_catalog_history.json'


def compact(value):
    return ''.join(re.findall(r'[0-9a-z가-힣]+', unicodedata.normalize('NFKC', value).casefold()))


def catalog():
    return _catalog_bytes(RESOURCE.read_bytes(), HISTORY.read_bytes())


@lru_cache(maxsize=1)
def _catalog_bytes(active_bytes, history_bytes):
    rows = json.loads(active_bytes)
    history = json.loads(history_bytes)
    if rows.keys() & history.keys():
        raise ValueError('Active and historical catalog identities overlap')
    products, index = {}, []
    for pid, row in (rows | history).items():
        version, status = row['version'], row['status']
        if (not re.fullmatch(r'[0-9a-f]{64}', version) or not pid.endswith('-' + version[:16])
                or status not in ('usable', 'shared_label', 'unconfirmed', 'conflict', 'missing')
                or (status in ('usable', 'shared_label') and not row['text'])
                or (status in ('conflict', 'missing') and row['text'] is not None)
                or (status != 'usable' and row['features'])):
            raise ValueError('Invalid sheet catalog version or ingredient gate')
        cat = row['category']
        facts = {key: dict(state='known', value=value, source='catalog_record', reference=pid + '@' + version,
                           derivation={'validator_passed': True})
                 for key, value in row['features'].items()}
        products[pid] = dict(id=pid, name=row['name'], brand=row['brand'], category=cat,
            roles=[cat] if cat in ('cleanser', 'moisturizer', 'sunscreen') else [],
            kind='public_catalog_record', version=version,
            source={'url': None, 'formulation_sha256': None, 'record_version': version},
            evidence_status='review_required', formula_status=status,
            ingredient_disclosure={'text': row['text']} if status == 'usable' else None,
            facts=facts, instructions=None)
        if 'care_profile' in row:
            if row['care_profile']['formula_version'] != version:
                raise ValueError('Care profile formula version mismatch')
            products[pid]['care_profile'] = deepcopy(row['care_profile'])
        if pid in rows:
            index.append((pid, compact(row['name']), compact(row['brand'] + ' ' + row['name'])))
    return products, index


def connect(bridge):
    from .kb_preview.app_bridge import AppBridge
    if type(bridge) is AppBridge and bridge.app_policy['production_enabled'] is False:
        # Research-only synthetic/cleanser fixtures are not application products.
        # Keep their established observations while sourcing real products from
        # the same canonical registry; never import the old sheet files here.
        from .member_catalog import current
        bridge.engine.catalog.update(deepcopy(current().products))
        return bridge
    # Reviewed application bridges must match the pinned original source.
    from .member_catalog import connect as connect_canonical
    return connect_canonical(bridge)


def merge_search(query, legacy, limit=5):
    """Keep the legacy alias/fuzzy fallback; rank exact product names ahead of brand-only hits."""
    products, index = catalog()
    term = compact(query)
    words = [compact(w) for w in query.split() if compact(w)]
    if not term:
        return legacy
    def score(name, full):
        if term in (name, full):
            return 0
        if term in name or term in full:
            return 1
        if words and all(w in full for w in words):
            return 2
        return 3
    ranked = [(score(compact(p['name']), compact(p['brand'] + p['name'])), i, p)
              for i, p in enumerate(legacy['candidates'])]
    legacy_exact = any(rank == 0 for rank, _, _ in ranked)
    for i, (pid, name, full) in enumerate(index, len(ranked)):
        rank = score(name, full)
        if query != pid and (rank == 3 or (legacy_exact and rank != 0)):
            continue
        p = products[pid]
        ranked.append((-1 if query == pid else rank, i, dict(product_id=pid, brand=p['brand'], name=p['name'],
            option='', category=p['category'], ingredient_evidence_status='review_required',
            recommendation_eligible=False, requires_user_confirmation=True, source_url=None, provenance_hash=None)))
    return {**legacy, 'candidates': [p for _, _, p in sorted(ranked, key=lambda item: item[:2])[:limit]]}
