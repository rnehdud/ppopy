"""Member-authenticated public lookup composition. No default registration/SDK."""
from datetime import datetime,timezone
import json
import re
import logging
from uuid import UUID
from .app_public_product_member_quota import PublicProductMemberQuota

from .app_account_access import AccountAccessService
from .app_account_postgres import PostgresAccountRepository
from .app_public_catalog_search import _query
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_product_budget import PublicProductBudget,ProductBudgetUnavailable
from .product_web_match import validate_product_query
from .app_public_product_provider import PublicProductProvider,ProductMemberChanged,ProductProviderFailure,_policy,_identity
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresBearerSessionVerifier
from .app_participant_context import require_server_participant_context
from .app_session_route import _response
from .config_loader import load
from .app_product_query_input import validate_product_only_input


def compose_public_product_lookup_route(*,context,client_factory,clock=lambda:datetime.now(timezone.utc),provider_factory=PublicProductProvider):
    require_public_runtime_context(context,'member_read')
    if not all(callable(c) for c in (client_factory,clock,provider_factory)):raise TypeError('trusted product composition inputs required')
    p=load('app_public_product_lookup_review');baseline=_identity(p)
    def handle(event,operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context or operation._operation!='member_intake':
            raise TypeError('same original public product intake request required')
        operation.check()
        if _identity(load('app_public_product_lookup_review'))!=baseline:raise PermissionError('original product lookup policy changed')
        try:
            if type(event) is not dict or event.get('queryStringParameters') not in (None,{}):raise ValueError()
            maximum=load('app_public_product_lookup_http_review')['maximum_query_characters']
            # Strict envelope, including the one-delivery random ID; catalog API stays unchanged.
            from .app_public_catalog_search import _pairs
            import base64
            if type(event.get('isBase64Encoded',False)) is not bool:raise ValueError()
            raw=event.get('body')
            if type(raw) is not str or len(raw)>p['max_request_bytes']*2:raise ValueError()
            if event.get('isBase64Encoded') is True:raw=base64.b64decode(raw,validate=True).decode('utf-8')
            if len(raw.encode())>p['max_request_bytes']:raise ValueError()
            value=json.loads(raw,object_pairs_hook=_pairs)
            if type(value) is dict and set(value)=={'version','query','request_id'}:return _response(428,{'code':'product_transfer_consent_required'})
            if type(value) is not dict:raise ValueError()
            notice=None
            if set(value)=={'version','query','request_id','query_scope'}:
                if value.pop('query_scope')!=load('app_product_query_input')['query_scope']:raise ValueError()
                # No implicit acceptance or fabricated overseas-transfer receipt.
                # Reject explicit personal context before any DB/provider access.
                validate_product_only_input(value['query'])
            elif set(value)=={'version','query','request_id','transfer_consent'}:
                consent=value.pop('transfer_consent')
                notice=load('app_public_product_transfer_review')
                if type(consent) is not dict or consent!={'version':notice['version'],'accepted':True} or type(consent.get('accepted')) is not bool:
                    return _response(428,{'code':'product_transfer_consent_required'})
            else:raise ValueError()
            request_id=value.pop('request_id')
            if type(request_id) is not str or str(UUID(request_id,version=4))!=request_id or UUID(request_id).version!=4:raise ValueError()
            query_event={**event,'body':json.dumps(value),'isBase64Encoded':False}
            query,_include_ingredients=_query(query_event,dict(version=p['version'],max_request_bytes=p['max_request_bytes'],maximum_query_characters=maximum))
            query=validate_product_query(query,dict(request=dict(maximum_query_characters=maximum)))
            if not re.search(r'[^\W\d_]',query,re.UNICODE):raise ValueError('product name required')
            headers=event.get('headers') or {}
            if type(headers) is not dict:raise ValueError()
            tokens=[v for k,v in headers.items() if str(k).lower()=='authorization']
            if len(tokens)!=1 or type(tokens[0]) is not str or re.fullmatch(r'Bearer [A-Za-z0-9_-]{32,200}',tokens[0]) is None:
                return _response(401,{'code':'member_product_session_required'})
            token=tokens[0][7:]
        except (TypeError,ValueError,UnicodeError):return _response(422,{'code':'invalid_product_query'})
        # Source-only candidate remains closed until actual reviewed binding.
        try:policy=_policy(clock())
        except (PermissionError,ValueError):return _response(503,{'code':'external_product_search_unavailable'})
        operation.check();client=client_factory('rds-data');operation.check()
        db=PublicRequestDataApi(client,operation=operation,purpose='account')
        verifier=PostgresBearerSessionVerifier(db.execute)
        accounts=PostgresAccountRepository(db.execute,db.begin,db.commit,db.rollback)
        access=AccountAccessService(accounts)
        original=None;participant=None
        def authority():
            nonlocal original,participant
            operation.check()
            try:
                participant=verifier.verify_for_member_access(token)
                access.member_context(participant=participant)
                participant_id=require_server_participant_context(participant).participant_id
                account_ref=accounts.account_for_participant(participant_id=participant_id)
                if original is None:original=(participant_id,account_ref)
                elif original!=(participant_id,account_ref):raise ProductMemberChanged('original member changed')
            except (ValueError,PermissionError):
                if operation._uncertain:raise RuntimeError('public member read unconfirmed') from None
                raise ProductMemberChanged('original member unavailable') from None
            operation.check()
        try:authority()
        except ProductMemberChanged:return _response(401,{'code':'member_product_session_required'})
        quota=PublicProductMemberQuota(client=client,operation=operation,account_ref=original[1],participant=participant,request_id=request_id,clock=clock)
        reason=quota.preflight()
        if reason:return _response(409 if reason=='existing_operation' else 429,{'code':'product_search_'+reason})
        operation.check();secrets=client_factory('secretsmanager');operation.check()
        provider=provider_factory(operation=operation,secrets_client=secrets,clock=clock)
        budget=PublicProductBudget(db=db,operation=operation,budget_ref=policy['binding']['budget_ref'],clock=clock)
        try:reservation=budget.reserve()
        except ProductBudgetUnavailable:return _response(429,{'code':'product_search_capacity_unavailable'})
        try:decision=quota.reserve()
        except ValueError:
            if operation._uncertain:raise
            budget.cancel_before_dispatch(reservation)
            try:authority()
            except ProductMemberChanged:return _response(401,{'code':'member_product_session_changed'})
            raise
        if not decision['dispatch']:
            budget.cancel_before_dispatch(reservation)
            return _response(409 if decision['reason']=='existing_operation' else 429,{'code':'product_search_'+decision['reason']})
        if notice is not None:quota.record_transfer(notice['version'])
        try:result=provider.lookup(query,budget=budget,reservation=reservation,authority=authority)
        except ProductProviderFailure as failure:
            # Only finite stage/status metadata. No raw exceptions, query,
            # provider body, key, member IDs or reservation IDs are logged.
            logging.getLogger(__name__).error('product_lookup_failure stage=%s http_status=%s',failure.stage,failure.http_status)
            code=('product_search_provider_auth_unavailable' if failure.http_status in (401,403)
                  else 'product_search_provider_capacity_unavailable' if failure.http_status==429
                  else 'product_search_result_unconfirmed')
            # Reservation is deliberately retained. No SDK, refund or retry
            # follows an unconfirmed provider outcome.
            return _response(503,{'code':code})
        except ProductMemberChanged:
            if provider._confirmed_member_outcome is not None:quota.settle(provider._confirmed_member_outcome)
            return _response(401,{'code':'member_product_session_changed'})
        if (type(result) is not dict or set(result)!={'provider','auto_confirmed','candidates'} or result['provider']!='openai_responses'
                or result['auto_confirmed'] is not False or type(result['candidates']) is not list or len(result['candidates'])>5):
            raise PermissionError('original unconfirmed public product result required')
        wire=dict(version=p['version'],**result)
        for row in wire['candidates']:row['requires_user_confirmation']=True
        if len(json.dumps(wire,ensure_ascii=False).encode())>p['max_response_bytes']:raise PermissionError('bounded public candidate result required')
        quota.settle('completed' if wire['candidates'] else 'failed')
        authority()
        return _response(200,wire)
    return {('POST',p['route']['path']):handle}
