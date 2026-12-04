"""Unregistered source guard using the existing TEST RDS Data API protocol.

The supplied adapter, client and source references must be request-owned. No
SDK client, credential, role membership or secret is created/read here. Each
implicit statement owns a transaction; no ambiguous operation is retried.
"""
import json
import re
from threading import RLock

from .app_withdrawal_request_db_origin_local import (
    WithdrawalRequestOriginBindingLocal,_ROLES,_QUERY,_ISOLATION,_EXPECTED as _ORIGIN,
)
from .app_provider_withdrawal_session_binding_local import _pairs
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_stage,diagnostic_failure,diagnostic_begin_failure
from tools.p3_a05_app_auth_data_api import AppAuthDataApi
from tools.p3_a04_migration import split_sql_statements
from tools.p3_a05_test_sdk_transport import rds_transport_policy

_EXPECTED=dict(version='1.0.0',scope='isolated_source_Data_API_request_review',runtime_registered=False,
    operating_scope_prepared=False,operating_key_registered=False,automatic_retry=False,whole_erasure_receipt=False,
    credential='explicit_distinct_non_owner_source_references_NO_INHERIT_principal_one_NO_LOGIN_capability',
    lifetime='one_owned_client_and_original_transaction_per_request_close_once',
    identity='DB_issued_source_function_role_every_transaction_fixed_backend_inside_only',
    failure='unknown_commit_no_replay_no_claimed_rollback_read_only_recovery',roles=list(_ROLES))
_METADATA=_QUERY.replace('o.in_recovery,current_user AS role,',
    '''o.in_recovery,current_user AS role,session_user AS principal,
    p.rolcanlogin AS principal_login,p.rolinherit AS principal_inherit,
    p.rolsuper OR p.rolcreatedb OR p.rolcreaterole OR p.rolreplication OR p.rolbypassrls AS principal_privileged,
    r.rolcanlogin AS capability_login,r.rolinherit AS capability_inherit,
    (SELECT json_agg(json_build_object('role',mr.rolname,'admin',m.admin_option,
      'inherit',m.inherit_option,'set',m.set_option) ORDER BY mr.rolname)
      FROM pg_catalog.pg_auth_members m JOIN pg_catalog.pg_roles mr ON mr.oid=m.roleid
      WHERE m.member=p.oid) AS memberships,''').replace(
    "JOIN pg_catalog.pg_proc f ON", "JOIN pg_catalog.pg_roles p ON p.rolname=session_user JOIN pg_catalog.pg_proc f ON")
_READONLY='SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ ONLY'
_ISSUER=object()


def data_api_origin_policy():
    p=load('app_withdrawal_data_api_origin_local')
    if p!=_EXPECTED or any(type(p[k]) is not type(v) for k,v in _EXPECTED.items()):
        raise RuntimeError('withdrawal Data API review policy unavailable')


