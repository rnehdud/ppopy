"""Original internal-worker-only provider metadata/reservation/settlement SQL.

Caller receives ciphertext only after one closed-account reservation. The
bounded SECURITY DEFINER helpers own the raw table privileges. This adapter
alone does not contact a provider or authorize a completion claim.
"""
import hashlib
import json
import re

from .app_public_worker_context import PublicInternalWorkerOperation
from .app_public_worker_data_api import PublicWorkerDataApi
from .app_public_token_cipher import _binding as token_binding
from .app_stored_apple_token_repository import _StoredTokenRepository,_PROFILE
from .config_loader import load
from .app_public_worker_metadata import WORKER_ROLES_SQL as _ROLES



def _profile():
    p=load('app_public_stored_provider_helpers_review');plan=load('app_login_plan')
    expected=dict(version='1.0.0-public-stored-provider-helpers-20261020',
        scope='closed_account_public_provider_metadata_reservation_and_settlement',
        helper_owner='miray_public_stored_token_owner',caller='miray_public_provider_worker',
        maximum_revoke_tokens_per_run=1,automatic_retry=False,whole_erasure_receipt=False,
        original_deadline_seconds=86400,dispatch_quiescence_seconds=200,
        schema_path='db/app/0097_app_public_stored_provider_helpers_review.sql',schema_sha256=p.get('schema_sha256'),
        function_body_sha256=p.get('function_body_sha256'),client_ids=dict(apple=plan['apple_login']['server_client_id'],
            google=plan['google_login']['server_oauth_client_id'],kakao=str(plan['kakao_login']['expected_app_id'])))
    encoded=lambda v:json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)
    pins=p.get('function_body_sha256')
    if (p!=expected or encoded(p)!=encoded(expected) or type(p['schema_sha256']) is not str
            or re.fullmatch('[a-f0-9]{64}',p['schema_sha256']) is None or type(pins) is not dict
            or set(pins)!={'apple','google','kakao'} or any(type(v) is not dict or set(v)!={'pending','reserve','settle'}
                or any(type(s) is not str or re.fullmatch('[a-f0-9]{64}',s) is None for s in v.values()) for v in pins.values())):
        raise PermissionError('exact public provider SQL profile required')
    return p


def _policy():
    p=_profile()
    encoded=lambda v:json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)
    return p,hashlib.sha256(encoded([p,token_binding()]).encode()).hexdigest()


class PublicStoredProviderRepository(_StoredTokenRepository):
    def __init__(self,db,*,operation,provider):
        if (type(operation) is not PublicInternalWorkerOperation or operation._operation not in ('provider_revoke','closure_cleanup')
                or type(db) is not PublicWorkerDataApi or db._operation is not operation or db._purpose!='provider'
                or type(provider) is not str or provider not in ('apple','google','kakao')):
            raise TypeError('original internal provider worker and exact source database required')
        self._context=operation;self.db=db;self._provider=provider
        self._original_db=db;self._original_provider=provider
        _,self._snapshot=_policy()
        self.execute,self.begin,self.commit,self.rollback=db.execute,db.begin,db.commit,db.rollback
        self.check()

    def check(self):
        self._context.check();self.db._check();p,snapshot=_policy()
        if (self.db is not self._original_db or self._provider!=self._original_provider or snapshot!=self._snapshot
                or self.db._credential['role']!=p['caller'] or self.db._operation is not self._context
                or any(getattr(self,k)!=getattr(self.db,k) for k in ('execute','begin','commit','rollback'))):
            raise PermissionError('original public provider source authority changed')

    def _helper_policy(self):
        self.check();p,_=_policy()
        return dict(maximum_revoke_tokens_per_run=1,stored_token_helpers=p['function_body_sha256'][self._provider])

    def _function(self,name):
        self.check()
        if name not in ('pending','reserve','settle'):raise ValueError('fixed public token helper required')
        return f'service.app_public_stored_{self._provider}_token_'+name

    def _profile_query(self):
        self.check();p,_=_policy()
        return _PROFILE.replace('app_stored_apple_token_',f'app_public_stored_{self._provider}_token_').replace(
            'miray_app_withdrawal_account_capability',p['caller'])

    def _helper_owner(self):self.check();return _policy()[0]['helper_owner']

    def _profile(self,tx):
        self.check();p,_=_policy()
        from .app_account_postgres import _rows
        roles=_rows(self.execute(_ROLES,dict(owner=p['helper_owner'],caller=p['caller']),
            transaction_id=tx,formatted=True))
        expected=[dict(name=name,login=name==p['caller'],unsafe=False,parents=0,members=0)
            for name in sorted((p['helper_owner'],p['caller']))]
        if roles!=expected or any(type(row[k]) is not type(want[k]) for row,want in zip(roles,expected) for k in want):
            raise RuntimeError('public provider helper role delegation changed')
        # Scope metadata/cipher selection to the reviewed PUBLIC key before
        # invoking helpers. Transaction-local state is cleared by COMMIT/RB;
        # no login key or plaintext is placed in the session setting.
        self.execute("SELECT set_config('poppy.public_provider_token_key_ref',:key_ref,true)",
            dict(key_ref='kms-provider-token-v1:'+token_binding()['token_key_arn']),transaction_id=tx)
        self.check()
        return super()._profile(tx)

    def _rollback_known(self,tx):
        if not self._context._uncertain and not self.db._poisoned:self.rollback(tx)

    def _transaction(self,work):
        self.check();tx=self.begin()
        try:
            value=work(tx);self.check()
        except Exception:
            self._rollback_known(tx)
            raise
        self.commit(tx)  # Unknown COMMIT never enters a rollback/replay path.
        return value

    def reserve(self,*,account_ref,token_ref,client_id):
        self.check()
        if client_id!=_policy()[0]['client_ids'][self._provider]:raise ValueError('same original public provider client required')
        return super().reserve(account_ref=account_ref,token_ref=token_ref,client_id=client_id)

    def reserve_for_revoke(self,*,account_ref,token_ref):
        from .app_public_reserved_provider_token import PublicReservedProviderToken,_ISSUER
        original=self.reserve(account_ref=account_ref,token_ref=token_ref,
            client_id=_policy()[0]['client_ids'][self._provider])
        self.check()  # An uncertain COMMIT never issues decrypt/HTTP custody.
        return PublicReservedProviderToken(self,account_ref,token_ref,original,_issuer=_ISSUER)
