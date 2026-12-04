"""Invocation-owned original Kakao capture/proof; no admin key discovery.

Reuses the existing source KMS key and source signing secret. The administrator
unlink worker remains held until separately pinned admin material is prepared.
"""
import hashlib,hmac,json
from .app_kakao_source_context import kakao_source_context
from .app_kakao_admin_target_local import KakaoAdminTargetCaptureLocal,policy as target_policy
from .app_kakao_sdk_owner_local import KakaoSDKOwnerSignerLocal
from .app_kakao_identity import KakaoAccessTokenVerifier
from .app_apple_login_token_local import _policy as cipher_policy
from .app_apple_token_kms_local import KmsAppleTokenCipherLocal
from .app_withdrawal_provider_http import WithdrawalProviderHTTP
from .app_withdrawal_test_provider_bootstrap import binding_fields
from .app_provider_identity import ProviderIdentityNormalizer
from .config_loader import load


class OriginalKakaoLoginBootstrap:
    def __init__(self,*,context,sdk_client_factory,key_arn,subject_key,original_login_response):
        self.context=kakao_source_context(context)
        p=cipher_policy()['kms_transport']
        if (self.context is None or not callable(sdk_client_factory) or type(key_arn) is not str
                or key_arn!=p['reviewed_key_arn'] or type(subject_key) is not bytes or len(subject_key)<32):
            raise ValueError('sealed original Kakao source/key/SDK required')
        self.sdk,self.key_arn,self.subject_key=sdk_client_factory,key_arn,subject_key
        self._binding=binding_fields();self._db=None;self._auth_binding=None;self._stored_repository=None;self._admin_loader=None
        self._http=WithdrawalProviderHTTP(context=self.context)
        from .app_withdrawal_server_bootstrap_local import _actual_policy
        from tools.p3_a05_app_auth_lambda import _keys
        self._original_raw=self._response_bytes(original_login_response,_actual_policy()['secret_references']['original_login'])
        if not hmac.compare_digest(_keys(json.loads(self._original_raw))[1],subject_key):
            raise ValueError('same original Kakao identity key required')

    def __repr__(self):return '<OriginalKakaoLoginBootstrap redacted>'

    @staticmethod
    def _response_bytes(response,ref):
        if (type(response) is not dict or response.get('ARN')!=ref['arn'] or response.get('Name')!=ref['name']
                or response.get('VersionId')!=ref['version_id'] or response.get('VersionStages')!=['AWSCURRENT']
                or 'SecretBinary' in response or type(response.get('SecretString')) is not str):
            raise ValueError('pinned Kakao signing input unavailable')
        raw=response['SecretString'].encode()
        if not 0<len(raw)<=load('app_withdrawal_server_bootstrap_local')['maximum_secret_bytes']:
            raise ValueError('bounded Kakao signing input required')
        return raw

    def _check(self,*,active=False):
        kakao_source_context(self.context)
        if active:self.context.require_active_request()
        if binding_fields()!=self._binding:raise ValueError('original Kakao provider settings changed')
        if self._db is not None and self._db._binding()!=self._auth_binding:
            raise ValueError('original Kakao auth source changed')
        if self._stored_repository is not None:self._stored_repository.check()

    @property
    def verification_request(self):
        self._check();return self._http.kakao_verify

    def __call__(self,db,normalizer):
        self._check()
        from tools.p3_a05_app_auth_data_api import AppAuthDataApi
        from tools.app_withdrawal_reader_context_capture import SOURCE
        if (type(db) is not AppAuthDataApi or db._binding()['resourceArn']!=SOURCE
                or db._binding()['database']!='skinanalysis' or self._db is not None or self._stored_repository is not None
                or type(normalizer) is not ProviderIdentityNormalizer or normalizer._provider!='kakao'
                or not hmac.compare_digest(normalizer._reference_key,self.subject_key)
                or type(normalizer._verify_credential) is not KakaoAccessTokenVerifier
                or normalizer._verify_credential._app_id!=self._binding['kakao_app_id']
                or normalizer._verify_credential._request!=self._http.kakao_verify):
            raise ValueError('single original Kakao source/key/verifier required')
        self._db,self._auth_binding=db,db._binding()
        capture=KakaoAdminTargetCaptureLocal(verifier=normalizer._verify_credential,reference_key=self.subject_key,
            cipher=self._cipher(),deployment_context=self.context,source_db=db)
        signer=KakaoSDKOwnerSignerLocal(signing_key=None,deployment_context=self.context,source_key_loader=self._proof_material)
        return capture,signer

    @classmethod
    def for_stored_worker(cls,*,context,sdk_client_factory,key_arn):
        """Pin public admin configuration before any source secret or mutation."""
        from .app_kakao_admin_material_local import KakaoAdminMaterialLoader
        from .app_withdrawal_server_bootstrap_local import _actual_policy
        from tools.p3_a05_app_auth_lambda import _keys
        from botocore.config import Config
        ctx=kakao_source_context(context)
        if ctx is None or key_arn!=cipher_policy()['kms_transport']['reviewed_key_arn']:
            raise ValueError('sealed original Kakao worker source/key required')
        loader=KakaoAdminMaterialLoader(context=ctx,sdk_client_factory=sdk_client_factory)
        loader.check_prepared();ctx.require_active_request()
        try:
            p=load('app_withdrawal_provider_runtime_review')
            client=sdk_client_factory('secretsmanager',region_name='ap-northeast-2',config=Config(
                connect_timeout=p['connect_timeout_seconds'],read_timeout=p['read_timeout_seconds'],
                retries={'total_max_attempts':1},proxies={}))
            meta=client.meta;c=meta.config
            if (meta.region_name!='ap-northeast-2' or meta.endpoint_url!='https://secretsmanager.ap-northeast-2.amazonaws.com'
                    or c.region_name!='ap-northeast-2' or c.connect_timeout!=p['connect_timeout_seconds']
                    or c.read_timeout!=p['read_timeout_seconds'] or type(c.retries.get('total_max_attempts')) is not int
                    or c.retries.get('total_max_attempts')!=1 or c.proxies!={}):raise ValueError()
            ref=_actual_policy()['secret_references']['original_login']
            response=client.get_secret_value(SecretId=ref['arn'],VersionId=ref['version_id'],VersionStage='AWSCURRENT')
            ctx.require_active_request();loader.check_prepared()
            raw=cls._response_bytes(response,ref);subject=_keys(json.loads(raw))[1]
            value=cls(context=ctx,sdk_client_factory=sdk_client_factory,key_arn=key_arn,
                subject_key=subject,original_login_response=response)
            value._admin_loader=loader;return value
        except Exception:raise RuntimeError('original Kakao worker identity material unconfirmed') from None

    def stored_worker(self,db):
        self._check(active=True)
        if self._db is not None or self._stored_repository is not None:
            raise ValueError('single owned Kakao target operation required')
        from .app_kakao_admin_material_local import KakaoAdminMaterialLoader
        from .app_stored_kakao_target_repository import StoredKakaoTargetRepository
        from .app_kakao_admin_target_local import KakaoAdminTargetUnlinkLocal
        loader=self._admin_loader or KakaoAdminMaterialLoader(context=self.context,sdk_client_factory=self.sdk)
        loader.check_prepared()
        repo=StoredKakaoTargetRepository(db,context=self.context);self._stored_repository=repo
        return KakaoAdminTargetUnlinkLocal(repo,request=self._http.kakao_admin_unlink,cipher=self._cipher(),
            reference_key=self.subject_key,admin_key_loader=loader,deployment_context=self.context,stored_repository=repo)

    def _proof_material(self):
        try:
            self._check(active=True)
            from .app_withdrawal_server_bootstrap_local import _actual_policy
            from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
            from botocore.config import Config
            ref=_actual_policy()['secret_references']['withdrawal'];source=self.context._keys[0]
            if (ref['arn'],ref['version_id'])!=(source[1],source[2]):raise ValueError()
            p=load('app_withdrawal_provider_runtime_review')
            client=self.sdk('secretsmanager',region_name='ap-northeast-2',config=Config(
                connect_timeout=p['connect_timeout_seconds'],read_timeout=p['read_timeout_seconds'],
                retries={'total_max_attempts':1},proxies={}))
            c=client.meta.config
            if (c.region_name!='ap-northeast-2' or c.connect_timeout!=p['connect_timeout_seconds']
                    or c.read_timeout!=p['read_timeout_seconds'] or c.retries.get('total_max_attempts')!=1 or c.proxies!={}):raise ValueError()
            response=client.get_secret_value(SecretId=ref['arn'],VersionId=ref['version_id'],VersionStage='AWSCURRENT')
            self._check(active=True)
            value=WithdrawalKeyMaterialLocal(original_login_secret=self._original_raw,
                withdrawal_secret=self._response_bytes(response,ref),deployment_context=self.context)
            if not hmac.compare_digest(value._references._subject,self.subject_key):raise ValueError()
            value.check();return value
        except Exception:raise RuntimeError('original Kakao owner signing material unconfirmed') from None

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
                v=json.loads(aad)
                if type(v) is not list or len(v)!=5 or v[:3]!=[target_policy()['cipher_purpose'],'kakao',str(self._binding['kakao_app_id'])]:return False
                _ref(v[3],'subject');_ref(v[4],'target');return True
            except Exception:return False
        return KmsAppleTokenCipherLocal(client,key_arn=self.key_arn,authorize=authorize,deployment_context=self.context)
