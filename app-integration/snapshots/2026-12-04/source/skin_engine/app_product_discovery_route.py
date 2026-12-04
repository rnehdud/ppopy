"""Additive member-only discovery route. Closed until exact reviewed activation."""
import base64
import hashlib
from datetime import datetime, timezone
import json
import re
from uuid import UUID, uuid4

from .product_label_lookup import is_domestic_market
from .app_identity import _ref
from .app_participant_context import require_server_participant_context
from .app_product_discovery_provider import PublicProductDiscoveryProvider
from .app_product_discovery_store import PublicDiscoveredProductCatalog, as_app_product, claim_label, finish_label
from .app_product_query_input import validate_product_only_input
from .app_public_catalog_search import _pairs
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_product_budget import PublicProductBudget, ProductBudgetUnavailable
from .app_public_product_member_quota import PublicProductMemberQuota
from .app_public_product_provider import ProductMemberChanged, ProductProviderFailure, _policy
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresBearerSessionVerifier
from .app_session_route import _response
from .config_loader import load
from .product_discovery_catalog import ProductDiscoveryService, ProductIdentity, text, key
from .product_discovery_protocol import discovery_request


def current_product_member(db,operation,token):
    """Two fresh authority reads in one read-only transaction; never cached.

    Session/age/notices + active account binding remain separate from sensitive
    consent. This catalog operation never receives sensitive/history authority.
    """
    tx=db.begin_read_only()
    try:
        def execute(sql,parameters=None,*,formatted=False):
            return db.execute(sql,parameters,transaction_id=tx,formatted=formatted)
        participant=PostgresBearerSessionVerifier(execute).verify_for_member_access(token)
        pid=require_server_participant_context(participant).participant_id
        response=execute("""SELECT a.account_ref, p.accepted_notice_versions->>'service_terms' AS service_terms,
                   p.accepted_notice_versions->>'general_personal_information' AS general_personal_information
            FROM service.app_account_participant m
            JOIN service.participant_session p USING(participant_id)
            JOIN identity.app_account a USING(account_ref)
            WHERE m.participant_id=CAST(:participant_id AS uuid)
              AND p.expires_at>clock_timestamp() AND a.state='ACTIVE'""",{'participant_id':pid},formatted=True)
        try:
            rows=json.loads(response['formattedRecords'])
            if type(rows) is not list or any(type(r) is not dict or set(r)!={'account_ref','service_terms','general_personal_information'} for r in rows):raise ValueError()
        except (KeyError,TypeError,ValueError):
            operation._quarantine();raise RuntimeError('member authority read unconfirmed') from None
        if len(rows)!=1:raise ValueError('active account-bound member required')
        notices=load('beta_privacy')['notices']
        if any(rows[0][k]!=notices[k]['version'] for k in ('service_terms','general_personal_information')):
            raise ValueError('current member notices required')
        account=_ref(rows[0]['account_ref'],'account_ref')
        db._probe()  # Original origin/role recheck after the last read.
        return participant,(pid,account)
    finally:
        if not db._poisoned and not operation._uncertain:db.rollback(tx)


def discovery_policy():
    p = load('app_product_discovery_review')
    if (p['route'] != {'method': 'POST', 'path': '/api/v1/app/products/discover', 'operation': 'member_intake'}
            or any(p[k] is not False for k in ('research_enabled', 'store', 'persist_images', 'persist_queries', 'persist_source_history', 'automatic_retry'))
            or p['model'] != 'gpt-6-luna' or p['endpoint'] != 'https://api.openai.com/v1/responses'
            or p['max_request_bytes'] != 2800000 or p['max_response_bytes'] != 65536):
        raise PermissionError('exact product discovery boundary required')
    if p['runtime_enabled'] is not True or p['public_enabled'] is not True:
        return p, False
    binding = p['budget_binding']
    if (type(binding) is not dict or set(binding) != {'budget_ref', 'shared_authorization_sha256'}
            or re.fullmatch(r'public-[a-z0-9-]{1,90}', str(binding['budget_ref'])) is None
            or re.fullmatch(r'[a-f0-9]{64}', str(binding['shared_authorization_sha256'])) is None):
        raise PermissionError('shared remaining budget authorization required')
    return p, True


