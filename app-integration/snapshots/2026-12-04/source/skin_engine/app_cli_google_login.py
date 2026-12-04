"""Opt-in PC browser login, reusing Google identity/capture/account algorithms.

No dispatcher, gateway, OAuth origin or runtime is activated here. A dedicated
route changes only the trusted code exchange origin. The existing native route
keeps its exact policy. Google refresh credentials remain encrypted on server.
"""
import hashlib
import hmac
import json

from .app_google_login_route import AppGoogleLoginRoute, _response
from .app_public_google_capture import PublicGoogleLoginTokenCapture, _policy as native_capture_policy
from .app_public_dispatch import PublicRequestOperation
from .app_public_token_cipher import _binding
from .config_loader import load


def cli_policy():
    p=load('app_cli_browser_login')
    if (p['version']!='poppy-cli-browser-login-v1' or p['provider']!='google'
            or p['browser_origin']!='http://127.0.0.1:8765'
            or p['path']!='/api/v1/app/auth/cli/google' or p['method']!='POST'
            or p['session_path']!='/api/v1/app/auth/cli/session'
            or p['operation']!='new_login' or p['native_owner_proof'] is not False
            or p['same_provider_account_binding'] is not True
            or p['client_secret_location']!='existing_server_secret_only'
            or p['session_refresh']!='explicit_reauthentication'
            or p['provider_scopes']!=['openid','email','profile']):
        raise PermissionError('Exact CLI browser login contract required')
    return p


class PublicCliGoogleCapture(PublicGoogleLoginTokenCapture):
    def __init__(self,*args,**kwargs):
        self._cli_snapshot=json.dumps(cli_policy(),sort_keys=True)
        super().__init__(*args,**kwargs)

    def _capture_policy(self):
        self._check_capture_context()
        p=cli_policy()
        if json.dumps(p,sort_keys=True)!=self._cli_snapshot:
            raise PermissionError('CLI login contract changed')
        return {**native_capture_policy(),'redirect_uri':p['browser_origin']}


class PublicCliGoogleLoginRoute(AppGoogleLoginRoute):
    def _validate_pair(self,token_capture,sdk_owner_signer,google_identity):
        if (type(token_capture) is not PublicCliGoogleCapture
                or token_capture.normalizer is not google_identity
                or sdk_owner_signer is not None
                or self.accounts.repository.execute!=token_capture.execute):
            raise TypeError('Same original CLI capture, identity and account database required')

    def handle(self,event):
        p=cli_policy()
        if p['runtime_enabled'] is not True:
            return _response(503,{'code':'cli_login_not_enabled'})
        if (not isinstance(event,dict) or event.get('rawPath')!=p['path']
                or event.get('requestContext',{}).get('http',{}).get('method')!=p['method']):
            return _response(404,{'code':'not_found'})
        # The shared parser retains bearer, size, exact fields, query rejection,
        # credential verification and irreversible one-time capture semantics.
        return super().handle({**event,'rawPath':load('app_login_plan')['google_login']['path']})


def compose_cli_google_login_route(*,context,client_factory,subject_key,client_secret_loader):
    from .app_public_runtime_context import require_public_runtime_context
    from .app_public_data_api import PublicRequestDataApi
    from .app_public_provider_http import PublicLoginProviderHTTP
    from .app_google_identity import GoogleIdTokenVerifier
    from .app_provider_identity import ProviderIdentityNormalizer
    from .app_public_signup_history import PublicSignupAccountRepository
    from .app_account_session import AccountSessionService
    from .app_server_verifiers import PostgresBearerSessionVerifier
    require_public_runtime_context(context,'member_read')
    p=cli_policy()
    if (not callable(client_factory) or not callable(client_secret_loader)
            or type(subject_key) is not bytes or len(subject_key)<32):
        raise TypeError('Trusted original Google login material required')
    code_key=hmac.new(subject_key,b'poppy:original-google-code-reference:v1',hashlib.sha256).digest()
    def handle(event,operation):
        if (type(operation) is not PublicRequestOperation or operation._context is not context
                or operation._operation!='new_login'):
            raise TypeError('Same original CLI login dispatch required')
        operation.check()
        if cli_policy()!=p or p['runtime_enabled'] is not True:
            return _response(503,{'code':'cli_login_not_enabled'})
        db=PublicRequestDataApi(client_factory('rds-data'),operation=operation,purpose='account')
        http=PublicLoginProviderHTTP(operation=operation)
        normalizer=ProviderIdentityNormalizer('google',verify_credential=GoogleIdTokenVerifier(
            audience=_binding()['client_ids']['google'],request=http.google_certificates),reference_key=subject_key)
        capture=PublicCliGoogleCapture(db,operation=operation,http=http,kms_client=client_factory('kms'),
            client_secret=lambda:client_secret_loader(operation),normalizer=normalizer,code_reference_key=code_key)
        return PublicCliGoogleLoginRoute(session_verifier=PostgresBearerSessionVerifier(db.execute),
            google_identity=normalizer,accounts=AccountSessionService(PublicSignupAccountRepository(db)),
            token_capture=capture).handle(event)
    return {(p['method'],p['path']):handle}
