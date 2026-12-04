"""Paired original-login factory using the existing sealed TEST provider scope.

No environment/client/key discovery or activation. The invocation-owned SDK
factory must register and close its clients once, as the auth Lambda already
does. Only the version-pinned Apple secret is read; Google is not fetched.
"""
import hashlib
import hmac
import json

from .app_apple_login_token_local import (
    AppleLoginClientSecretLocal,AppleLoginTokenCaptureLocal,AppleStoredTokenRevokeLocal,require_token_context,_policy,
)
from .app_apple_token_kms_local import KmsAppleTokenCipherLocal
from .app_withdrawal_provider_http import WithdrawalProviderHTTP
from .app_withdrawal_test_provider_bootstrap import binding_fields
from .app_withdrawal_provider_material_review import parse_apple_only
from .config_loader import load


class OriginalAppleLoginTokenBootstrap:
    def __init__(self, *, context, sdk_client_factory, key_arn, subject_key=None):
        self.context=require_token_context(context)
        if (self.context is None or not callable(sdk_client_factory)
                or subject_key is not None and (type(subject_key) is not bytes or len(subject_key)<32)):
            raise ValueError('existing sealed provider context and invocation-owned clients required')
        self.sdk,self.key_arn=sdk_client_factory,key_arn
        self.code_key=None if subject_key is None else hmac.new(subject_key,b'poppy:original-apple-code-reference:v1',hashlib.sha256).digest()
        self._binding=binding_fields()
        self._db=None
        self._auth_binding=None
        self._stored_repository=None

    def __repr__(self):return '<OriginalAppleLoginTokenBootstrap redacted>'

    def _check(self,active=False):
        require_token_context(self.context,active=active)
        if binding_fields()!=self._binding:
            raise RuntimeError('pinned Apple provider settings changed')
        if self._db is not None and self._db._binding()!=self._auth_binding:
            raise RuntimeError('original auth database binding changed')
        if self._stored_repository is not None:self._stored_repository.check()

    def _client_secret(self):
        self._check(active=True)
        policy=load('app_withdrawal_provider_runtime_review')
        from botocore.config import Config
        client=self.sdk('secretsmanager',region_name='ap-northeast-2',config=Config(
            connect_timeout=policy['connect_timeout_seconds'],read_timeout=policy['read_timeout_seconds'],
            retries={'total_max_attempts':1},proxies={}))
        cfg=client.meta.config
        if (cfg.region_name!='ap-northeast-2' or cfg.connect_timeout!=policy['connect_timeout_seconds']
                or cfg.read_timeout!=policy['read_timeout_seconds'] or cfg.retries.get('total_max_attempts')!=1
                or cfg.proxies!={}):
            raise ValueError('owned no-retry secret transport required')
        ref=self._binding['references']['apple']
        try:
            response=client.get_secret_value(SecretId=ref['arn'],VersionId=ref['version_id'],VersionStage='AWSCURRENT')
            material=parse_apple_only(reference=ref,response=response,source_context=self.context)
            app,team,kid=material._public_ids
            self._check(active=True)
            return AppleLoginClientSecretLocal(signing_key=material._apple_key,team_id=team,key_id=kid,client_id=app)()
        except Exception:raise RuntimeError('original Apple signing material unconfirmed') from None

    def __call__(self,db,normalizer_factory):
        self._check()
        from tools.p3_a05_app_auth_data_api import AppAuthDataApi
        from tools.app_withdrawal_reader_context_capture import SOURCE
        if (type(db) is not AppAuthDataApi or not callable(normalizer_factory)
                or db._binding()['resourceArn']!=SOURCE or db._binding()['database']!='skinanalysis'
                or self._db is not None or self._stored_repository is not None or self.code_key is None):
            raise ValueError('single original TEST auth database required')
        self._db,self._auth_binding=db,db._binding()
        cipher,http=self._ports()
        return AppleLoginTokenCaptureLocal(db.execute,db.begin,db.commit,db.rollback,request=http.oauth,
            client_secret=self._client_secret,client_id=self._binding['apple_client_id'],normalizer_factory=normalizer_factory,
            cipher=cipher,code_reference_key=self.code_key,deployment_context=self.context,apple_keys_loader=http.apple_keys)

    def stored_worker(self,db):
        self._check(active=True)
        if self._db is not None or self._stored_repository is not None:
            raise ValueError('single owned token operation required')
        from .app_stored_apple_token_repository import StoredAppleTokenRepository
        repo=StoredAppleTokenRepository(db,context=self.context)
        self._stored_repository=repo
        cipher,http=self._ports()
        return AppleStoredTokenRevokeLocal(repo.execute,repo.begin,repo.commit,repo.rollback,request=http.oauth,
            client_secret=self._client_secret,client_id=self._binding['apple_client_id'],cipher=cipher,
            deployment_context=self.context,stored_repository=repo)

    def _ports(self):
        from botocore.config import Config
        p=_policy()['kms_transport']
        client=self.sdk('kms',region_name=p['region'],config=Config(connect_timeout=p['timeout_seconds'],
            read_timeout=p['timeout_seconds'],retries={'total_max_attempts':1},proxies={}))
        def authorize(action,key,aad):
            self._check(active=True)
            if action not in ('kms:Encrypt','kms:Decrypt') or key!=self.key_arn:return False
            try:
                value=json.loads(aad)
                from .app_identity import _ref
                if type(value) is not list or len(value)!=5 or value[:3]!=[
                    'apple-refresh-v1','apple',self._binding['apple_client_id']]:return False
                _ref(value[3],'subject');_ref(value[4],'token')
                return True
            except Exception:return False
        cipher=KmsAppleTokenCipherLocal(client,key_arn=self.key_arn,authorize=authorize,deployment_context=self.context)
        http=WithdrawalProviderHTTP(context=self.context)
        return cipher,http