class _Transaction:
    __slots__=()
    def __init__(self,*,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('original Data API transaction required')
    def __repr__(self):return '<WithdrawalDataApiTransaction redacted>'


class _RequestOwner:
    __slots__=('live',)
    def __init__(self,*,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('original request owner required')
        self.live=True
    def __repr__(self):return '<WithdrawalDataApiRequestOwner redacted>'


class DataApiWithdrawalRequestScopeLocal:
    """Close all and only this request's explicitly supplied role adapters."""
    def __init__(self,*,binding,adapter_factory,deployment_context):
        data_api_origin_policy()
        from .app_withdrawal_test_source_context import reviewed_source_context
        if (not reviewed_source_context(deployment_context) or type(binding) is not WithdrawalRequestOriginBindingLocal
                or binding._context is not deployment_context and binding._context!=deployment_context
                or not callable(adapter_factory)):
            raise ValueError('explicit original source request factory required')
        self._binding,self._factory=binding,adapter_factory
        self._owner=_RequestOwner(_issuer=_ISSUER);self._adapters={};self._mutex=RLock()
    def __repr__(self):return '<DataApiWithdrawalRequestScopeLocal redacted>'
    def __enter__(self):
        if not self._owner.live:raise RuntimeError('Data API request already ended')
        return self
    def get(self,role):
        with self._mutex:
            data_api_origin_policy()
            if not self._owner.live or role not in _ROLES:raise RuntimeError('fixed original request role required')
            if role in self._adapters:return self._adapters[role]
            db=self._factory(role)
            if type(db) is not DataApiWithdrawalRequestDBLocal:raise RuntimeError('fixed original Data API adapter required')
            if db._owner is not None:raise RuntimeError('adapter already belongs to another request')
            db._owner=self._owner
            # Now own this new adapter even when validation below fails.
            self._adapters[role]=db
            if (db._binding is not self._binding or db._role!=role
                    or len({id(x._client) for x in self._adapters.values()})!=len(self._adapters)
                    or len({x._source[1] for x in self._adapters.values()})!=len(self._adapters)
                    or len({(x._source[0],x._source[2]) for x in self._adapters.values()})!=1):
                raise RuntimeError('distinct original role clients and credential references required')
            db.check_idle();return db
    def close(self):
        with self._mutex:
            if not self._owner.live:return
            self._owner.live=False;failed=False
            for db in reversed(tuple(self._adapters.values())):
                try:db.close()
                except Exception:failed=True
            if failed:raise RuntimeError('original request cleanup unconfirmed') from None
    def __exit__(self,*_):self.close()


class DataApiWithdrawalRequestDBLocal:
    def __init__(self,adapter,*,binding,role,principal,expected_source_binding,deployment_context,
                 role_profile='legacy_isolated',credential_version_guard=None):
        data_api_origin_policy()
        from .app_withdrawal_test_source_context import reviewed_source_context,actual_source_context
        from .app_withdrawal_role_profile_local import physical_role
        capability = physical_role(role, role_profile)
        if (not reviewed_source_context(deployment_context) or type(adapter) is not AppAuthDataApi
                or type(binding) is not WithdrawalRequestOriginBindingLocal or role not in _ROLES
                or type(principal) is not str or not re.fullmatch('[a-z_][a-z0-9_]{1,62}',principal)
                or principal in (*_ROLES, capability) or type(expected_source_binding) is not dict
                or set(expected_source_binding)!={'resourceArn','secretArn','database'}
                or any(type(v) is not str or not v or any(c.isspace() for c in v) for v in expected_source_binding.values())
                or expected_source_binding['database']!='skinanalysis'
                or adapter._binding()!=expected_source_binding
                or not all(callable(getattr(adapter._client,n,None)) for n in
                    ('execute_statement','begin_transaction','commit_transaction','rollback_transaction','close'))):
            raise ValueError('explicit request-owned non-owner Data API source and role required')
        if actual_source_context(deployment_context):
            from .app_withdrawal_request_factory_local import _CredentialVersionGuard
            deployment_context.require_binding(binding)
            deployment_context.require_adapter(role=role,principal=principal,capability=capability,
                source=expected_source_binding)
            if (binding._context is not deployment_context or type(credential_version_guard) is not _CredentialVersionGuard
                    or credential_version_guard._factory._context is not deployment_context
                    or credential_version_guard._role!=role):
                raise ValueError('same actual TEST context and live version guard required')
        elif binding._context!='synthetic_test' or credential_version_guard is not None:
            raise ValueError('synthetic adapter cannot borrow actual TEST authority')
        self._adapter,self._client,self._binding,self._role,self._principal=adapter,adapter._client,binding,role,principal
        self._role_profile,self._capability=role_profile,capability
        self._context,self._version_guard=deployment_context,credential_version_guard
        self._source=tuple(expected_source_binding[k] for k in ('resourceArn','secretArn','database'))
        self._mutex=RLock();self._active=None;self._tx=None;self._pid=None;self._first=False
        self._poisoned=False;self._closed=False;self._finish_started=False;self._owner=None
        try:self.check_idle()
        except Exception:
            self.close();raise

    def __setattr__(self,name,value):
        if name in ('_adapter','_client','_binding','_role','_principal','_source','_mutex','_role_profile','_capability',
                    '_context','_version_guard') and hasattr(self,name):
            raise AttributeError('Data API request source is immutable')
        object.__setattr__(self,name,value)
    def __repr__(self):return '<DataApiWithdrawalRequestDBLocal redacted>'

    def _args(self):
        expected=dict(zip(('resourceArn','secretArn','database'),self._source))
        if self._adapter._client is not self._client or self._adapter._binding()!=expected:
            self._poisoned=True;raise RuntimeError('original Data API source references changed')
        return expected

    def binding_connection_identity(self, repository, tx, metadata=None):
        """Stable request identity; pooled backends remain transaction-bound.

        Called only by the binding's captured exact adapter. This does not
        grant authority to a generic repository or cache an origin probe.
        """
        with self._mutex:
            self._live()
            if (self._role != 'miray_app_account_service' or tx is not self._active
                    or any(getattr(getattr(repository, n, None), '__self__', None) is not self
                           for n in ('execute', 'begin', 'commit', 'rollback'))
                    or (tx is not None and (self._tx is None or self._finish_started))):
                raise RuntimeError('original guarded Data API account callbacks required')
            if metadata is not None and (metadata['database'] != self._source[2]
                    or metadata['role'] != self._capability or metadata['privileged'] is not False
                    or (tx is not None and metadata['backend'] != self._pid)):
                self._poisoned = True
                raise RuntimeError('original Data API transaction backend unconfirmed')
            return (self, self._source[2])

    def binding_account_role(self):
        with self._mutex:
            self._live()
            if self._role != 'miray_app_account_service':
                raise RuntimeError('original account adapter required')
            return self._capability

    def _transport(self):
        policy=rds_transport_policy()
        c=getattr(getattr(self._client,'meta',None),'config',None)
        if (getattr(c,'region_name',None)!=policy['region']
                or getattr(c,'connect_timeout',None)!=policy.get('connect_timeout_seconds')
                or getattr(c,'read_timeout',None)!=policy.get('read_timeout_seconds')
                or getattr(c,'retries',None)!={'total_max_attempts':1,'mode':'standard'}
                or type(c.retries.get('total_max_attempts')) is not int):
            self._poisoned=True;raise RuntimeError('single-attempt original Data API SDK transport required')

    def _live(self):
        data_api_origin_policy();self._args();self._transport()
        if self._context!='synthetic_test':self._context.require_binding(self._binding)
        from .app_withdrawal_role_profile_local import physical_role
        if physical_role(self._role,self._role_profile)!=self._capability:
            self._poisoned=True;raise RuntimeError('original capability mapping changed')
        if self._poisoned or self._closed or (self._owner is not None and not self._owner.live):
            raise RuntimeError('Data API request ended or quarantined')

    def _raw(self,sql,parameters=None,*,formatted=False):
        return self._client.execute_statement(**self._args(),transactionId=self._tx,sql=sql,
            parameters=[AppAuthDataApi._parameter(k,v) for k,v in (parameters or {}).items()],
            **({'formatRecordsAs':'JSON'} if formatted else {}))

    def _open(self):
        if self._tx is not None:raise RuntimeError('original Data API transaction still active')
        from .app_withdrawal_test_request_context import WithdrawalTestRequestContext
        member=type(self._context) is WithdrawalTestRequestContext
        if member:self._context.require_active_request()
        diagnostic_stage('db_begin')
        # Reuse the login adapter's existing bounded resume policy. AWS's
        # DatabaseResumingException confirms cancellation before a transaction
        # exists. Timeouts, SQL, existing transactions and finish are not retried.
        try:result=self._adapter._resume_call(self._client.begin_transaction,**self._args())
        except Exception as error:
            diagnostic_begin_failure(error)
            raise
        diagnostic_stage('db_begin_ack')
        tx=result.get('transactionId') if type(result) is dict else None
        if type(tx) is not str or not tx or len(tx)>2048:raise RuntimeError('Data API begin unconfirmed')
        self._tx=tx;self._finish_started=False;self._pid=None
        if self._context!='synthetic_test' and not member:
            diagnostic_stage('db_set_readonly');self._raw('SET TRANSACTION READ ONLY')
        diagnostic_stage('db_set_role')
        self._raw('SET LOCAL ROLE '+self._capability)

    def _probe(self):
        if self._version_guard is not None:self._version_guard()
        diagnostic_stage('origin_metadata')
        value=self._raw(_METADATA,formatted=True)
        rows=json.loads(value['formattedRecords'],object_pairs_hook=_pairs)
        fields={'cluster_identifier','database_oid','in_recovery','role','backend_pid','privileged','function_sha256',
            'security_definer','function_owner','function_language','function_config','principal','principal_login',
            'principal_inherit','principal_privileged','capability_login','capability_inherit','memberships'}
        if type(rows) is not list or len(rows)!=1 or type(rows[0]) is not dict or set(rows[0])!=fields:raise RuntimeError()
        row=rows[0]
        # JSON aggregates/arrays in Data API formattedRecords can be text.
        for name in ('memberships','function_config'):
            if type(row[name]) is str:row[name]=json.loads(row[name],object_pairs_hook=_pairs)
        if (row['role']!=self._capability or row['principal']!=self._principal
                or row['principal_login'] is not True
                or any(row[n] is not False for n in ('privileged','in_recovery','principal_inherit',
                    'principal_privileged','capability_login','capability_inherit'))
                or json.dumps(row['memberships'],sort_keys=True)!=json.dumps(
                    [dict(role=self._capability,admin=False,inherit=False,set=True)],sort_keys=True)
                or row['function_sha256']!=_ORIGIN['origin_function_sha256'] or row['security_definer'] is not True
                or row['function_owner']!='miray_app_withdrawal_origin_owner' or row['function_language']!='sql'
                or row['function_config']!=['search_path=pg_catalog']
                or type(row['database_oid']) is not int or type(row['cluster_identifier']) is not str
                or (row['cluster_identifier'],row['database_oid'])!=self._binding._source._identity
                or type(row['backend_pid']) is not int or row['backend_pid']<=0
                or (self._pid is not None and self._pid!=row['backend_pid'])):
            raise RuntimeError('Data API source principal, capability or origin unconfirmed')
        self._pid=row['backend_pid']
        if self._role_profile=='separated_account' and self._role=='miray_app_account_service':
            diagnostic_stage('binding_helper_metadata')
            from .app_withdrawal_binding_helper_local import policy,QUERY,SHA
            policy()
            value=self._raw(QUERY,formatted=True)
            rows=json.loads(value['formattedRecords'],object_pairs_hook=_pairs)
            if type(rows) is list and len(rows)==1 and type(rows[0]) is dict and type(rows[0].get('config')) is str:
                rows[0]['config']=json.loads(rows[0]['config'],object_pairs_hook=_pairs)
            expected=dict(body=SHA,definer=True,strict=True,config=['search_path=pg_catalog'],
                language='plpgsql',owner='miray_app_withdrawal_binding_owner',unsafe_owner=False,
                allowed=True,unexpected_acl=0)
            if rows!=[expected] or any(type(rows[0][k]) is not type(v) for k,v in expected.items()):
                raise RuntimeError('original binding helper body/owner/ACL unconfirmed')
        if self._version_guard is not None:self._version_guard()

    def _finish(self,commit):
        if self._tx is None or self._finish_started:raise RuntimeError('Data API finish already attempted')
        self._transport()
        self._finish_started=True
        args=self._args();args.pop('database');args['transactionId']=self._tx
        diagnostic_stage('db_commit' if commit else 'db_rollback')
        result=(self._client.commit_transaction if commit else self._client.rollback_transaction)(**args)
        expected='transaction committed' if commit else 'rollback complete'
        if type(result) is not dict or type(result.get('transactionStatus')) is not str or result['transactionStatus'].casefold()!=expected:
            raise RuntimeError('Data API finish acknowledgement unconfirmed')
        self._tx=None;self._pid=None

    def _cleanup(self):
        # Only the outstanding original transaction; never rollback after an
        # attempted ambiguous commit, change source references or retry finish.
        if self._tx is not None and not self._finish_started:self._finish(False)

    def check_idle(self):
        with self._mutex:
            self._live()
            if self._active is not None or self._tx is not None:raise RuntimeError('original Data API transaction still active')
            try:
                self._open();self._raw(_READONLY);self._probe();self._finish(False)
            except Exception:
                diagnostic_failure()
                self._poisoned=True
                try:self._cleanup()
                except Exception:pass
                raise RuntimeError('Data API idle source unconfirmed') from None

    def begin(self):
        with self._mutex:
            self._live()
            if self._active is not None or self._tx is not None:
                raise RuntimeError('original Data API transaction still active')
            try:
                self._open();self._active=_Transaction(_issuer=_ISSUER);self._first=True
                return self._active
            except Exception:
                diagnostic_failure()
                self._poisoned=True
                try:self._cleanup()
                except Exception:pass
                raise RuntimeError('Data API request begin unconfirmed') from None

    def execute(self,sql,parameters=None,*,transaction_id=None,formatted=False):
        with self._mutex:
            self._live()
            if self._context!='synthetic_test':self._context.require_sql(sql,role=self._role)
            if (type(sql) is not str or len(split_sql_statements(sql))!=1 or type(formatted) is not bool
                    or (parameters is not None and type(parameters) is not dict) or transaction_id is not self._active):
                raise ValueError('one SQL statement and original transaction required')
            isolation=sql==_ISOLATION
            if isolation:
                if self._active is None or not self._first or parameters is not None or formatted:raise ValueError('original first isolation statement required')
            elif not re.match(r'\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\b',sql,re.I):raise ValueError('Data API role and transaction controls are owned')
            implicit=self._active is None
            try:
                # The original transaction's probes still run before/after
                # every application SQL. A separate idle probe transaction
                # here would repeat the same source check without protecting
                # the transaction that actually executes the statement.
                if implicit:self._open()
                if not isolation:self._probe()
                diagnostic_stage('repository_sql')
                value=self._raw(sql,parameters,formatted=formatted);self._first=False;self._probe()
                if implicit:self._finish(True)
                self._live();return value
            except Exception:
                diagnostic_failure()
                self._poisoned=True
                try:self._cleanup()
                except Exception:pass
                raise RuntimeError('Data API statement outcome unconfirmed') from None

    def commit(self,tx):
        with self._mutex:
            self._live()
            if tx is None or tx is not self._active:raise ValueError('original Data API commit required')
            try:
                self._probe();self._finish(True);self._active=None;self.check_idle()
            except Exception:
                diagnostic_failure()
                self._poisoned=True
                raise RuntimeError('Data API commit unconfirmed; read only recovery') from None

    def rollback(self,tx):
        with self._mutex:
            if tx is None or tx is not self._active:raise ValueError('original Data API rollback required')
            try:
                if self._tx is not None and self._finish_started:
                    raise RuntimeError('prior finish is unconfirmed; rollback cannot be asserted')
                self._cleanup();self._active=None
                if not self._poisoned:self.check_idle()
            except Exception:
                self._poisoned=True;raise RuntimeError('Data API rollback unconfirmed') from None

    def close(self):
        with self._mutex:
            if self._closed:return
            self._closed=True;failed=False
            try:self._cleanup()
            except Exception:failed=True
            try:self._client.close()
            except Exception:failed=True
            if failed:raise RuntimeError('Data API request cleanup unconfirmed') from None
