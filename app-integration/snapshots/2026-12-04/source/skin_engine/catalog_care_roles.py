"""Version-bound product purposes derived from exact ingredients and existing policy.

Care roles are product classifications, not strength, clinical efficacy or a
pair prohibition. Original product/category/owner records remain untouched.
"""
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
import re
import unicodedata
from pathlib import Path

from .config_loader import load


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def policy_digest(policy=None):
    grading = load('product_catalog_schema')['grading_rules']
    return digest([policy or load('catalog_care_roles'), grading['rank_thresholds'],
                   grading['role_threshold'], _NIA_WORDS, sha256(Path(__file__).read_bytes()).hexdigest()])


def normalize(value):
    value = unicodedata.normalize('NFKC', value)
    value = re.sub(r'[（(]\s*[\d,.]+\s*(?:%|ppm|ppb)\s*[）)]', '', value, flags=re.I)
    return re.sub(r'[\s·-]', '', value).casefold()


def input_identity(entry):
    """No self-reference: only the original formula, claims and role evidence."""
    p = entry['product']
    return digest({
        'product_id': p['product_id'], 'name': p['name'], 'category': p['category'],
        'formula': p.get('normalized_ingredient_hash'), 'sheet': p.get('sheet_source'),
        'status': p.get('ingredient_status'), 'tokens': entry['ingredients_raw'],
        'ingredients': entry.get('product_ingredients', []),
        'owner': p.get('aha_role_owner_decision'), 'anchor': p.get('anchor_rank'),
        'effective_count': p.get('ingredient_count_effective'),
        'source_url': p.get('source_url'), 'source_snapshot': p.get('source_snapshot'),
    })


# Only an amount attached to the named active establishes its concentration.
_AMT = r'(?P<amount>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?P<unit>%|퍼센트|ppm|ppb)'
_NIA_WORDS = load('ingredient_aliases')['aliases']['niacinamide']['exact']
_NIA = '(?:' + '|'.join(re.escape(alias) for alias in _NIA_WORDS) + ')'
_NIA_TOKEN = re.compile(_NIA + r'(?:(?P<paren>\()?' + _AMT + r'(?(paren)\)))?', re.I)
_NIA_AFTER = re.compile(r'(?<![a-z가-힣])' + _NIA + r'\s*\(?\s*' + _AMT, re.I)
_NIA_BEFORE = re.compile(r'(?<![\w.,~–-])' + _AMT + r'\s*' + _NIA + r'(?![a-z가-힣])', re.I)
_MIXTURE = re.compile(r'^\s*(?:복합(?:체|물)?|콤플렉스|컴플렉스|혼합물|원료|complex|blend|solution|이하|미만|이상|초과|[~–-]\s*\d)', re.I)
_NOTICE_POSITIVE = re.compile(r'기능성화장품심사(?:\(또는보고\))?를?필함')
_NOTICE_HEADING = re.compile(r'기능성\s*화장품\s*식품의약품안전처\s*심사필\s*여부[ \t]*(?:\n[ \t]*)?([^\n]{1,250})')


def _percent(match):
    number = float(match['amount'].replace(',', ''))
    return number / {'ppm': 10_000, 'ppb': 10_000_000}.get(match['unit'].lower(), 1)


def _ingredient_markers(entry, policy, *, title_only=False):
    p = entry['product']
    markers = {}
    amounts = []
    nia_present = False
    fragrance_aliases = {normalize(x) for x in policy['fragrance_present']}
    for token in entry['ingredients_raw']:
        raw = token.get('token_raw') or token['name_raw']
        plain = unicodedata.normalize('NFKC', raw).strip().strip('*').strip()
        fragrance = re.split(r'\s+\(?\*', plain, maxsplit=1)[0]
        if normalize(fragrance) in fragrance_aliases:
            markers['fragrance_present'] = dict(ingredient=raw, rank=token['position'])
        match = _NIA_TOKEN.fullmatch(re.sub(r'\s+', '', plain))
        if match:
            nia_present = True
            if match['amount']:
                amounts.append(dict(source='ingredient_list', text=raw, percent=_percent(match)))
    if not nia_present and not title_only:
        return markers
    name = unicodedata.normalize('NFKC', p['name'])
    for pattern in (_NIA_AFTER, _NIA_BEFORE):
        for match in pattern.finditer(name):
            if pattern is _NIA_BEFORE:
                prefix = name[:match.start()].strip()
                if prefix and prefix != p.get('brand') and not prefix.endswith(('세럼', '앰플', '크림', '토너')):
                    continue
            if not _MIXTURE.match(name[match.end():].lstrip(')')):
                amounts.append(dict(source='product_name', text=match[0], percent=_percent(match)))
    for rec in entry.get('product_ingredients', []):
        if (rec['ingredient_key'] == 'niacinamide' and rec.get('pct_basis') == 'active'
                and rec.get('pct_source') in ('manufacturer_declared', 'functional_report')
                and rec.get('pct_value') is not None):
            amounts.append(dict(source=rec['pct_source'], percent=rec['pct_value']))
    values = {v['percent'] for v in amounts}
    if len(values) == 1 and policy['niacinamide_high']['above_percent'] < next(iter(values)) <= 100:
        markers['niacinamide_high'] = dict(percent=amounts[0]['percent'], evidence=amounts)
    return markers


