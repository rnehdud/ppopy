"""Original-login cipher bound to a verified public identity and one request.

No secret discovery or stored-token worker authority. The public key/client
binding remains null until reviewed; the existing TEST adapter stays separate.
"""
from datetime import datetime,timezone
import hashlib
import json

from .app_apple_token_kms_local import _ProviderTokenCipher
from .app_identity import require_server_identity_context,_ref
from .app_auth_json import parse_auth_json
from .app_public_dispatch import PublicRequestOperation
from .config_loader import load


def _identity(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _policy():
    p=load('app_provider_token_crypto_contract')
    expected={'version':'1.0.0','scope':'provider_token_crypto_wire_no_admission',
        'maximum_token_bytes':4096,'maximum_identity_age_seconds':30,
        'cipher_purposes':{'apple':'apple-refresh-v1','google':'google-refresh-v1','kakao':'kakao-admin-target-v1'},
        'kms_transport':{'account_id':'000000000000','region':'ap-northeast-2',
            'endpoint_url':'https://kms.ap-northeast-2.amazonaws.com','maximum_attempts':1,'timeout_seconds':3,
            'maximum_associated_data_bytes':1024,
            'encryption_context':{'project':'SkinAnalysis','purpose':'app-provider-revocation-token-v1'}}}
    if p!=expected or _identity(p)!=_identity(expected):raise ValueError('fixed token crypto wire required')
    return p


def _binding():
    p=load('app_public_provider_token_binding_review')
    plan=load('app_login_plan')
    expected={'apple':plan['apple_login']['server_client_id'],
              'google':plan['google_login']['server_oauth_client_id'],
              'kakao':str(plan['kakao_login']['expected_app_id'])}
    if (set(p)!={'version','scope','token_key_arn','client_ids'}
            or p['version']!='1.0.0-public-provider-token-binding-review-20261020'
            or p['scope']!='public_original_login_token_key_and_client_binding_not_provisioning'
            or type(p['token_key_arn']) is not str or p['client_ids']!=expected):
        raise PermissionError('reviewed public key and exact provider clients required')
    return p


class PublicLoginTokenCipher(_ProviderTokenCipher):
    def __init__(self,client,*,operation,identity,clock=lambda:datetime.now(timezone.utc)):
        if type(operation) is not PublicRequestOperation or operation._operation!='new_login':
            raise TypeError('public login dispatch operation required')
        operation.check()
        identity=require_server_identity_context(identity)
        assertion=identity._normalized_assertion()
        contract=load('app_login_plan')['identity_assertion_contract']
        if (assertion['environment']!='production' or contract['environment']!='production'
                or assertion['contract_version']!=contract['version']
                or identity.provider not in ('apple','google','kakao')):
            raise PermissionError('verified public provider identity required')
        binding=_binding()
        self._operation,self._identity_context,self._clock=operation,identity,clock
        self._binding_identity=_identity(binding)
        self._policy_identity=_identity(_policy())
        self._provider=identity.provider
        self._subject=assertion['provider_subject_ref']
        self._client_id=binding['client_ids'][self._provider]
        self._uncertain=False
        self._initialize(client,key_arn=binding['token_key_arn'],authorize=self._authorize)

    def __repr__(self):return '<PublicLoginTokenCipher redacted>'

    def _policy(self):return _policy()

    def _require_request(self):
        if self._uncertain:raise RuntimeError('token cipher outcome unconfirmed; stopped')
        self._operation.check()
        if _identity(_binding())!=self._binding_identity or _identity(_policy())!=self._policy_identity:
            raise PermissionError('original token binding changed')
        now=self._clock()
        if (not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset().total_seconds()!=0
                or not 0<=(now-self._identity_context.verified_at).total_seconds()<=self._policy()['maximum_identity_age_seconds']):
            raise PermissionError('original verified identity expired')

    def _authorize(self,action,key,aad):
        self._require_request()
        if action not in ('kms:Encrypt','kms:Decrypt') or key!=self.key_arn:return False
        try:
            value=parse_auth_json(aad.decode())
            if (type(value) is not list or len(value)!=5 or value[:4]!=[
                    self._policy()['cipher_purposes'][self._provider],self._provider,self._client_id,self._subject]):return False
            _ref(value[4],'token revision')
            return True
        except Exception:return False

    def encrypt(self,*args,**kwargs):
        try:return super().encrypt(*args,**kwargs)
        except (RuntimeError,PermissionError):
            self._uncertain=True
            raise

    def decrypt(self,*args,**kwargs):
        try:return super().decrypt(*args,**kwargs)
        except (RuntimeError,PermissionError):
            self._uncertain=True
            raise
