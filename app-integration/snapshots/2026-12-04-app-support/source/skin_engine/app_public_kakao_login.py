"""Public Kakao login over shared capture/account/proof algorithms.

No admin key, unlink HTTP, ambient SDK, TEST key or active public binding.
The caller supplies the final reviewed material/client factory.
"""
from datetime import datetime,timezone
import hashlib
import hmac
import json
import re
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .app_kakao_admin_target_local import _KakaoAdminTargetCapture
from .app_kakao_sdk_owner_local import _KakaoSDKOwnerSigner
from .app_kakao_identity import KakaoAccessTokenVerifier
from .app_kakao_login_route import AppKakaoLoginRoute
from .app_public_apple_capture import _OriginalIdentityCipher,_PublicCaptureScope
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_provider_http import PublicLoginProviderHTTP
from .app_public_token_cipher import _binding
from .config_loader import load


def _capture_contract():
    p=load('app_kakao_capture_contract')
    expected=dict(version='1.0.0',scope='kakao_original_target_capture_algorithm_no_admission',
        cipher_purpose='kakao-admin-target-v1',maximum_plaintext_bytes=256,
        maximum_ciphertext_bytes=8192,maximum_identity_age_seconds=30)
    if p!=expected or json.dumps(p,sort_keys=True)!=json.dumps(expected,sort_keys=True):
        raise ValueError('fixed Kakao capture contract required')
    return p


def _owner_policy():
    p=load('app_public_kakao_owner_review')
    expected=dict(version='1.0.0',kind='kakao_sdk_owner_binding',digest_domain='poppy-kakao-sdk-owner-v1',
        bundle_identifier='com.miraylab.poppy',maximum_payload_bytes=1536,maximum_envelope_bytes=2048,
        maximum_identity_age_seconds=30,maximum_token_bytes=2048,nonce_bytes=32,
        maximum_session_days=load('beta_privacy')['retention']['service_data_retention_days'],
        signature='pinned_P256_SHA256_raw64')
    if (set(p)!={'version','scope','proof_scope','public_key_sha256','app_id','session_vault_contract_version','algorithm'}
            or p['version']!='1.0.0-public-kakao-owner-review-20261020'
            or p['scope']!='public_original_kakao_native_owner_not_TEST_proof'
            or p['proof_scope']!='poppy_public_v1_binding_kakao_sdk_owner'
            or type(p['app_id']) is not int or p['app_id']!=load('app_login_plan')['kakao_login']['expected_app_id']
            or p['session_vault_contract_version']!='1.0.0-public-kakao-sdk-owner'
            or type(p['public_key_sha256']) is not str or not re.fullmatch('[0-9a-f]{64}',p['public_key_sha256'])
            or p['algorithm']!=expected or json.dumps(p['algorithm'],sort_keys=True)!=json.dumps(expected,sort_keys=True)):
        raise PermissionError('reviewed public Kakao ownership pin required')
    return p


class PublicKakaoAdminTargetCapture(_KakaoAdminTargetCapture):
    def __init__(self,*,operation,db,http,kms_client,verifier,reference_key,
                 clock=lambda:datetime.now(timezone.utc),random_bytes=secrets.token_bytes):
        if (type(operation) is not PublicRequestOperation or operation._operation!='new_login'
                or type(db) is not PublicRequestDataApi or db._operation is not operation or db._purpose!='account'
                or type(http) is not PublicLoginProviderHTTP or http._operation is not operation
                or type(verifier) is not KakaoAccessTokenVerifier
                or verifier._app_id!=load('app_login_plan')['kakao_login']['expected_app_id']
                or getattr(verifier._request,'__self__',None) is not http
                or getattr(verifier._request,'__func__',None) is not PublicLoginProviderHTTP.kakao_verify
                or type(reference_key) is not bytes or len(reference_key)<32
                or not callable(clock) or not callable(random_bytes)):
            raise TypeError('same original public Kakao DB/HTTP/verifier required')
        operation.check()
        self._context=operation
        self._source_db=db;self._source_binding=db._binding()
        self._snapshot=json.dumps([_binding(),_capture_contract()],sort_keys=True)
        self.verifier,self.reference_key=verifier,reference_key
        self.cipher=_OriginalIdentityCipher(kms_client,operation)
        self.clock,self.random=clock,random_bytes
        self._used=False

    def __repr__(self):return '<PublicKakaoAdminTargetCapture redacted>'

    def check(self,*,active=False):
        self._context.check()
        if (self._source_db._binding()!=self._source_binding
                or json.dumps([_binding(),_capture_contract()],sort_keys=True)!=self._snapshot):
            raise PermissionError('original public Kakao capture binding changed')

    def _capture_policy(self):self.check();return _capture_contract()
    def _captured_source_checker(self):return self.check
    def request_scope(self):return _PublicCaptureScope(self._context).request_scope()

    def _encrypt(self,plain,aad,identity):
        self.cipher.bind(identity)
        return self.cipher.encrypt(plain,aad)

    def capture(self,**kwargs):
        self.check()
        if self._used:raise PermissionError('original Kakao capture already consumed')
        self._used=True
        return super().capture(**kwargs)