def _functional_label(product, policy, pdf_evidence, sheet_status):
    sheet = product.get('sheet_source') or {}
    if (not product['category'] or product['category'] == 'sunscreen' or sheet.get('dataset') == 'sunscreen'
            or product.get('spf_pa') or re.search(r'\bSPF\s*\d', product['name'], re.I)):
        return None
    basic = sheet.get('basic_as_reported', {})
    status = basic.get('기능성여부')
    types = basic.get('기능성종류') or ''
    notice = basic.get('기능성표시근거원문') or ''
    if pdf_evidence:
        notice = pdf_evidence['text']
        types = pdf_evidence.get('type_text', '')
    compact = re.sub(r'\s+', '', notice)
    if ((sheet_status == 'conflict' and status not in policy['positive_status'])
            or status not in [None, *policy['positive_status']]
            or re.search(r'해당(?:사항)?없|비기능성|출처충돌|기획구성전체', compact)
            or '자외선차단' in types.replace(' ', '')):
        return None
    review = str(basic.get('추가검토사항') or '') + ' ' + str(basic.get('메모') or '')
    if re.search(r'기능성[^.;]{0,35}(?:대상|귀속)[^.;]{0,35}(?:미확인|불명)', review):
        return None
    if '자외선차단' in compact:
        # A combined notice can name two distinct formulas. Only use an
        # explicitly scoped night variant with its own non-UV types.
        if not (basic.get('본품옵션') == '나이트 구성품' and types and '나이트' in notice):
            return None
    if status not in policy['positive_status'] and not _NOTICE_POSITIVE.search(compact):
        return None
    type_text = (types or notice).replace(' ', '')
    kinds = [label for key, label in policy['types'].items() if key in type_text]
    evidence = dict(types=kinds)
    if pdf_evidence:
        evidence.update(pdf_evidence)
    else:
        evidence.update(source='catalog_label', status=status, notice=notice or None,
                        type_as_reported=types or None)
    return evidence


@lru_cache(maxsize=256)
def _pdf_label(path, file_sha, goods_id):
    from .regulatory_notice import read_pdf_text
    text = read_pdf_text(path)
    # Identity comes from the archived page URL, never its arbitrary filename.
    if set(re.findall(r'goodsNo=(A\d+)', text)) != {goods_id}:
        return None
    # Do not attribute a combined component notice to a single formula.
    formula = re.search(r'화장품법에\s*따라\s*기재해야\s*하는\s*모든\s*성분(.*?)기능성\s*화장품\s*식품', text, re.S)
    if not formula or len(re.findall(r'●|\[[^\]\n]+\]\s*[:：]?', formula[1])) > 1:
        return None
    values = {m[1].strip() for m in _NOTICE_HEADING.finditer(text)}
    if len(values) == 1:
        value, = values
        if _NOTICE_POSITIVE.fullmatch(re.sub(r'\s+', '', value).removeprefix('화장품법에따른')):
            specs = re.findall(r'제품\s*주요\s*사양[^\n]*', text)
            return dict(source='product_notice_pdf', text=value, type_text=' '.join(specs),
                        snapshot=path.name, sha256=file_sha, goods_id=goods_id)


