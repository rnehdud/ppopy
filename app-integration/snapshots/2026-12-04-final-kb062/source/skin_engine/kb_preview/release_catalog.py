"""Bind the development KB to products in the receipted public auth5 artifact."""
from hashlib import sha256
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

from ..app_public_ingredient_disclosure import ingredient_disclosure
from ..catalog_verification import verification_status
from ..app_routine_portfolio import MAX_PORTFOLIO_PRODUCTS
from ..consumer_api import _catalog_provenance, search_catalog_products
from .app_bridge import AppBridge, digest
from .routine import RoutineEngine

RECEIPT = Path(__file__).resolve().parents[2] / 'docs/launch_evidence/ledger/P3-A05-public-ingredient-guard-fix-actual-20261101/receipt.json'
MEMBER = 'public-engine-catalog.json'


def load_catalog(package):
    receipt = json.loads(RECEIPT.read_text())
    raw = Path(package).read_bytes()
    if (receipt['phase'] != 'complete' or receipt['research_enabled'] is not False
            or sha256(raw).hexdigest() != receipt['GO']['closed_candidate_sha256']):
        raise ValueError('Catalog package differs from auth5 deployment receipt')
    with ZipFile(BytesIO(raw)) as archive:
        if archive.namelist().count(MEMBER) != 1:
            raise ValueError('Expected one public catalog')
        data = archive.read(MEMBER)
    return _parse_catalog(data)