class PublicKakaoSDKOwnerSigner(_KakaoSDKOwnerSigner):
    def __init__(self,*,operation,signing_key_loader,clock=lambda:datetime.now(timezone.utc),random_bytes=secrets.token_bytes):
        if (type(operation) is not PublicRequestOperation or operation._operation!='new_login'
                or not callable(signing_key_loader) or not callable(clock) or not callable(random_bytes)):
            raise TypeError('original public Kakao request and trusted key loader required')
        operation.check()
        self._context=operation;self._snapshot=json.dumps(_owner_policy(),sort_keys=True)
        self._loader=signing_key_loader;self.clock,self.random=clock,random_bytes;self._used=False

    def __repr__(self):return '<PublicKakaoSDKOwnerSigner redacted>'

    def _check(self):
        self._context.check()
        if json.dumps(_owner_policy(),sort_keys=True)!=self._snapshot:
            raise PermissionError('original Kakao owner binding changed')

    def _policy(self):self._check();return _owner_policy()['algorithm']

    def _material(self):
        self._check()
        if self._used:raise PermissionError('Kakao signing material already used')
        self._used=True
        key=self._loader(self._context)
        self._check()
        if not isinstance(key,ec.EllipticCurvePrivateKey) or not isinstance(key.curve,ec.SECP256R1):
            raise ValueError('pinned P-256 signing key required')
        raw=key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
        if hashlib.sha256(raw).hexdigest()!=_owner_policy()['public_key_sha256']:
            raise PermissionError('Kakao public signing key mismatch')
        return key,_owner_policy()['proof_scope']


class PublicKakaoLoginRoute(AppKakaoLoginRoute):
    def _validate_pair(self,token_capture,sdk_owner_signer,kakao_identity,accounts):
        from .app_provider_identity import ProviderIdentityNormalizer
        if (type(token_capture) is not PublicKakaoAdminTargetCapture
                or type(sdk_owner_signer) is not PublicKakaoSDKOwnerSigner
                or token_capture._context is not sdk_owner_signer._context
                or type(kakao_identity) is not ProviderIdentityNormalizer or kakao_identity._provider!='kakao'
                or token_capture.verifier is not kakao_identity._verify_credential
                or not hmac.compare_digest(token_capture.reference_key,kakao_identity._reference_key)
                or accounts.repository.execute!=token_capture._source_db.execute):
            raise TypeError('same original public Kakao login dependencies required')
        token_capture.check();sdk_owner_signer._check()

    def _account_owner(self):
        from .app_kakao_sdk_owner_local import _issue_original_kakao_owner
        return _issue_original_kakao_owner(self.sdk_owner_signer,self.sdk_owner_signer._context)

    def _owner_requested(self,payload):return True
    def _owner_contract_version(self):return _owner_policy()['session_vault_contract_version']


def compose_public_kakao_login_route(*,context,client_factory,subject_key,signing_key_loader):
    from .app_public_runtime_context import require_public_runtime_context
    from .app_provider_identity import ProviderIdentityNormalizer
    from .app_public_signup_history import PublicSignupAccountRepository
    from .app_account_session import AccountSessionService
    from .app_server_verifiers import PostgresBearerSessionVerifier
    require_public_runtime_context(context,'member_read')
    if (not callable(client_factory) or not callable(signing_key_loader)
            or type(subject_key) is not bytes or len(subject_key)<32):
        raise ValueError('trusted Kakao key and client factories required')
    p=load('app_login_plan')['kakao_login']
    if p['path']!='/api/v1/app/auth/kakao' or p['method']!='POST':raise ValueError('exact Kakao route required')
    def handle(event,operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context or operation._operation!='new_login':
            raise TypeError('same original public Kakao dispatch required')
        operation.check()
        db=PublicRequestDataApi(client_factory('rds-data'),operation=operation,purpose='account')
        operation.check();http=PublicLoginProviderHTTP(operation=operation)
        verifier=KakaoAccessTokenVerifier(expected_app_id=p['expected_app_id'],request=http.kakao_verify)
        identity=ProviderIdentityNormalizer('kakao',verify_credential=verifier,reference_key=subject_key)
        owner=PublicKakaoSDKOwnerSigner(operation=operation,signing_key_loader=signing_key_loader)
        kms=client_factory('kms');operation.check()
        capture=PublicKakaoAdminTargetCapture(operation=operation,db=db,http=http,kms_client=kms,verifier=verifier,reference_key=subject_key)
        accounts=AccountSessionService(PublicSignupAccountRepository(db))
        return PublicKakaoLoginRoute(session_verifier=PostgresBearerSessionVerifier(db.execute),kakao_identity=identity,
            accounts=accounts,token_capture=capture,sdk_owner_signer=owner).handle(event)
    return {('POST','/api/v1/app/auth/kakao'):handle}