def _legacy_notice(product, shared):
    # One archived seller notice must identify one catalog SKU.
    snapshot = product.get('source_snapshot') or ''
    m = re.search(r'(?:[?&])goodsNo=(A\d+)(?:&|$)', product.get('source_url') or '')
    if (not m or not snapshot.lower().endswith('.pdf') or snapshot in shared
            or product['category'] == 'sunscreen'
            or re.search(r'세트|구성품|택\s*1', product['name'])):
        return None
    from .regulatory_notice import resolve_snapshot_path
    path = resolve_snapshot_path(Path(__file__).resolve().parents[1], snapshot)
    if path.is_file():
        return _pdf_label(path, sha256(path.read_bytes()).hexdigest(), m[1])


def _product_correction(product, policy):
    correction = policy.get('product_corrections', {}).get(product['product_id'])
    if correction and (correction['name'] != product['name'] or
                       correction['formula_sha256'] != product.get('normalized_ingredient_hash')):
        raise ValueError('Product correction requires review after identity/formula change')
    return correction


def classify(entry, *, sheet_status=None, policy=None, pdf_evidence=None, bundle_parent=False):
    policy = policy or load('catalog_care_roles')
    p = entry['product']
    correction = _product_correction(p, policy)
    families = policy['families']
    aliases = {}
    for family, spec in families.items():
        for alias in spec['aliases']:
            key = normalize(alias)
            if key in aliases and aliases[key] != family:
                raise ValueError('Ambiguous care ingredient alias')
            aliases[key] = family
    matches = {}
    count = len(entry['ingredients_raw'])
    for token in entry['ingredients_raw']:
        # Never remove arbitrary parentheses/footnotes or substring-match salts.
        raw = token.get('token_raw') or token['name_raw']
        family = aliases.get(normalize(raw))
        if not family:
            # Asterisk footnotes in vitamin C labels annotate the same token.
            key = normalize(raw.replace('*', ''))
            candidate = aliases.get(key)
            if candidate in ('ascorbic_acid', 'vitamin_c_derivative'):
                family = candidate
        if family:
            rank = token['position']
            matches.setdefault(family, []).append(dict(ingredient=raw, rank=rank,
                total=count, effective_rank=token.get('effective_position'),
                before_anchor=rank < p['anchor_rank'] if p.get('anchor_rank') else None))
    sheet = p.get('sheet_source')
    # An unrelated unmapped INCI token does not erase an exact identity match.
    # This view classifies the supplied formula, and keeps deployment/evidence
    # eligibility separate. Conflicting, truncated or multi-formula text cannot
    # establish a product purpose.
    source_ok = ((sheet_status in ('usable', 'unconfirmed')
                  and sheet.get('formula_projection_status') == 'unverified_token_projection')
                 if sheet is not None else p.get('ingredient_status') == 'verified')
    roles, evidence = [], []
    schema = load('product_catalog_schema')['grading_rules']
    # Reuse the existing project rank/anchor rule; no new top-N cutoff.
    rank_cutoff = schema['rank_thresholds']['high']['max_relative_rank']
    owner = p.get('aha_role_owner_decision')
    aha_rec = next((i for i in entry.get('product_ingredients', []) if i['ingredient_key'] == 'aha'), {})
    for family, hits in matches.items():
        spec = families[family]
        if not spec['role'] or not source_ok:
            continue
        basis = None
        if spec['mode'] == 'identity':
            basis = 'exact_active_identity'
        elif spec.get('claim') and re.search(spec['claim'], p['name'], re.I):
            basis = 'product_name_and_exact_ingredient'
        if correction and correction.get('vitamin_c_family') == family and not bundle_parent:
            basis = 'user_confirmed_product_concentration'
        if family == 'aha':
            if owner is not None:
                basis = 'preserved_owner_role_decision' if owner['active_aha_role'] else None
            elif not basis:
                direct = aha_rec.get('pct_value')
                if direct is not None and aha_rec.get('pct_basis') == 'active':
                    if direct >= schema['role_threshold']['aha']['default']:
                        basis = 'declared_active_concentration'
                elif any(h['effective_rank'] is not None and p.get('ingredient_count_effective')
                         and h['effective_rank'] / p['ingredient_count_effective'] <= rank_cutoff
                         and h['rank'] / count <= rank_cutoff
                         and h['before_anchor'] is not False for h in hits):
                    basis = 'existing_aha_rank_and_anchor_policy'
        if basis:
            roles.append(spec['role'])
            evidence.append(dict(role=spec['role'], family=family, basis=basis, matches=deepcopy(hits)))
    marker_policy = policy['profile_markers']
    # A named product can declare its amount even when its list is unavailable.
    title_only = (not entry['ingredients_raw'] and sheet_status in ('missing', 'unconfirmed')
                  and sheet and sheet.get('formula_projection_status') in
                  ('formula_missing', 'formula_tokenization_unconfirmed'))
    markers = {}
    if not bundle_parent and (source_ok or title_only):
        markers = _ingredient_markers(entry, marker_policy, title_only=bool(title_only))
        if 'fragrance_present' in markers:
            statements = [p['name']]
            for row in (sheet or {}).get('observations_by_tab', {}).get('사람_추가정보', []):
                statements.append(row['data'].get('무향_무향료표시원문') or '')
            explicit_free = any(label.casefold() in text.casefold() for text in statements
                                for label in policy['fragrance_free_labels'])
            if explicit_free or 'fragrance_free' in p.get('label_claims', []):
                del markers['fragrance_present']
    # Keep a label-only vitamin C product distinguishable from a confirmed form.
    if (not bundle_parent and (source_ok or title_only)
            and not {'vitamin_c_pure', 'vitamin_c_derivative'}.intersection(roles)
            and re.search(policy['vitamin_c_product_label'], p['name'], re.I)):
        markers['vitamin_c_label_only'] = {'source': 'product_name', 'text': p['name']}
    functional = None if bundle_parent else _functional_label(p, marker_policy['functional_cosmetic'],
                                                             pdf_evidence, sheet_status)
    if functional:
        markers['functional_cosmetic'] = functional
    if correction and not bundle_parent:
        if correction.get('vitamin_c_percent') is not None:
            markers['vitamin_c_declared'] = dict(percent=correction['vitamin_c_percent'],
                source=correction['source'], statement=correction['statement'])
        if correction['functional'] and p['category'] != 'sunscreen':
            markers['functional_cosmetic'] = dict(types=correction['functional_types'],
                source=correction['source'], confirmed_on=correction['confirmed_on'],
                statement=correction['statement'], archived_notice=functional)
        else:
            markers.pop('functional_cosmetic', None)
    labels = [families[e['family']]['label'] for e in evidence]
    if 'vitamin_c_label_only' in markers:
        labels.append(families['ascorbic_acid']['label'])
    return dict(markers=markers, product_correction=deepcopy(correction),
        policy_version=policy['version'], policy_sha256=policy_digest(policy),
        input_sha256=input_identity(entry), source_status=sheet_status if sheet else p.get('ingredient_status'),
        verified_formula_for_decision=(sheet_status == 'usable' if sheet else p.get('ingredient_status') == 'verified'),
        care_roles=sorted(set(roles)), care_labels=list(dict.fromkeys(labels)),
        role_evidence=evidence, ingredient_matches=matches,
        citric_only=bool(matches.get('citric_acid')) and not any(matches.get(f) for f in ('aha', 'secondary_aha')),
        decision_actor=policy['decision_actor'], concentration_inferred=False,
        pair_prohibition_determined=False)


