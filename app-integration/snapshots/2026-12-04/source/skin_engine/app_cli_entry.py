"""Separate CLI routes; all existing app requests retain their original entry.

The package must be independently sealed/admitted. This source does not mutate
the existing dispatcher contracts, provider secret, permissions or gateway.
"""
import hashlib
import json
import os
from pathlib import Path

from .app_cli_google_login import cli_policy,compose_cli_google_login_route
from .app_public_dispatch import PublicAuthDispatcher,PublicRequestOperation,_identity
from .app_session_route import _response

ROOT=Path(__file__).resolve().parents[1]


class CliDispatcher(PublicAuthDispatcher):
    @staticmethod
    def _route_contract():
        p=cli_policy()
        return {('POST',p['path']):'new_login',('GET',p['session_path']):'member_read'},_identity(p)


def compose_cli_routes(context,clients):
    from .app_public_runtime_context import require_public_runtime_context
    from .app_public_login_material import PublicLoginMaterial
    from .app_public_data_api import PublicRequestDataApi
    from .app_server_verifiers import PostgresBearerSessionVerifier
    from .app_account_postgres import PostgresAccountRepository,_rows
    require_public_runtime_context(context,'member_read')
    p=cli_policy()

    def check(operation,kind):
        if (type(operation) is not PublicRequestOperation or operation._context is not context
                or operation._operation!=kind or cli_policy()!=p):
            raise PermissionError('Same CLI operation and policy required')
        operation.check()
        return p['runtime_enabled'] is True

    def login(event,operation):
        if not check(operation,'new_login'):return _response(503,{'code':'cli_login_not_enabled'})
        loader=PublicLoginMaterial(clients('secretsmanager'),operation=operation)
        subject=loader.identity_keys()[1]
        def secret(original):
            if original is not operation:raise PermissionError('Same CLI login material required')
            return loader.google_client_secret()
        routes=compose_cli_google_login_route(context=context,client_factory=clients,
            subject_key=subject,client_secret_loader=secret)
        return routes[('POST',p['path'])](event,operation)

    def whoami(event,operation):
        if not check(operation,'member_read'):return _response(503,{'code':'cli_login_not_enabled'})
        headers=event.get('headers')
        if (not isinstance(headers,dict) or event.get('body') not in (None,'')
                or event.get('rawQueryString','') or event.get('queryStringParameters') not in (None,{})):
            return _response(400,{'code':'invalid_request'})
        auth=[v for k,v in headers.items() if str(k).lower()=='authorization']
        if len(auth)!=1 or not isinstance(auth[0],str) or not auth[0].startswith('Bearer '):
            return _response(401,{'code':'session_required'})
        token=auth[0][7:]
        db=PublicRequestDataApi(clients('rds-data'),operation=operation,purpose='account')
        tx=db.begin_read_only()
        try:
            def execute(sql,params=None,**kwargs):return db.execute(sql,params,transaction_id=tx,**kwargs)
            verifier=PostgresBearerSessionVerifier(execute)
            repository=PostgresAccountRepository(execute,None,None,None)
            def read():
                participant=verifier.verify_for_member_access(token)
                account=repository.current_member_account(participant.participant_id)
                rows=_rows(execute('''SELECT to_char(p.expires_at AT TIME ZONE 'UTC',
                    'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at
                    FROM service.participant_session p JOIN service.app_account_participant m USING(participant_id)
                    WHERE p.participant_id=CAST(:participant AS uuid) AND m.account_ref=:account
                    AND p.token_digest=decode(:digest,'hex') AND p.expires_at>clock_timestamp()''',
                    {'participant':participant.participant_id,'account':account,
                     'digest':hashlib.sha256(token.encode()).hexdigest()},formatted=True))
                if len(rows)!=1:raise PermissionError('Session changed')
                return {'account_ref':account,'expires_at':rows[0]['expires_at'],'active':True}
            result=read();operation.check()
            if read()!=result:raise PermissionError('Session changed')
        except (ValueError,PermissionError):
            return _response(401,{'code':'session_required'})
        finally:
            if not db._poisoned and not operation._uncertain:db.rollback(tx)
        operation.check()
        return _response(200,result)
    return {('POST',p['path']):login,('GET',p['session_path']):whoami}


def auth_handler(event,context):
    if type(event) is dict and event.get('source')=='ppopy-member-agent-job-v1':
        from .kb_preview.member_agent_jobs import dispatch
        return dispatch(event,lambda request:auth_handler(request,context))
    if isinstance(event,dict) and isinstance(event.get('requestContext'),dict):
        http=event['requestContext'].get('http')
        key=(http.get('method') if isinstance(http,dict) else None,event.get('rawPath'))
    else:key=(None,None)
    if key not in (('POST','/api/v1/app/auth/cli/google'),('GET','/api/v1/app/auth/cli/session')):
        from .app_product_discovery_entry import auth_handler as original
        return original(event,context)
    clients=None
    try:
        from .app_public_bootstrap import bootstrap_public_context
        from .app_public_sdk import PublicSDKClients
        runtime=bootstrap_public_context(package_root=ROOT,source_manifest=(ROOT/'public-source-manifest.json').read_bytes(),
            environment=os.environ,invoked_function_arn=context.invoked_function_arn)
        clients=PublicSDKClients(context=runtime)
        return CliDispatcher(context=runtime,routes=compose_cli_routes(runtime,clients)).dispatch(event)
    except Exception:
        return _response(503,{'code':'temporarily_unavailable'})
    finally:
        if clients is not None:clients.close()
