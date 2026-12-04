"""Public Apple capture adapter over the existing one-time code algorithm.

The caller supplies a pinned secret loader and original verifier factory. This
module does not select secrets, compose the final login route or enable public
traffic. Its crypto binding stays null until the separate live review.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json

from .app_apple_login_token_local import _AppleLoginTokenCapture
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_provider_http import PublicLoginProviderHTTP
from .app_public_token_cipher import PublicLoginTokenCipher,_binding
from .config_loader import load


def _policy():
    p=load('app_apple_capture_contract')
    expected={'version':'1.0.0','scope':'apple_original_code_capture_algorithm_no_admission',
        'token_url':'https://appleid.apple.com/auth/token','http_timeout_seconds':3,
        'maximum_response_bytes':16384,'maximum_code_bytes':1024,'maximum_token_bytes':4096,
        'maximum_ciphertext_bytes':8192,'maximum_verification_age_seconds':30}
    if p!=expected or json.dumps(p,sort_keys=True)!=json.dumps(expected,sort_keys=True):
        raise ValueError('fixed Apple capture algorithm required')
    return p


class _PublicCaptureScope:
    def __init__(self,operation):self.operation=operation
    @contextmanager
    def request_scope(self):
        self.operation.check()
        # Do not hide an acknowledged account COMMIT solely because intake
        # pauses afterward. DB/HTTP ports check immediately before their work.
        yield


class _OriginalIdentityCipher:
    def __init__(self,client,operation):
        self.client,self.operation=client,operation
        self.key_ref='kms-provider-token-v1:'+_binding()['token_key_arn']
        self.original=None
    def bind(self,identity):
        if self.original is not None:raise RuntimeError('original Apple identity already bound')
        self.original=PublicLoginTokenCipher(self.client,operation=self.operation,identity=identity)
        if self.original.key_ref!=self.key_ref:raise PermissionError('original token key changed')
    def encrypt(self,*args):return self.original.encrypt(*args)
    def decrypt(self,*args,**kwargs):return self.original.decrypt(*args,**kwargs)


class PublicAppleLoginTokenCapture(_AppleLoginTokenCapture):
    def __init__(self,db,*,operation,http,kms_client,client_secret,normalizer_factory,code_reference_key):
        if (type(operation) is not PublicRequestOperation or operation._operation!='new_login'
                or type(db) is not PublicRequestDataApi or db._operation is not operation or db._purpose!='account'
                or type(http) is not PublicLoginProviderHTTP or http._operation is not operation):
            raise TypeError('same original public login DB and HTTP request required')
        operation.check()
        self._operation=operation
        self._binding_identity=hashlib.sha256(json.dumps(_binding(),sort_keys=True).encode()).hexdigest()
        cipher=_OriginalIdentityCipher(kms_client,operation)
        super().__init__(db.execute,db.begin,db.commit,db.rollback,request=http.oauth,
            client_secret=client_secret,client_id=_binding()['client_ids']['apple'],
            normalizer_factory=normalizer_factory,cipher=cipher,code_reference_key=code_reference_key,
            deployment_context=operation,apple_keys_loader=http.apple_keys)

    def _capture_context(self,value):
        if value is not self._operation:raise TypeError('same public original request required')
        return _PublicCaptureScope(value)

    def _check_capture_context(self):
        self._operation.check()
        if hashlib.sha256(json.dumps(_binding(),sort_keys=True).encode()).hexdigest()!=self._binding_identity:
            raise PermissionError('original Apple provider binding changed')

    def _capture_policy(self):
        self._check_capture_context()
        return _policy()

    def capture(self,*,identity,**kwargs):
        self._check_capture_context()
        self.cipher.bind(identity)
        return super().capture(identity=identity,**kwargs)

    def recover_captured(self,*,identity,**kwargs):
        self._check_capture_context()
        self.cipher.bind(identity)
        return super().recover_captured(identity=identity,**kwargs)


from .app_apple_login_route import AppAppleLoginRoute


class PublicAppleLoginRoute(AppAppleLoginRoute):
    def _validate_capture(self,capture):
        if (type(capture) is not PublicAppleLoginTokenCapture
                or capture.normalizer_factory is not self.apple_identity_factory
                or capture.execute!=self.accounts.repository.execute
                or capture.execute!=self.session_verifier.execute
                or capture.execute!=self.challenges.execute):
            raise ValueError('same original public Apple capture and route required')


def compose_public_apple_login_route(*,context,client_factory,subject_key,client_secret_loader):
    """Join real verifier/capture/account handlers; material loading stays trusted.

    Final composition must supply the reviewed version-pinned material loader.
    No optional capture or token-less fallback is exposed by this composition.
    """
    from .app_public_runtime_context import require_public_runtime_context
    from .app_public_login_entry import PublicAppleLoginNonce
    from .app_apple_identity import AppleIdTokenVerifier
    from .app_provider_identity import ProviderIdentityNormalizer
    from .app_public_signup_history import PublicSignupAccountRepository
    from .app_account_session import AccountSessionService
    from .app_server_verifiers import PostgresBearerSessionVerifier
    from .app_apple_login_route import AppAppleLoginRoute
    require_public_runtime_context(context,'member_read')
    if (not callable(client_factory) or not callable(client_secret_loader)
            or type(subject_key) is not bytes or len(subject_key)<32):
        raise ValueError('trusted original subject key and material/client factories required')
    plan=load('app_login_plan')['apple_login']
    if plan['path']!='/api/v1/app/auth/apple' or plan['method']!='POST':
        raise ValueError('exact public Apple path required')
    code_key=hmac.new(subject_key,b'poppy:original-apple-code-reference:v1',hashlib.sha256).digest()
    def handle(event,operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context:
            raise TypeError('same original public dispatch required')
        operation.check()
        db=PublicRequestDataApi(client_factory('rds-data'),operation=operation,purpose='account')
        operation.check()
        http=PublicLoginProviderHTTP(operation=operation)
        keys=lambda nonce:ProviderIdentityNormalizer('apple',
            verify_credential=AppleIdTokenVerifier.from_config(expected_nonce=nonce,jwks_loader=http.apple_keys),
            reference_key=subject_key)
        kms=client_factory('kms')
        operation.check()
        capture=PublicAppleLoginTokenCapture(db,operation=operation,http=http,kms_client=kms,
            client_secret=lambda:client_secret_loader(operation),normalizer_factory=keys,code_reference_key=code_key)
        accounts=PublicSignupAccountRepository(db)
        route=PublicAppleLoginRoute(session_verifier=PostgresBearerSessionVerifier(db.execute),
            challenges=PublicAppleLoginNonce(db),apple_identity_factory=keys,
            accounts=AccountSessionService(accounts),token_capture=capture)
        return route.handle(event)
    return {('POST','/api/v1/app/auth/apple'):handle}
