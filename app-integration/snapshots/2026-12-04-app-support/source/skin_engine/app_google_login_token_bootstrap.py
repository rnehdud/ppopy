"""Invocation-owned Google capture/SDK proof using existing sealed TEST inputs.

No new key, credential, client discovery, cache or provider retry. Source proof
material is loaded only when preparing an original login's pre-COMMIT proof.
"""
import hashlib
import hmac
import json
import re

from .app_google_login_token_local import GoogleLoginTokenCaptureLocal,GoogleStoredTokenRevokeLocal,google_source_context
from .app_google_sdk_owner_local import GoogleSDKOwnerSignerLocal
from .app_apple_token_kms_local import KmsAppleTokenCipherLocal
from .app_apple_login_token_local import _policy as cipher_policy
from .app_withdrawal_provider_http import WithdrawalProviderHTTP
from .app_withdrawal_test_provider_bootstrap import binding_fields
from .app_withdrawal_provider_material_review import parse_google_only
from .config_loader import load


class OriginalGoogleLoginTokenBootstrap:
    def __init__(self, *, context, sdk_client_factory, key_arn, subject_key=None, original_login_response=None):
        self.context=google_source_context(context)
        if self.context is None or not callable(sdk_client_factory):
            raise ValueError('sealed Google TEST context and invocation-owned clients required')
        transport=cipher_policy()['kms_transport']
        if (type(key_arn) is not str or re.fullmatch(re.escape('arn:aws:kms:'+transport['region']+':'+transport['account_id']+':key/')
                +r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',key_arn) is None):
            raise ValueError('explicit existing Google token key ARN required')
        self.sdk,self.key_arn=sdk_client_factory,key_arn
        self.subject_key=subject_key
        if subject_key is not None and (type(subject_key) is not bytes or len(subject_key)<32):
            raise ValueError('existing Google subject key required')
        self.code_key=None if subject_key is None else hmac.new(subject_key,b'poppy:original-google-code-reference:v1',hashlib.sha256).digest()
        self._binding=binding_fields();self._db=None;self._auth_binding=None;self._stored_repository=None
        self._http=WithdrawalProviderHTTP(context=self.context)
        self._original_raw=None
        if original_login_response is not None:
            from .app_withdrawal_server_bootstrap_local import _actual_policy
            ref=_actual_policy()['secret_references']['original_login']
            self._original_raw=self._response_bytes(original_login_response,ref)
            from tools.p3_a05_app_auth_lambda import _keys
            if _keys(json.loads(self._original_raw))[1]!=subject_key:
                raise ValueError('same original Google subject key required')

    def __repr__(self):return '<OriginalGoogleLoginTokenBootstrap redacted>'

    @staticmethod
    def _response_bytes(response,ref):
        if (type(response) is not dict or response.get('ARN')!=ref['arn'] or response.get('Name')!=ref['name']
                or response.get('VersionId')!=ref['version_id'] or response.get('VersionStages')!=['AWSCURRENT']
                or 'SecretBinary' in response or type(response.get('SecretString')) is not str):
            raise ValueError('pinned Google signing input unavailable')
        raw=response['SecretString'].encode()
        if not 0<len(raw)<=load('app_withdrawal_server_bootstrap_local')['maximum_secret_bytes']:raise ValueError('bounded Google signing input required')
        return raw

    def _check(self,active=False):
        google_source_context(self.context)
        if active:self.context.require_active_request()
        if binding_fields()!=self._binding:raise RuntimeError('pinned Google provider settings changed')
        if self._db is not None and self._db._binding()!=self._auth_binding:
            raise RuntimeError('original Google auth database binding changed')
        if self._stored_repository is not None:self._stored_repository.check()

    def _read(self,ref):
        self._check(active=True)
        from botocore.config import Config
        p=load('app_withdrawal_provider_runtime_review')
        client=self.sdk('secretsmanager',region_name='ap-northeast-2',config=Config(
            connect_timeout=p['connect_timeout_seconds'],read_timeout=p['read_timeout_seconds'],
            retries={'total_max_attempts':1},proxies={}))
        c=client.meta.config
        if (c.region_name!='ap-northeast-2' or c.connect_timeout!=p['connect_timeout_seconds']
                or c.read_timeout!=p['read_timeout_seconds'] or c.retries.get('total_max_attempts')!=1 or c.proxies!={}):
            raise ValueError('owned single-attempt Google secret transport required')
        response=client.get_secret_value(SecretId=ref['arn'],VersionId=ref['version_id'],VersionStage='AWSCURRENT')
        self._check(active=True)
        return response

    def _client_secret(self):
        try:
            ref=self._binding['references']['google']
            value=parse_google_only(reference=ref,response=self._read(ref),source_context=self.context)
            return value._google_secret
        except Exception:raise RuntimeError('original Google signing material unconfirmed') from None

    def _proof_material(self):
        try:
            self._check(active=True)
            from .app_withdrawal_server_bootstrap_local import _actual_policy
            from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
            ref=_actual_policy()['secret_references']['withdrawal'];source=self.context._keys[0]
            if (ref['arn'],ref['version_id'])!=(source[1],source[2]) or self._original_raw is None:
                raise ValueError()
            raw=self._response_bytes(self._read(ref),ref)
            value=WithdrawalKeyMaterialLocal(original_login_secret=self._original_raw,
                withdrawal_secret=raw,deployment_context=self.context)
            if value._references._subject!=self.subject_key:raise ValueError()
            value.check();return value
        except Exception:raise RuntimeError('original Google owner signing material unconfirmed') from None

    def google_certificates(self,*args,**kwargs):
        self._check(active=True);return self._http.google_certificates(*args,**kwargs)

    def __call__(self,db,normalizer):
        self._check()
        from tools.p3_a05_app_auth_data_api import AppAuthDataApi
        from tools.app_withdrawal_reader_context_capture import SOURCE
        if (type(db) is not AppAuthDataApi or db._binding()['resourceArn']!=SOURCE
                or db._binding()['database']!='skinanalysis' or self._db is not None
                or self._stored_repository is not None or self.code_key is None or self._original_raw is None
                or normalizer._reference_key!=self.subject_key):
            raise ValueError('single original Google auth source/key required')
        self._db,self._auth_binding=db,db._binding()
        cipher=self._cipher()
        capture=GoogleLoginTokenCaptureLocal(db,request=self._http.oauth,cipher=cipher,
            client_id=self._binding['google_client_id'],client_secret=self._client_secret,normalizer=normalizer,
            code_reference_key=self.code_key,deployment_context=self.context)
        signer=GoogleSDKOwnerSignerLocal(signing_key=None,client_id=self._binding['google_client_id'],
            deployment_context=self.context,source_key_loader=self._proof_material)
        return capture,signer

    def stored_worker(self,db):
        self._check(active=True)
        if self._db is not None or self._stored_repository is not None:raise ValueError('single owned Google token operation required')
        from .app_stored_google_token_repository import StoredGoogleTokenRepository
        repo=StoredGoogleTokenRepository(db,context=self.context);self._stored_repository=repo
        return GoogleStoredTokenRevokeLocal(repo,request=self._http.oauth,cipher=self._cipher(),
            client_id=self._binding['google_client_id'],deployment_context=self.context,stored_repository=repo)

    def _cipher(self):
        from botocore.config import Config
        p=cipher_policy()['kms_transport']
        client=self.sdk('kms',region_name=p['region'],config=Config(connect_timeout=p['timeout_seconds'],
            read_timeout=p['timeout_seconds'],retries={'total_max_attempts':1},proxies={}))
        def authorize(action,key,aad):
            self._check(active=True)
            if action not in ('kms:Encrypt','kms:Decrypt') or key!=self.key_arn:return False
            try:
                from .app_identity import _ref
                value=json.loads(aad)
                if type(value) is not list or len(value)!=5 or value[:3]!=['google-refresh-v1','google',self._binding['google_client_id']]:return False
                _ref(value[3],'subject');_ref(value[4],'token');return True
            except Exception:return False
        return KmsAppleTokenCipherLocal(client,key_arn=self.key_arn,authorize=authorize,deployment_context=self.context)