def parse_discovery_event(event):
    p, _ = discovery_policy()
    if type(event) is not dict or event.get('queryStringParameters') not in (None, {}):
        raise ValueError('fixed product route required')
    raw = event.get('body')
    if type(raw) is not str or len(raw) > p['max_request_bytes'] * 2 or type(event.get('isBase64Encoded', False)) is not bool:
        raise ValueError('bounded body required')
    if event.get('isBase64Encoded'):
        raw = base64.b64decode(raw, validate=True).decode('utf-8')
    if len(raw.encode()) > p['max_request_bytes']:
        raise ValueError('bounded body required')
    value = json.loads(raw, object_pairs_hook=_pairs)
    fields = {'version', 'request_id'}
    if type(value) is not dict or value.get('version') != p['version'] or set(value) not in (fields | {'query', 'query_scope'}, fields | {'query', 'query_scope', 'label_id'}, fields | {'image_base64', 'image_scope'}):
        raise ValueError('one product input required')
    request = value['request_id']
    if type(request) is not str or str(UUID(request, version=4)) != request or UUID(request).version != 4:
        raise ValueError('one-delivery ID required')
    if 'query' in value:
        if value['query_scope'] != load('app_product_query_input')['query_scope']:
            raise ValueError('product-only query required')
        query = text(value['query'])
        validate_product_only_input(query)
        if not re.search(r'[^\W\d_]', query, re.UNICODE):
            raise ValueError('product name required')
        args = {'query': query}
    else:
        if value['image_scope'] != p['image_scope'] or type(value['image_base64']) is not str:
            raise ValueError('product-only image required')
        args = {'image': base64.b64decode(value['image_base64'], validate=True)}
    discovery_request(**args)  # Validate JPEG metadata/dimensions before DB/provider.
    if 'label_id' in value:
        if not isinstance(value['label_id'],str) or not re.fullmatch(r'[가-힣a-zA-Z0-9_-]{1,128}', value['label_id']):
            raise ValueError('catalog identity required')
        args['label_id'] = value['label_id']
    headers = event.get('headers') or {}
    if type(headers) is not dict:
        raise ValueError('authorization required')
    tokens = [v for k, v in headers.items() if k.lower() == 'authorization']
    if len(tokens) != 1 or type(tokens[0]) is not str or re.fullmatch(r'Bearer [A-Za-z0-9_-]{32,200}', tokens[0]) is None:
        raise PermissionError('member session required')
    return request, tokens[0][7:], args


