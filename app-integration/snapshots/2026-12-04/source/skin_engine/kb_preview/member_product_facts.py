"""Formula-bound catalog input captured in the existing encrypted review receipt."""
from collections import ChainMap
from copy import copy, deepcopy

from ..config_loader import load
from .app_bridge import digest

SCHEMA = 'member-catalog-facts-v1'
PAIR_POLICY = load('member_catalog_pair_review')
PAIR_REVIEW = digest(PAIR_POLICY)
# Names used by the existing KB combination rules. A catalog marker never
# creates an incompatibility on its own.
KB_ROLES = {'retinoid': 'retinoid', 'aha_exfoliating': 'aha_exfoliating',
            'bha_exfoliating': 'bha_exfoliating', 'copper_peptide': 'copper_peptide_care',
            'vitamin_c_pure': 'ascorbic_acid_care', 'vitamin_c_derivative': 'vitamin_c_derivative_care'}


def capture(doc, bridge):
    products = {}
    for pid, version in doc['product_versions'].items():
        product = bridge.engine.catalog[pid]
        if product['version'] != version:
            raise ValueError('Original catalog product version required')
        if product.get('kind') != 'public_catalog_record':
            continue
        profile = product.get('care_profile')
        if not profile:
            continue
        verified = profile.get('verified_formula_for_decision') is True
        markers = profile['markers']
        # Label confirmation is independent of formula token coverage.
        functional = markers.get('functional_cosmetic', {})
        correction = profile.get('product_correction') or {}
        facts = {'name': product['name'], 'category': product['category'], 'version': version,
                 'formula_version': profile['formula_version'], 'policy': profile['policy_sha256'],
                 'formula_verified': verified, 'care_roles': profile['care_roles'] if verified else [],
                 'labels': profile['care_labels'] if verified else []}
        if 'vitamin_c_label_only' in markers:
            facts['vitamin_c_labeled'] = True
        if verified and 'fragrance_present' in markers:
            facts['fragrance_present'] = True
        if 'niacinamide_high' in markers and (verified or any(
                e.get('source') == 'product_name' for e in markers['niacinamide_high']['evidence'])):
            facts['niacinamide_percent'] = markers['niacinamide_high']['percent']
        if functional.get('types'):
            facts['labeled_functions'] = list(functional['types'])
        if correction.get('vitamin_c_percent') is not None:
            facts['vitamin_c_percent'] = correction['vitamin_c_percent']
        if 'focused_question_contract' in doc['afa_review'] and 'sunscreen' in product.get('roles', ()):
            from .member_focused_questions import removal_evidence
            facts['removal_evidence'] = removal_evidence(pid, version)
        products[pid] = facts
    if products:
        doc['afa_review']['catalog_facts'] = {'schema': SCHEMA, 'products': products}
        doc['afa_review']['catalog_pair_review'] = PAIR_REVIEW


def selected(doc):
    snapshot = doc['afa_review'].get('catalog_facts')
    if snapshot is None:
        return {}
    if snapshot['schema'] != SCHEMA:
        raise ValueError('Unsupported catalog fact snapshot')
    versions = doc['product_versions']
    if any(pid not in versions or facts['version'] != versions[pid]
           for pid, facts in snapshot['products'].items()):
        raise ValueError('Original catalog product version required')
    return snapshot['products']


def evaluation_bridge(bridge, doc):
    products = selected(doc)
    if not products:
        return bridge
    scoped = {}
    for pid, facts in products.items():
        product = bridge.engine.catalog[pid]
        if product['version'] != facts['version']:
            raise ValueError('Original catalog product version required')
        roles = [KB_ROLES[role] for role in facts['care_roles'] if role in KB_ROLES]
        observations = dict(product['facts'])
        if facts.get('fragrance_present'):
            observations['product.fragrance'] = dict(state='known', value='declared_present',
                source='catalog_record', reference=pid+'@'+facts['version'],
                derivation={'validator_passed': True})
        scoped[pid] = {**product, 'roles': list(dict.fromkeys([*product['roles'], *roles])),
                       'facts': observations}
    view = copy(bridge)
    view.engine = copy(bridge.engine)
    view.engine.catalog = ChainMap(scoped, bridge.engine.catalog)
    return view


def pair_checks(doc, evaluated, env, display):
    """Return the KB's matched pair checks for the registered routine.

    A portfolio identifies products and scheduled uses. It cannot confirm that
    someone actually layered those products, so keep these out of executed actions.
    """
    review = doc['afa_review']
    guard_fields = tuple(load('member_review_questions')['fields'])
    if (display['questions'] or env['context'].get('discomfort') != 'none'
            or env['context'].get('concern') == 'recent_breakout' or env['eyes']
            or env['exceptions'] or env['blocked'] or review.get('memory', {}).get('risks')
            or any(key.endswith(guard_fields) and value != 'ordinary' for key, value in review.get('history', ()))
            or display.get('afa_v5', {}).get('stop_trigger') == 'GLOBAL_SAFETY_STOP'):
        return []
    products = selected(doc)
    uses = {use['id']: use for use in evaluated['engine_input']['uses']}
    basis = load('recommendation_explanation')
    withdrawn = set(basis['withdrawn_evidence_refs'])
    disputed = {entry['card'] for entry in basis['reviewed_basis_conflicts'] if entry.get('review_ref')}
    checks = {}
    for row in evaluated['results']:
        if (row.get('action') != 'pair' or row['comparison_status'] != 'difference'
                or row['card_id'] not in PAIR_POLICY['checks']
                or len(row['scope']) != 2):
            continue
        left, right = (uses[key] for key in row['scope'])
        ids = tuple(sorted((left['product_id'], right['product_id'])))
        if (ids[0] == ids[1] or left['site'] != right['site'] or left['site'] != 'face'
                or not all(products.get(pid, {}).get('formula_verified') for pid in ids)):
            continue
        key = (row['card_id'], ids)
        sources = [source['id'] for source in row['sources']]
        if not sources or withdrawn.intersection(sources) or row['card_id'] in disputed:
            continue
        if key not in checks:
            names = ' / '.join(products[pid]['name'] for pid in ids)
            checks[key] = {'text': names + ' — ' + PAIR_POLICY['checks'][row['card_id']],
                           'card': row['card_id'], 'sources': sources,
                           'products': {pid:products[pid]['version'] for pid in ids}, 'scopes': []}
        checks[key]['scopes'].append(list(row['scope']))
    return list(checks.values())


def attach_to_context(plan, doc):
    products = selected(doc)
    if not products:
        return
    for row in plan['context']['routine']:
        facts = products.get(row['product_id'])
        if facts is not None:
            if row.get('product_version') != facts['version']:
                raise ValueError('SLM context product version mismatch')
            row['catalog_facts'] = deepcopy(facts)
    plan['basis']['context_sha256'] = digest(plan['context'])
    plan['plan_revision'] = digest(plan['basis'])
    plan['plan_id'] = 'plan:' + digest({k:v for k,v in plan.items() if k not in ('plan_id','plan_revision')})
