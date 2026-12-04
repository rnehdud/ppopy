"""Public original Google capture over the existing one-time code algorithm.

Capture is only one dependency of the login route. Native owner proof signing
and the complete route factory are separate; capture alone cannot mint login.
"""
import json

from .app_google_login_token_local import _GoogleLoginTokenCapture
from .app_public_apple_capture import _PublicCaptureScope, _OriginalIdentityCipher
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_provider_http import PublicLoginProviderHTTP
from .app_public_token_cipher import _binding
from .config_loader import load


def _policy():
    value = load('app_google_capture_contract')
    expected = dict(version='1.0.0', scope='google_original_code_capture_algorithm_no_admission',
        token_url='https://oauth2.googleapis.com/token', redirect_uri='', http_timeout_seconds=3,
        maximum_response_bytes=16384, maximum_code_bytes=1024, maximum_token_bytes=4096,
        maximum_ciphertext_bytes=8192, maximum_identity_age_seconds=30, reservation_lifetime_seconds=300,
        allowed_scopes=['openid', 'email', 'profile', 'https://www.googleapis.com/auth/userinfo.email',
                        'https://www.googleapis.com/auth/userinfo.profile'])
    if value != expected or json.dumps(value, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError('fixed Google capture algorithm required')
    return value


class PublicGoogleLoginTokenCapture(_GoogleLoginTokenCapture):
    def __init__(self, db, *, operation, http, kms_client, client_secret, normalizer, code_reference_key):
        if (type(operation) is not PublicRequestOperation or operation._operation != 'new_login'
                or type(db) is not PublicRequestDataApi or db._operation is not operation or db._purpose != 'account'
                or type(http) is not PublicLoginProviderHTTP or http._operation is not operation):
            raise TypeError('same original public Google login DB and HTTP request required')
        operation.check()
        self._operation = operation
        self._binding_snapshot = json.dumps(_binding(), sort_keys=True)
        cipher = _OriginalIdentityCipher(kms_client, operation)
        super().__init__(db, request=http.oauth, cipher=cipher,
            client_id=_binding()['client_ids']['google'], client_secret=client_secret,
            normalizer=normalizer, code_reference_key=code_reference_key, deployment_context=operation)

    def _adapters(self, db, **kwargs):
        # Constructor already checked each exact adapter and same operation.
        if kwargs['deployment_context'] is not self._operation:
            raise TypeError('same original Google operation required')
        return self._operation

    def _check_capture_context(self):
        self._operation.check()
        if json.dumps(_binding(), sort_keys=True) != self._binding_snapshot:
            raise PermissionError('original Google provider binding changed')

    def _capture_policy(self):
        self._check_capture_context()
        return _policy()

    def request_scope(self):
        return _PublicCaptureScope(self._operation).request_scope()

    def capture(self, *, identity, **kwargs):
        self._check_capture_context()
        self.cipher.bind(identity)
        return super().capture(identity=identity, **kwargs)

    def recover_captured(self, *, identity, **kwargs):
        self._check_capture_context()
        self.cipher.bind(identity)
        return super().recover_captured(identity=identity, **kwargs)


class PublicGoogleLoginRoute:
    """Exact public pair admitted through the shared Google HTTP algorithm."""
    @staticmethod
    def create(*, operation, session_verifier, normalizer, accounts, capture, owner):
        from .app_google_login_route import AppGoogleLoginRoute
        from .app_public_google_owner import PublicGoogleSDKOwnerSigner
        if (type(operation) is not PublicRequestOperation or operation._operation != 'new_login'
                or type(capture) is not PublicGoogleLoginTokenCapture or capture._operation is not operation
                or type(owner) is not PublicGoogleSDKOwnerSigner or owner._operation is not operation
                or capture.normalizer is not normalizer or owner.client_id != capture.client_id):
            raise TypeError('same original public Google capture and native owner pair required')
        class Route(AppGoogleLoginRoute):
            def _validate_pair(self, token_capture, sdk_owner_signer, google_identity):
                if token_capture is not capture or sdk_owner_signer is not owner or google_identity is not normalizer:
                    raise TypeError('original public Google route dependencies required')
        return Route(session_verifier=session_verifier, google_identity=normalizer, accounts=accounts,
                     token_capture=capture, sdk_owner_signer=owner)


def compose_public_google_login_route(*, context, client_factory, subject_key, client_secret_loader, signing_key_loader):
    """Lazy route assembly; pinned secret/key loaders are final-factory inputs."""
    import hashlib
    import hmac
    from .app_public_runtime_context import require_public_runtime_context
    from .app_google_identity import GoogleIdTokenVerifier
    from .app_provider_identity import ProviderIdentityNormalizer
    from .app_public_google_owner import PublicGoogleSDKOwnerSigner
    from .app_public_signup_history import PublicSignupAccountRepository
    from .app_account_session import AccountSessionService
    from .app_server_verifiers import PostgresBearerSessionVerifier
    require_public_runtime_context(context, 'member_read')
    if (not all(callable(value) for value in (client_factory, client_secret_loader, signing_key_loader))
            or type(subject_key) is not bytes or len(subject_key) < 32):
        raise ValueError('trusted Google subject key and material/client factories required')
    route = load('app_login_plan')['google_login']
    if route['path'] != '/api/v1/app/auth/google' or route['method'] != 'POST':
        raise ValueError('exact public Google route required')
    code_key = hmac.new(subject_key, b'poppy:original-google-code-reference:v1', hashlib.sha256).digest()
    def handle(event, operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context or operation._operation != 'new_login':
            raise TypeError('same original public Google dispatch required')
        operation.check()
        db = PublicRequestDataApi(client_factory('rds-data'), operation=operation, purpose='account')
        operation.check()
        http = PublicLoginProviderHTTP(operation=operation)
        normalizer = ProviderIdentityNormalizer('google', verify_credential=GoogleIdTokenVerifier(
            audience=_binding()['client_ids']['google'], request=http.google_certificates), reference_key=subject_key)
        owner = PublicGoogleSDKOwnerSigner(operation=operation, signing_key_loader=signing_key_loader)
        kms = client_factory('kms')
        operation.check()
        capture = PublicGoogleLoginTokenCapture(db, operation=operation, http=http, kms_client=kms,
            client_secret=lambda:client_secret_loader(operation), normalizer=normalizer, code_reference_key=code_key)
        accounts = AccountSessionService(PublicSignupAccountRepository(db))
        return PublicGoogleLoginRoute.create(operation=operation, session_verifier=PostgresBearerSessionVerifier(db.execute),
            normalizer=normalizer, accounts=accounts, capture=capture, owner=owner).handle(event)
    return {('POST', '/api/v1/app/auth/google'):handle}