def _parse_catalog(data):
    catalog_hash = sha256(data).hexdigest()
    products = {}
    raw_catalog = json.loads(data)
    from ..member_catalog_identity import formula_catalog
    original = formula_catalog(raw_catalog)
    if original is not raw_catalog:
        original_bytes = (json.dumps(original, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
        catalog_hash = sha256(original_bytes).hexdigest()
    for entry in raw_catalog['products']:
        p = entry['product']
        pid = p['product_id']
        if not pid or pid in products or any(ch in pid for ch in '.~/\\'):
            raise ValueError('Invalid or duplicate catalog product ID')
        status = verification_status(entry)
        url, formulation = _catalog_provenance(p, status)
        disclosure = ingredient_disclosure(entry, url, formulation)
        category = p['category']
        # Derived care metadata does not create a new original formula version.
        identity_entry = {**entry, 'product': {k: v for k, v in p.items() if k != 'care_profile'}}
        products[pid] = {
            'id': pid, 'name': p['name'], 'brand': p['brand'], 'category': category,
            'roles': [category] if category in ('cleanser','moisturizer','sunscreen') else [],
            'kind': 'public_catalog_record', 'version': digest(identity_entry),
            'source': {'catalog_sha256': catalog_hash, 'url': url, 'formulation_sha256': formulation},
            'evidence_status': status, 'ingredient_disclosure': disclosure,
            'facts': {}, 'instructions': None,
        }
        if 'care_profile' in p:
            if p['care_profile']['formula_version'] != p.get('normalized_ingredient_hash') and not p.get('sheet_source'):
                raise ValueError('Care profile formula version mismatch')
            products[pid]['care_profile'] = deepcopy(p['care_profile'])
    return products, catalog_hash, original


# These files determine the member result. Offline import/audit experiments
# do not invalidate a sealed review when their files change.
RUNTIME_MODULES=('__init__','engine','special','routine','onboarding','app_bridge','release_catalog','action_review',
                 'dialogue','question_policy','member_result','member_completion','member_rounds','member_http','lambda_entry')
RUNTIME_POLICIES=('rules','v07_patch','app_policy','onboarding_policy','dialogue_policy','evaluation_compatibility')


def evaluation_identity(current, policy_file):
    """Byte-pinned replay equivalence for unchanged historical evaluations.

    Actual execution source remains attested by the deployment manifest. This
    only preserves the evaluation identity of unchanged KB/question outputs,
    so encrypted auth8 sessions can replay. An unlisted edit gets a NEW ID.
    """
    policy=json.loads(Path(policy_file).read_bytes())
    transport = policy.get('member_slm_transport_replay')
    if transport is not None:
        baseline = transport['baseline_runtime_files_sha256']
        candidate = transport['candidate_runtime_files_sha256']
        if (set(transport) != {'baseline_runtime_files_sha256', 'candidate_runtime_files_sha256'}
                or set(current) != set(baseline) or set(current) != set(candidate)
                or any(candidate[name] != baseline[name] for name in current
                       if name not in {'member_http.py', 'release_catalog.py'})):
            raise ValueError('Invalid member explanation transport replay binding')
        if current == candidate:
            current = baseline
    product_input = policy.get('inline_catalog_replay')
    if product_input is not None:
        # Only the new-review snapshot hook, original formula identity and
        # storage transport have changed. Bind the exact predecessor bytes.
        prev = product_input['baseline_runtime_files_sha256']
        updated = product_input['candidate_runtime_files_sha256']
        if (set(updated) != set(current) or set(prev) != set(current)
                or any(updated[n] != prev[n] for n in current if n not in
                       {'release_catalog.py', 'member_rounds.py', 'member_completion.py'})):
            raise ValueError('Invalid inline catalog replay binding')
        if current == updated:
            current = prev
    version=policy.get('schema')
    if version not in ('poppy-kb-transport-equivalence-v1','poppy-kb-evaluation-replay-equivalence-v2'):
        raise ValueError('Explicit evaluation compatibility contract required')
    baseline=policy['baseline_runtime_files_sha256']
    candidate=policy['candidate_runtime_files_sha256']
    allowed={'member_http.py','member_rounds.py','member_completion.py','release_catalog.py'}
    if version=='poppy-kb-evaluation-replay-equivalence-v2':
        # Only admission metadata for NEW documents changes. Historical adult
        # answers and all KB/question/result rules remain byte-identical.
        if policy.get('new_document_admission')!={
                'account_gate':'over_or_equal_14','source':'authenticated_signup_gate',
                'separate_population_answer':False,'historical_population_proofs':'preserved'}:
            raise ValueError('Exact approved signup admission contract required')
        allowed.add('lambda_entry.py')
    if (set(current)!=set(baseline) or set(candidate)!=set(baseline)
            or policy['evaluation_fingerprint']!=digest(baseline)
            or any(candidate[name]!=baseline[name] for name in baseline if name not in allowed)
            or policy['research_enabled'] is not False):
        raise ValueError('Evaluation compatibility exceeds pinned replay scope')
    storage=policy.get('storage_transport_replay')
    if storage is not None:
        # A separately pinned storage-only delta preserves the pre-change
        # evaluation ID. It cannot alias any KB/question/result rule edit.
        if set(storage)!={'baseline_runtime_files_sha256','candidate_runtime_files_sha256'}:
            raise ValueError('Exact storage transport replay record required')
        previous=storage['baseline_runtime_files_sha256'];updated=storage['candidate_runtime_files_sha256']
        if (set(previous)!=set(baseline) or set(updated)!=set(baseline)
                or any(updated[n]!=previous[n] for n in baseline if n not in
                       {'member_http.py','member_rounds.py','member_completion.py','release_catalog.py'})):
            raise ValueError('Storage transport replay cannot change evaluation rules')
        if current==updated:current=previous
    context=policy.get('new_plan_context_replay')
    if context is not None:
        # Exact additive hooks only. Unpinned documents still run their old
        # evaluator; the source manifest independently attests the new code.
        expected={'scope','baseline_source_sha256','baseline_runtime_files_sha256','candidate_runtime_files_sha256'}
        context_only={'app_bridge.py','member_result.py','member_rounds.py','member_completion.py','release_catalog.py'}
        if (set(context)!=expected or context['scope']!='new_plan_context_only'
                or len(context['baseline_source_sha256'])!=64
                or set(context['baseline_runtime_files_sha256'])!=set(baseline)
                or set(context['candidate_runtime_files_sha256'])!=set(baseline)
                or any(context['candidate_runtime_files_sha256'][n]!=context['baseline_runtime_files_sha256'][n]
                       for n in baseline if n not in context_only)):
            raise ValueError('Context replay cannot change judgment rules')
        if current==context['candidate_runtime_files_sha256']:
            current=context['baseline_runtime_files_sha256']
    transport=policy.get('transport_replay')
    if transport is not None:
        # Exact reviewed transport deltas may retain their parent's evaluation
        # ID. The deployment manifest still attests all actual executable bytes.
        # Unknown code, KB, question or result edits never receive this alias.
        if (set(transport)!={'baseline_source_sha256','baseline_runtime_files_sha256','candidate_runtime_files_sha256'}
                or len(transport['baseline_source_sha256'])!=64):
            raise ValueError('Exact transport replay record required')
        previous=transport['baseline_runtime_files_sha256'];updated=transport['candidate_runtime_files_sha256']
        transport_only={'member_http.py','member_rounds.py','member_completion.py','release_catalog.py'}
        if (set(previous)!=set(baseline) or set(updated)!=set(baseline)
                or any(updated[name]!=previous[name] for name in baseline if name not in transport_only)):
            raise ValueError('Transport replay cannot change evaluation rules')
        if current==updated:
            return policy['evaluation_fingerprint'] if previous==candidate else digest(previous)
    return policy['evaluation_fingerprint'] if current==candidate else digest(current)


class ReleaseCatalogBridge(AppBridge):
    def __init__(self, package):
        self._initialize(load_catalog(package))

    @classmethod
    def from_package_resources(cls,root):
        from ..config_loader import load
        policy=load('app_public_package_review')
        source=Path(root)/MEMBER
        if (policy['scope']!='source_package_engine_catalog_pins_not_live_deployment' or source.is_symlink()
                or not 0<source.stat().st_size<=policy['maximum_catalog_bytes']):
            raise ValueError('Reviewed catalog resource required')
        data=source.read_bytes()
        if sha256(data).hexdigest()!=policy['catalog_sha256']:raise ValueError('Public catalog resource changed')
        bridge=cls.__new__(cls)
        bridge._initialize(_parse_catalog(data))
        return bridge

    def _initialize(self,loaded):
        products,self.catalog_hash,self._source_catalog=loaded
        folder=Path(__file__).parent
        files=[name+'.py' for name in RUNTIME_MODULES]+[name+'.json' for name in RUNTIME_POLICIES if name!='evaluation_compatibility']
        current={name:sha256((folder/name).read_bytes()).hexdigest() for name in files}
        self._runtime_fingerprint=evaluation_identity(current,folder/'evaluation_compatibility.json')
        super().__init__(RoutineEngine(catalog=products,max_products=MAX_PORTFOLIO_PRODUCTS))

    def matches_catalog(self,catalog):
        from ..member_catalog_identity import formula_catalog
        return self._source_catalog == formula_catalog(catalog)

    def implementation_fingerprint(self):
        # Include the executable presentation/selection policy in the effective
        # evaluation identity, without changing the historical core hash set.
        folder=Path(__file__).parent
        from .engine import RUNTIME
        return digest([self._runtime_fingerprint, RUNTIME, self.engine.legacy.sha,
            {n:sha256((folder/n).read_bytes()).hexdigest() for n in ('behavior_guidance.py','behavior_guidance.json','behavior_guidance_v1.py','behavior_guidance_v1.json')}])

    def search(self, query):
        if hasattr(self, 'member_catalog'):
            return self.member_catalog.search(query)
        result = search_catalog_products(query, self._source_catalog)
        for row in result['candidates']:
            row['ingredient_disclosure'] = self.engine.catalog[row['product_id']]['ingredient_disclosure']
        return result

    def portfolio_product_id(self, item):
        product = self.engine.catalog.get(item['id'])
        # Keep manual/external matches and different recorded formulations unverified.
        if product and item.get('match_source') == 'catalog':
            stored = (item.get('source_url'), item.get('provenance_hash'))
            verified = (product['source']['url'], product['source']['formulation_sha256'])
            if stored == (None, None) or stored == verified:
                return item['id']
        return 'TEMP-' + item['id']

    def from_portfolio(self, envelope, *, date_key=None):
        doc = super().from_portfolio(envelope,date_key=date_key)
        if hasattr(self, 'member_catalog'):
            for row in doc['rows']:
                product=self.member_catalog.products.get(row['product_id'])
                if product is not None:
                    row['temporary_name']=product['name']
        doc['catalog_sha256'] = self.catalog_hash
        doc['product_versions'] = {row['product_id']: self.engine.catalog[row['product_id']]['version']
                                   for row in doc['rows'] if row['product_id'] in self.engine.catalog}
        return doc

    def validate(self, doc):
        super().validate(doc)
        current = {r['product_id']: self.engine.catalog[r['product_id']]['version']
                   for r in doc['rows'] if r['product_id'] in self.engine.catalog}
        if doc.get('catalog_sha256') != self.catalog_hash or doc.get('product_versions') != current:
            raise ValueError('Product catalog version changed; create a fresh review')


class PopulationScopedReleaseBridge(ReleaseCatalogBridge):
    """Public boundary: account admission and adult KB scope are different facts.

    The original development fixtures and KB are preserved. A public request
    must carry a separate explicit scope answer before any KB assessment. No
    birth date, numeric age threshold or account-age inference is introduced.
    """

    def member_scope_policy(self):
        policy = self.app_policy['member_population_scope']
        if (policy['version'] != 'poppy-kb-adult-scope-v1'
                or policy['accepted_value'] != 'adult'
                or set(policy['choices']) != {'adult','outside_scope','unknown','skipped'}):
            raise ValueError('Exact KB population scope contract required')
        return deepcopy(policy)

    def from_portfolio(self, envelope, *, date_key=None):
        doc = super().from_portfolio(envelope,date_key=date_key)
        doc['population_scope'] = self.member_scope_policy()
        return doc

    def confirm_member_context(self, doc, context):
        from .onboarding import CONTEXT
        policy = self.member_scope_policy()
        if (not isinstance(context, dict) or set(context) != set(CONTEXT) | {'population'}
                or any(context[k] not in CONTEXT[k] for k in CONTEXT)
                or context['population'] not in policy['choices']):
            raise ValueError('Exact context and population choices required')
        if context['population'] != policy['accepted_value']:
            raise ValueError(policy['unavailable_message'])
        doc = self.edit(self.confirm(doc), {'context.'+k:context[k] for k in CONTEXT})
        doc['population_confirmation'] = {
            'version':policy['version'], 'value':context['population'],
            'source':'user_report', 'reference':'explicit_member_scope_answer',
            'scope':self.engine.legacy.kb['metadata']['scope'],
        }
        return doc

    def supports_member_document(self, doc):
        policy = self.member_scope_policy()
        confirmation = doc.get('population_confirmation')
        expected = {'version':policy['version'], 'value':policy['accepted_value'],
                    'source':'user_report', 'reference':'explicit_member_scope_answer',
                    'scope':self.engine.legacy.kb['metadata']['scope']}
        return confirmation == expected

    def evaluate(self, doc):
        if not self.supports_member_document(doc):
            raise ValueError(self.member_scope_policy()['unavailable_message'])
        return super().evaluate(doc)


class SignupScopedReleaseBridge(PopulationScopedReleaseBridge):
    """Approved application scope uses the existing verified 14+ signup gate.

    Preserve the KB's original adult-source scope and historical explicit adult
    answers. A signup gate is NEVER relabeled as an adult observation. No age,
    birth date or second population answer is collected by the routine UI.
    """
    def signup_scope_policy(self):
        from ..config_loader import load
        gate=load('beta_privacy')['age_gate']
        if (gate['minimum_age_years']!=14 or gate['allowed_value']!='over_or_equal_14'
                or gate['birth_date_collection_allowed'] is not False):
            raise ValueError('Exact existing signup gate required')
        return dict(version='poppy-kb-signup-scope-v1',account_gate='over_or_equal_14',
                    source='authenticated_signup_gate',separate_population_answer=False)

    def from_portfolio(self,envelope, *, date_key=None):
        doc=super().from_portfolio(envelope,date_key=date_key)
        doc['member_scope']=self.signup_scope_policy()
        return doc

    def confirm_verified_member_context(self,doc,context,ctx):
        from ..miray_closed_loop_envelope_store_test import _Transaction
        from ..app_public_loop_store import PublicLoopEnvelopeRecordStore
        from .onboarding import CONTEXT
        if (type(ctx) is not _Transaction or not ctx.open
                or type(ctx.store) is not PublicLoopEnvelopeRecordStore
                or ctx.store._operation._operation!='member_intake'
                or ctx.store.locked_session_verifier._locked is None
                or ctx.store.locked_session_verifier._locked[0] is not ctx):
            raise PermissionError('Current authenticated signup transaction required')
        # This checks the actual session age gate, current notices/consent, DB
        # clock and account under the existing history/participant locks.
        ctx.live()
        policy=self.signup_scope_policy()
        if (type(context) is not dict or set(context) not in (set(CONTEXT),set(CONTEXT)|{'population'})
                or any(context[k] not in CONTEXT[k] for k in CONTEXT)
                or ('population' in context and context['population'] not in self.member_scope_policy()['choices'])):
            raise ValueError('Exact current routine context required')
        # An old client may still send its old scope field. It is not evidence
        # for this path; admission comes only from the verified signup gate.
        doc=self.edit(self.confirm(doc),{'context.'+k:context[k] for k in CONTEXT})
        doc['population_confirmation']={**policy,'reference':'current_authenticated_member_session',
            'kb_source_scope':self.engine.legacy.kb['metadata']['scope']}
        return doc

    def supports_member_document(self,doc):
        confirmation=doc.get('population_confirmation')
        expected={**self.signup_scope_policy(),'reference':'current_authenticated_member_session',
                  'kb_source_scope':self.engine.legacy.kb['metadata']['scope']}
        return confirmation==expected or super().supports_member_document(doc)

    def evaluate(self,doc):
        if not self.supports_member_document(doc):
            raise ValueError('Verified signup scope required')
        return ReleaseCatalogBridge.evaluate(self,doc)
