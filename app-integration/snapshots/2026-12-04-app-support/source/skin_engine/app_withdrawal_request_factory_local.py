"""Server-owned Data API request construction, unregistered review candidate.

All source/credential references and the SDK factory are supplied by trusted
server composition. No request input selects credentials; no credential is
read or AWS client is implicitly created. Operating activation is separate.
"""
import re
from threading import RLock
from weakref import WeakSet

from .app_withdrawal_data_api_origin_local import (
    DataApiWithdrawalRequestDBLocal, DataApiWithdrawalRequestScopeLocal,
)
from .app_withdrawal_request_db_origin_local import WithdrawalRequestOriginBindingLocal, _ROLES
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_stage,diagnostic_failure
from tools.p3_a05_app_auth_data_api import AppAuthDataApi
from tools.p3_a05_test_sdk_transport import rds_transport_config, rds_transport_policy

_EXPECTED = dict(version='1.0.0', scope='isolated_server_request_factory_review',
    runtime_registered=False, operating_scope_prepared=False, automatic_retry=False,
    credentials='explicit_distinct_role_principals_and_secret_references_no_owner_fallback',
    client_lifetime='fresh_SDK_client_each_role_each_request_close_once_no_borrow',
    source='explicit_preinspected_original_DB_origin_binding_no_endpoint_auto_trust',
    sdk='explicit_server_factory_existing_seoul_single_attempt_policy', roles=list(_ROLES))


def request_factory_policy():
    p = load('app_withdrawal_request_factory_local')
    if p != _EXPECTED or any(type(p[k]) is not type(v) for k, v in _EXPECTED.items()):
        raise RuntimeError('withdrawal server request factory policy unavailable')


class _OwnedClient:
    """This request owns closing once, including constructor failures."""
    def __init__(self, client):
        self._client = client
        self._closed = False
    def __repr__(self): return '<WithdrawalOwnedSDKClient redacted>'
    @property
    def meta(self): return self._client.meta
    def _call(self, name, kwargs):
        if self._closed: raise RuntimeError('original SDK client ended')
        return getattr(self._client, name)(**kwargs)
    def execute_statement(self, **kwargs): return self._call('execute_statement', kwargs)
    def begin_transaction(self, **kwargs): return self._call('begin_transaction', kwargs)
    def commit_transaction(self, **kwargs): return self._call('commit_transaction', kwargs)
    def rollback_transaction(self, **kwargs): return self._call('rollback_transaction', kwargs)
    def close(self):
        if self._closed: return
        self._closed = True
        self._client.close()


_VERSION_ISSUER=object()


class _CredentialVersionGuard:
    __slots__=('_factory','_role')
    def __init__(self,factory,role,*,_issuer=None):
        if _issuer is not _VERSION_ISSUER:raise TypeError('factory-owned version guard required')
        object.__setattr__(self,'_factory',factory);object.__setattr__(self,'_role',role)
    def __setattr__(self,name,value):raise AttributeError('credential version guard is immutable')
    def __call__(self):self._factory._check_credential_version(self._role)
    def __repr__(self):return '<WithdrawalCredentialVersionGuard redacted>'


