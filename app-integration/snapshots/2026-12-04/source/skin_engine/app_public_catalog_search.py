"""Current member, immutable reviewed catalog, no query storage/provider call."""
import base64
import json
import re
import unicodedata
from .app_account_postgres import PostgresAccountRepository
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresBearerSessionVerifier
from .app_participant_context import require_server_participant_context
from .app_session_route import _response
from .config_loader import load
from .miray_closed_loop_worker_http_test import HeldLoopEngineReview
from tools.consumer_engine_review import verify_review


def _pairs(pairs):
    value={}
    for key,item in pairs:
        if key in value:raise ValueError('duplicate product query key')
        value[key]=item
    return value


def _query(event,p):
    if type(event.get('isBase64Encoded',False)) is not bool:raise ValueError('explicit wire encoding required')
    raw=event.get('body')
    if type(raw) is not str or len(raw)>p['max_request_bytes']*2:raise ValueError('bounded product query required')
    if event.get('isBase64Encoded') is True:raw=base64.b64decode(raw,validate=True).decode('utf-8')
    if len(raw.encode())>p['max_request_bytes']:raise ValueError('bounded product query required')
    value=json.loads(raw,object_pairs_hook=_pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite query')))
    if (type(value) is not dict or set(value) not in ({'version','query'}, {'version','query','include_ingredients'})
            or value['version']!=p['version'] or type(value['query']) is not str
            or ('include_ingredients' in value and value['include_ingredients'] is not True)):
        raise ValueError('exact product query required')
    raw=value['query'];query=unicodedata.normalize('NFKC',' '.join(raw.split()))
    if (not 1<=len(query)<=p['maximum_query_characters'] or '\r' in raw or '\n' in raw or '@' in query
            or not re.search(r'[0-9a-z가-힣]',query.casefold())
            or re.search(r'(?:\+?82[- ]?)?0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}',query)):
        raise ValueError('product name only')
    return query, value.get('include_ingredients', False)


def compose_public_catalog_search_route(*,context,client_factory,catalog,manifest,expected_manifest_digest):
    require_public_runtime_context(context,'member_read')
    if not callable(client_factory):raise TypeError('original bounded public client factory required')
    review=HeldLoopEngineReview(catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest)
    initial=review.view();verify_review(initial['manifest'],initial['catalog'],expected_digest=initial['expected_manifest_digest'])
    from .member_catalog import from_source
    member_catalog = from_source(initial['catalog'])
    policy=load('app_public_catalog_search_review');baseline=json.dumps(policy,sort_keys=True,separators=(',',':'))
    expected=dict(version='1.0.0-public-catalog-search-20261021',scope='member_public_catalog_candidates_not_confirmation_or_recommendation',
        routes=dict(search=dict(method='POST',path='/api/v1/app/products/search')),max_request_bytes=1024,max_response_bytes=65536,
        maximum_query_characters=200,maximum_candidates=5,automatic_retry=False,automatic_confirmation=False,query_persistence=False,
        provider_calls=False,recommendation_bonus_from_search=False)
    if policy!=expected:raise PermissionError('exact public product search boundary required')
    def handle(event,operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context or operation._operation!='member_read':
            raise TypeError('same original public member search request required')
        operation.check()
        if json.dumps(load('app_public_catalog_search_review'),sort_keys=True,separators=(',',':'))!=baseline:raise PermissionError('public search contract changed')
        try:
            if type(event) is not dict or event.get('queryStringParameters') not in (None,{}):raise ValueError('fixed product search route only')
            query,include_ingredients=_query(event,policy)
            headers=event.get('headers') or {}
            if type(headers) is not dict:raise ValueError('fixed member authorization required')
            bearers=[v for k,v in headers.items() if str(k).lower()=='authorization']
            if len(bearers)!=1 or type(bearers[0]) is not str or re.fullmatch(r'Bearer [A-Za-z0-9_-]{32,200}',bearers[0]) is None:return _response(401,{'code':'member_search_session_required'})
            token=bearers[0][7:]
        except (ValueError,TypeError,UnicodeError):return _response(422,{'code':'invalid_product_query'})
        operation.check();client=client_factory('rds-data');operation.check()
        db=PublicRequestDataApi(client,operation=operation,purpose='account')
        verifier=PostgresBearerSessionVerifier(db.execute);accounts=PostgresAccountRepository(db.execute,db.begin,db.commit,db.rollback)
        try:
            participant=verifier.verify_for_member_access(token);original=require_server_participant_context(participant).participant_id
            original_account=accounts.current_member_account(original);operation.check()
        except (ValueError,PermissionError):return _response(401,{'code':'member_search_session_required'})
        held=review.view();verify_review(held['manifest'],held['catalog'],expected_digest=held['expected_manifest_digest'])
        try:
            result=member_catalog.search(query, include_ingredients=include_ingredients)
            if not result['candidates']:
                from .app_product_discovery_route import discovery_policy
                if discovery_policy()[1]:
                    from .app_product_discovery_store import PublicDiscoveredProductCatalog, display_category
                    rows=PublicDiscoveredProductCatalog(db=db,operation=operation,authority=operation.check).search(query)
                    result['candidates']=[dict(product_id=p['id'],brand=p['brand'],name=p['name'],
                        option=' · '.join(v for v in (p['variant'],p['volume']) if v),category=display_category(p) or '',
                        ingredient_evidence_status='review_required',recommendation_eligible=False,
                        requires_user_confirmation=True,source_url=None,provenance_hash=None) for p in rows]
            if include_ingredients:
                for candidate in result['candidates']:
                    candidate.setdefault('ingredient_disclosure', None)
        except ValueError:return _response(422,{'code':'invalid_product_query'})
        operation.check()
        try:
            current=verifier.verify_for_member_access(token)
            if require_server_participant_context(current).participant_id!=original:
                return _response(401,{'code':'member_search_session_changed'})
            if accounts.current_member_account(original)!=original_account:
                return _response(401,{'code':'member_search_session_changed'})
        except (ValueError,PermissionError):return _response(401,{'code':'member_search_session_changed'})
        # Bound the exact serialized response sent by _response, not its shorter UTF-8 representation.
        # If disclosures do not fit, withhold them rather than fail the whole product search.
        if include_ingredients:
            for candidate in reversed(result.get('candidates',[])):
                if len(json.dumps(result,separators=(',',':')).encode())<=policy['max_response_bytes']:break
                candidate['ingredient_disclosure']=None
        if (result.get('auto_confirmed') is not False or len(result.get('candidates',[]))>policy['maximum_candidates']
                or len(json.dumps(result,separators=(',',':')).encode())>policy['max_response_bytes']):raise PermissionError('bounded unconfirmed catalog candidates required')
        return _response(200,result)
    return {('POST','/api/v1/app/products/search'):handle}