def attach_profiles(entries, sheets):
    """Enrich existing product records in place, preserving their identities.

    Sheet records are the existing member adapter, not a new purpose catalog.
    Validate the whole projection before mutating either representation.
    """
    by_base = {pid.rsplit('-', 1)[0]: row for pid, row in sheets.items()}
    snapshot_counts = Counter(e['product'].get('source_snapshot') for e in entries)
    shared = {path for path, n in snapshot_counts.items() if n > 1}
    parents = {pid.split('--component-')[0] for e in entries
               if '--component-' in (pid := e['product']['product_id'])}
    updates = []
    for entry in entries:
        p = entry['product']; status = None; row = None
        version = p.get('normalized_ingredient_hash')
        if p.get('sheet_source') is not None:
            row = by_base[p['product_id']]
            if row['name'] != p['name']:
                raise ValueError('Care role product identity changed')
            status, version = row['status'], row['version']
            if status == 'usable' and row['text'] != p['sheet_source']['raw_formula_as_reported']:
                raise ValueError('Care role formula mismatch')
        notice = _legacy_notice(p, shared) if row is None else None
        profile = dict(formula_version=version, **classify(entry, sheet_status=status, pdf_evidence=notice,
                           bundle_parent=p['product_id'] in parents or p.get('catalog_scope') == 'multi_product_offer'))
        updates.append((p, row, profile))
    for product, row, profile in updates:
        product['care_profile'] = profile
        if row is not None:
            row['care_profile'] = deepcopy(profile)