def compose_product_discovery_route(*, context, client_factory, search_existing, clock=lambda: datetime.now(timezone.utc), provider_factory=PublicProductDiscoveryProvider):
    require_public_runtime_context(context, 'member_read')
    p, enabled = discovery_policy()
    if not enabled:
        return {}
    baseline = json.dumps(p, sort_keys=True)
    if not all(callable(c) for c in (client_factory, search_existing, clock, provider_factory)):
        raise TypeError('trusted composition required')

    def handle(event, operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context or operation._operation != 'member_intake':
            raise TypeError('original public intake operation required')
        operation.check()
        if json.dumps(discovery_policy()[0], sort_keys=True) != baseline:
            raise PermissionError('discovery policy changed')
        try:
            request, token, args = parse_discovery_event(event)
        except PermissionError:
            return _response(401, {'code': 'member_product_session_required'})
        except (ValueError, TypeError, UnicodeError):
            return _response(422, {'code': 'invalid_product_input'})
        operation.check()
        client = client_factory('rds-data')
        db = PublicRequestDataApi(client, operation=operation, purpose='account')
        original = None
        participant = None

        def authority():
            nonlocal original, participant
            operation.check()
            try:
                participant,current=current_product_member(db,operation,token)
                if original is None:
                    original = current
                elif current != original:
                    raise ProductMemberChanged('member changed')
            except (ValueError, PermissionError):
                if operation._uncertain:
                    raise RuntimeError('member state unconfirmed') from None
                raise ProductMemberChanged('member unavailable') from None
            operation.check()

        try:
            authority()
        except ProductMemberChanged:
            return _response(401, {'code': 'member_product_session_required'})
        registry = PublicDiscoveredProductCatalog(db=db, operation=operation, authority=authority)

        def wire(rows):
            try:authority()
            except ProductMemberChanged:return _response(401,{'code':'member_product_session_changed'})
            return _response(200, {'version': p['version'], 'products': rows})

        label_id = args.pop('label_id', None)
        claim = None
        target = None

        def with_label(row, label):
            # Display only. Identity evidence and recommendation eligibility stay independent.
            if not label or not is_domestic_market(label.get('marketLabel')):
                return row
            return {**row, 'displayLabel': {k: label[k] for k in ('text','marketLabel','status')}}

        if label_id:
            existing = search_existing(args['query'])
            target_row = next((r for r in existing if r['id'] == label_id), None)
            country = formula = ''
            if target_row is None and label_id.startswith('found-'):
                original_row = next((r for r in registry.search(args['query']) if r['id'] == label_id), None)
                if original_row:
                    target_row = as_app_product(original_row)
                    country, formula = original_row['country'] or '', original_row['formula_version'] or ''
            if target_row is None:
                return wire([])
            if label_id.startswith('SHEET-') or target_row.get('ingredientDisclosure'):
                return wire([target_row])
            from .canonical_catalog import load as canonical_catalog
            pinned = canonical_catalog()['external_labels'].get(label_id)
            if pinned and is_domestic_market(pinned.get("marketLabel")):
                return wire([with_label(target_row, {**pinned, 'status':'matched_public_label'})])
            from .product_label_lookup import explicit_catalog_option
            option = explicit_catalog_option(target_row['name'], target_row['option'])
            if (not option or re.search(r'기획|증정|세트|리뉴얼\s*전후|\b(?:bundle|kit|set)\b',
                                                   target_row['name'] + ' ' + target_row['option'], re.I)):
                return wire([target_row])
            target = {k:target_row[k] for k in ('brand','name','option')}
            target.update(option=option, country=country, formula_version=formula)
            claim = str(uuid4())
            # Existing static IDs can contain Hangul. The DB key accepts ASCII only.
            label_key = label_id if label_id.isascii() else 'catalog-' + hashlib.sha256(label_id.encode()).hexdigest()
            state = claim_label(registry, label_key, claim)
            if state['label'] and not is_domestic_market(state['label'].get('marketLabel')):
                # A previous market's successful claim is immutable. Share a separate
                # domestic claim across requests without overwriting its evidence.
                label_key = 'kr-label-' + hashlib.sha256(label_id.encode()).hexdigest()
                state = claim_label(registry, label_key, claim)
            if not state['claimed']:
                return wire([with_label(target_row,state['label'])])
            args = {'label_target':target}
        elif 'query' in args:
            # The phone can send a verified public label instead of its pixels.
            # Reuse matching catalog records; never insert from raw OCR.
            query_key = key(args['query'])
            known_packages = load('product_package_labels')['products']
            registry_matches = None
            label = next((r for r in known_packages
                          if query_key == key(' '.join(r[k] for k in ('brand','name','volume')))), None)
            if label is None:
                # Prefer all existing matches for broad brand/category searches.
                current = search_existing(args['query'])
                if current:
                    return wire(current)
                registry_matches = registry.search(args['query'])
                if registry_matches:
                    return wire([as_app_product(row) for row in registry_matches])
                label = next((r for r in known_packages
                              if query_key in {key(alias) for alias in r.get('search_aliases', ())}), None)
            if label is not None:
                facts = {k: label.get(k) for k in ProductIdentity.__dataclass_fields__}
                identity = ProductIdentity(**facts)
                if registry_matches is None:
                    registry_matches = registry.search(args['query'])
                found = [r for r in registry_matches if r['id'] == identity.product_id]
                if found:
                    return wire([as_app_product(r) for r in found])
                row = dict(identity=facts, single_product=True,
                           **{k: label[k] for k in ('source_url','source_title','source_text')})
                service = ProductDiscoveryService(registry=registry, search_existing=search_existing, resolve_public=lambda _: [])
                rows = service.ingest([row])['products']
                return wire([as_app_product(r) if 'ingredients' in r else r for r in rows])
        try:
            policy = _policy(clock())
        except (PermissionError,ValueError):
            return _response(503,{'code':'external_product_search_unavailable'})
        if p['budget_binding']['budget_ref'] != policy['binding']['budget_ref']:
            raise PermissionError('same cumulative budget required')
        quota = PublicProductMemberQuota(client=client, operation=operation, account_ref=original[1], participant=participant, request_id=request, clock=clock)
        reason = quota.preflight()
        if reason:
            return _response(409 if reason == 'existing_operation' else 429, {'code': 'product_search_' + reason})
        operation.check()
        provider = provider_factory(operation=operation, secrets_client=client_factory('secretsmanager'), clock=clock)
        budget = PublicProductBudget(db=db, operation=operation, budget_ref=policy['binding']['budget_ref'], clock=clock)
        try:
            reservation = budget.reserve(attempt_units=2 if 'image' in args else 1)
        except ProductBudgetUnavailable:
            return _response(429, {'code': 'product_search_capacity_unavailable'})
        try:
            decision = quota.reserve()
        except ValueError:
            if not operation._uncertain:
                budget.cancel_before_dispatch(reservation)
            raise
        if not decision['dispatch']:
            budget.cancel_before_dispatch(reservation)
            return _response(409 if decision['reason'] == 'existing_operation' else 429, {'code': 'product_search_' + decision['reason']})
        try:
            resolved = provider.discover(**args, budget=budget, reservation=reservation, authority=authority)
            if target is not None:
                stored = resolved and finish_label(registry, label_key, claim, resolved)
                rows = [with_label(target_row, resolved if stored else None)]
            else:
                result = ProductDiscoveryService(registry=registry, search_existing=search_existing, resolve_public=lambda _: resolved).ingest(resolved)
                rows = [as_app_product(row) if 'ingredients' in row else row for row in result['products']]
        except ProductProviderFailure:
            # Unknown transport outcome: no later DB calls, replay or refund.
            return _response(503, {'code': 'product_search_result_unconfirmed'})
        except ProductMemberChanged:
            if provider._confirmed_member_outcome is not None:
                quota.settle(provider._confirmed_member_outcome)
            return _response(401, {'code': 'member_product_session_changed'})
        quota.settle('completed' if (resolved if target is not None else rows) else 'failed')
        return wire(rows)

    return {(p['route']['method'], p['route']['path']): handle}