class WithdrawalDataApiRequestFactoryLocal:
    def __init__(self, *, binding, cluster_arn, owner_secret_arn, database,
                 role_bindings, sdk_client_factory, deployment_context, role_profile='legacy_isolated'):
        request_factory_policy()
        from .app_withdrawal_test_source_context import reviewed_source_context,actual_source_context
        from .app_withdrawal_role_profile_local import physical_role
        capabilities = {physical_role(r,role_profile) for r in _ROLES}
        if (not reviewed_source_context(deployment_context) or type(binding) is not WithdrawalRequestOriginBindingLocal
                or not callable(sdk_client_factory) or type(role_bindings) is not dict
                or set(role_bindings) != set(_ROLES) or database != 'skinanalysis'
                or any(type(s) is not str or not s or any(c.isspace() for c in s)
                       for s in (cluster_arn, owner_secret_arn, database))):
            raise ValueError('explicit reviewed server source and role factory required')
        entries = []
        for role in _ROLES:
            row = role_bindings[role]
            if (type(row) is not dict or set(row) != {'principal', 'secretArn'}
                    or type(row['principal']) is not str
                    or not re.fullmatch('[a-z_][a-z0-9_]{1,62}', row['principal'])
                    or row['principal'] in set(_ROLES)|capabilities or type(row['secretArn']) is not str
                    or not row['secretArn'] or any(c.isspace() for c in row['secretArn'])
                    or row['secretArn'] == owner_secret_arn):
                raise ValueError('distinct non-owner role principal and reference required')
            entries.append((role, row['principal'], row['secretArn']))
        if len({r[1] for r in entries}) != len(_ROLES) or len({r[2] for r in entries}) != len(_ROLES):
            raise ValueError('distinct role principals and references required')
        if actual_source_context(deployment_context):
            deployment_context.require_factory(binding=binding,cluster_arn=cluster_arn,
                owner_secret_arn=owner_secret_arn,database=database,role_bindings=role_bindings,role_profile=role_profile)
        elif binding._context!='synthetic_test':
            raise ValueError('actual TEST binding cannot enter a synthetic request')
        self._binding, self._source, self._entries = binding, (cluster_arn, owner_secret_arn, database), tuple(entries)
        self._sdk_factory = sdk_client_factory
        self._role_profile = role_profile
        self._context = deployment_context
        self._clients, self._lock = WeakSet(), RLock()
    def __setattr__(self, name, value):
        if hasattr(self, name): raise AttributeError('server request construction is immutable')
        object.__setattr__(self, name, value)
    def __repr__(self): return '<WithdrawalDataApiRequestFactoryLocal redacted>'

    def _check_credential_version(self,role):
        """Fresh owned metadata client; never read a credential value."""
        from .app_withdrawal_test_source_context import actual_source_context
        if not actual_source_context(self._context):return
        from .app_withdrawal_test_request_context import WithdrawalTestRequestContext
        if type(self._context) is WithdrawalTestRequestContext:self._context.require_active_request()
        self._context.check();entry=next(r for r in self._entries if r[0]==role)
        raw=None;owned=False
        try:
            diagnostic_stage('credential_version')
            policy=rds_transport_policy()
            raw=self._sdk_factory('secretsmanager',region_name=policy['region'],config=rds_transport_config())
            with self._lock:
                try:
                    if raw in self._clients:raise RuntimeError('metadata client already owned')
                    self._clients.add(raw);owned=True
                except TypeError:
                    owned=True;raise
            if not all(callable(getattr(raw,n,None)) for n in ('describe_secret','close')):raise RuntimeError()
            cfg=raw.meta.config
            if (cfg.region_name!=policy['region'] or cfg.connect_timeout!=policy['connect_timeout_seconds']
                    or cfg.read_timeout!=policy['read_timeout_seconds']
                    or cfg.retries!={'total_max_attempts':1,'mode':'standard'}):raise RuntimeError()
            self._context.require_version(role,raw.describe_secret(SecretId=entry[2]))
        except Exception:
            diagnostic_failure()
            if owned:
                try:raw.close()
                except Exception:pass
            raise RuntimeError('original TEST credential version unconfirmed') from None
        try:raw.close()
        except Exception:raise RuntimeError('TEST credential metadata cleanup unconfirmed') from None

    def _adapter(self, role):
        request_factory_policy()
        entry = next((r for r in self._entries if r[0] == role), None)
        if entry is None: raise ValueError('fixed original role required')
        self._check_credential_version(role)
        policy = rds_transport_policy()
        try:
            raw = self._sdk_factory('rds-data', region_name=policy['region'], config=rds_transport_config())
        except Exception:
            raise RuntimeError('original SDK client construction unconfirmed') from None
        with self._lock:
            # A returned borrowed client remains owned by its original request.
            # Reject it before probing SQL or closing it from this request.
            try:
                borrowed = raw in self._clients
                if not borrowed: self._clients.add(raw)
            except TypeError:
                try: raw.close()
                except Exception: pass
                raise RuntimeError('request-owned SDK client identity unavailable') from None
            if borrowed: raise RuntimeError('SDK client already owned by another request')
        client = _OwnedClient(raw)
        try:
            if not all(callable(getattr(raw, n, None)) for n in
                    ('execute_statement', 'begin_transaction', 'commit_transaction', 'rollback_transaction', 'close')):
                raise ValueError('complete request-owned SDK client required')
            cluster, owner, database = self._source
            source = dict(resourceArn=cluster, secretArn=entry[2], database=database)
            adapter = AppAuthDataApi(client, cluster_arn=cluster, auth_secret_arn=entry[2],
                owner_secret_arn=owner, database=database)
            return DataApiWithdrawalRequestDBLocal(adapter, binding=self._binding, role=role,
                principal=entry[1], expected_source_binding=source, deployment_context=self._context,
                role_profile=self._role_profile,credential_version_guard=
                    _CredentialVersionGuard(self,role,_issuer=_VERSION_ISSUER) if self._context!='synthetic_test' else None)
        except Exception:
            try: client.close()
            except Exception: pass
            raise RuntimeError('original server Data API construction unconfirmed') from None

    def request(self):
        request_factory_policy()
        return DataApiWithdrawalRequestScopeLocal(binding=self._binding, adapter_factory=self._adapter,
            deployment_context=self._context)
