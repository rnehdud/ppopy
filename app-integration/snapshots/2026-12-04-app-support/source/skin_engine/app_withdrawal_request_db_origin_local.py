"""Unregistered native source DB bindings for the existing isolated routes.

No connection creation, environment secret, operating key or restored trust
bootstrap. Explicit pre-inspected DB origins and separate public-key pins are
required. This is a connection guard, not an arbitrary-SQL sandbox.
"""
import hashlib
import json
import re
from threading import RLock

from .app_withdrawal_source_origin_local import ServerIsolatedWithdrawalOrigin
from .config_loader import load

_ROLES = (
    'miray_app_account_service', 'miray_app_apple_withdrawal_nonce_service',
    'miray_app_provider_revoke_journal_service', 'miray_app_kakao_unlink_journal_service',
    'miray_app_provider_withdrawal_reader', 'miray_app_withdrawal_status_reader',
    'miray_app_kakao_withdrawal_status_reader',
)
_EXPECTED = dict(version='1.0.0', scope='isolated_native_request_database_review',
    runtime_registered=False, operating_scope_prepared=False, operating_key_registered=False,
    whole_erasure_receipt=False, automatic_retry=False,
    origin='explicit_DB_issued_distinct_source_restore_pair_no_endpoint_auto_trust',
    origin_function_sha256='e99d8ac48d6dfc4f3756444973916b7a78c34805502f69e052b1bc8428d2d8d3',
    key_namespace='distinct_explicit_source_restore_P256_pins_no_synthetic_operating_reuse',
    operating_namespace_reserved='app_withdrawal_operating_v1_separate_exact_review_required',
    connection='one_idle_native_connection_fixed_role_backend_source_origin_before_after_SQL',
    failure='unknown_commit_rollback_or_origin_quarantines_connection_no_resubmit', roles=list(_ROLES))
_QUERY = '''SELECT o.cluster_identifier,o.database_oid,o.in_recovery,current_user AS role,
    pg_catalog.pg_backend_pid() AS backend_pid,
    r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls AS privileged,
    pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(f.prosrc,'UTF8')),'hex') AS function_sha256,
    f.prosecdef AS security_definer,owner.rolname AS function_owner,l.lanname AS function_language,
    f.proconfig AS function_config
    FROM service.app_withdrawal_database_origin() o JOIN pg_catalog.pg_roles r ON r.rolname=current_user
    JOIN pg_catalog.pg_proc f ON f.oid='service.app_withdrawal_database_origin()'::regprocedure
    JOIN pg_catalog.pg_roles owner ON owner.oid=f.proowner JOIN pg_catalog.pg_language l ON l.oid=f.prolang'''
_ISOLATION = 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'
_ISSUER = object()


def request_db_origin_policy():
    p = load('app_withdrawal_request_db_origin_local')
    if p != _EXPECTED or any(type(p[k]) is not type(v) for k,v in _EXPECTED.items()):
        raise RuntimeError('isolated request DB origin policy unavailable')
    return p


class WithdrawalRequestOriginBindingLocal:
    __slots__ = ('_source', '_restore', '_source_pin', '_restore_pin', '_context')

    def __init__(self, *, source_origin, restore_origin, source_public_key, restore_public_key,
                 deployment_context):
        request_db_origin_policy()
        from .app_withdrawal_test_source_context import reviewed_source_context,actual_source_context
        from cryptography.hazmat.primitives.asymmetric import ec
        if (not reviewed_source_context(deployment_context)
                or type(source_origin) is not ServerIsolatedWithdrawalOrigin
                or type(restore_origin) is not ServerIsolatedWithdrawalOrigin
                or source_origin._purpose != 'authority' or restore_origin._purpose != 'restore'
                or source_origin._identity == restore_origin._identity
                or type(source_public_key) is not bytes or type(restore_public_key) is not bytes
                or source_public_key == restore_public_key):
            raise ValueError('distinct explicit DB origins and synthetic source/restore key pins required')
        for key in (source_public_key, restore_public_key):
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), key)
        for name,value in zip(self.__slots__, (source_origin, restore_origin,
                hashlib.sha256(source_public_key).hexdigest(), hashlib.sha256(restore_public_key).hexdigest(),deployment_context)):
            object.__setattr__(self,name,value)
        if actual_source_context(deployment_context):deployment_context.require_binding(self)

    def __setattr__(self,name,value):raise AttributeError('request origin binding is immutable')
    def __repr__(self):return '<WithdrawalRequestOriginBindingLocal redacted>'

    def require_repository(self, repository):
        request_db_origin_policy()
        from .app_withdrawal_data_api_origin_local import DataApiWithdrawalRequestDBLocal
        db = getattr(getattr(repository,'execute',None),'__self__',None)
        if (type(db) not in {NativeWithdrawalRequestDBLocal,DataApiWithdrawalRequestDBLocal} or db._binding is not self
                or any(getattr(getattr(repository,n,None), '__self__',None) is not db
                       for n in ('begin','commit','rollback'))):
            raise RuntimeError('same bound native source repository required')
        db.check_idle()
        return db

    def guard(self, instance):
        # Factories remain server-supplied; every actual DB callback must be
        # this binding's fixed native adapter, including late worker/readers.
        from .app_withdrawal_operation_requests_local import WithdrawalOperationRequestsLocal
        from .app_withdrawal_status_http_local import WithdrawalStatusHTTPLocal
        from .app_kakao_withdrawal_http_local import KakaoWithdrawalStatusHTTPLocal
        if type(instance) is WithdrawalOperationRequestsLocal:
            self.require_repository(instance._attempts._binding._accounts)
            if instance._nonces is not None:self.require_repository(instance._nonces)
            original = instance._factory
            def factory(*args):
                flow = original(*args)
                self.require_repository(flow._withdrawal.accounts)
                if getattr(flow,'_nonces',None) is not None:self.require_repository(flow._nonces)
                attr = '_factory' if args[0]=='kakao' else '_worker_factory'
                create = getattr(flow,attr)
                def worker(*values):
                    result = create(*values)
                    # Provider reader callbacks use private names; the durable
                    # journal exposes the same explicit repository contract.
                    class Reader:pass
                    reader=Reader()
                    for name in ('execute','begin','commit','rollback'):
                        setattr(reader,name,getattr(result,'_'+name))
                    self.require_repository(reader)
                    self.require_repository(result._journal)
                    return result
                setattr(flow,attr,worker)
                return flow
            instance._factory=factory
        elif type(instance) in {WithdrawalStatusHTTPLocal,KakaoWithdrawalStatusHTTPLocal}:
            original=instance._readers
            def reader():
                result=original();self.require_repository(result);return result
            instance._readers=reader
        else:raise RuntimeError('fixed original withdrawal request type required')


class _Transaction:
    __slots__=()
    def __init__(self,*,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('native original transaction required')
    def __repr__(self):return '<WithdrawalRequestTransaction redacted>'


class NativeWithdrawalRequestDBLocal:
    def __init__(self, connection, *, binding, role):
        request_db_origin_policy()
        from psycopg import Connection
        if (type(connection) is not Connection or connection.closed or not connection.autocommit
                or type(binding) is not WithdrawalRequestOriginBindingLocal or role not in _ROLES
                or binding._context!='synthetic_test'):
            raise ValueError('explicit idle native source connection and fixed role required')
        self._connection,self._binding,self._role=connection,binding,role
        self._pid=connection.info.backend_pid;self._lock=RLock()
        self._active=None;self._poisoned=False;self._first=False
        self.check_idle()

    def __setattr__(self,name,value):
        if name in ('_connection','_binding','_role','_pid','_lock') and hasattr(self,name):
            raise AttributeError('native request binding is immutable')
        object.__setattr__(self,name,value)
    def __repr__(self):return '<NativeWithdrawalRequestDBLocal redacted>'

    def _quarantine(self):
        self._poisoned=True
        self._connection.close()

    def _status(self,expected):
        from psycopg.pq import TransactionStatus
        if (self._poisoned or self._connection.closed or self._connection.info.backend_pid!=self._pid
                or self._connection.info.transaction_status not in tuple(getattr(TransactionStatus,n) for n in expected)):
            raise RuntimeError('native request connection unavailable')

    def _probe(self,expected):
        self._status(expected)
        rows=self._connection.execute(_QUERY).fetchall()
        fields={'cluster_identifier','database_oid','in_recovery','role','backend_pid','privileged',
                'function_sha256','security_definer','function_owner','function_language','function_config'}
        if (len(rows)!=1 or set(rows[0])!=fields or rows[0]['role']!=self._role
                or rows[0]['privileged'] is not False or rows[0]['in_recovery'] is not False
                or rows[0]['function_sha256']!=_EXPECTED['origin_function_sha256']
                or rows[0]['security_definer'] is not True
                or rows[0]['function_owner']!='miray_app_withdrawal_origin_owner'
                or rows[0]['function_language']!='sql' or rows[0]['function_config']!=['search_path=pg_catalog']
                or type(rows[0]['database_oid']) is not int or type(rows[0]['cluster_identifier']) is not str
                or type(rows[0]['backend_pid']) is not int or rows[0]['backend_pid']!=self._pid
                or (rows[0]['cluster_identifier'],rows[0]['database_oid'])!=self._binding._source._identity):
            raise RuntimeError('native request source origin or fixed role unconfirmed')

    def check_idle(self):
        with self._lock:
            request_db_origin_policy()
            if self._active is not None:raise RuntimeError('native original transaction still active')
            try:self._probe(('IDLE',))
            except Exception:
                self._quarantine();raise RuntimeError('native request source unconfirmed') from None

    def begin(self):
        with self._lock:
            self.check_idle()
            try:
                if self._connection.execute('BEGIN').statusmessage!='BEGIN':raise RuntimeError()
                self._active=_Transaction(_issuer=_ISSUER);self._first=True
                return self._active
            except Exception:
                self._quarantine();raise RuntimeError('native request begin unconfirmed') from None

    def execute(self,sql,parameters=None,*,transaction_id=None,formatted=False):
        with self._lock:
            request_db_origin_policy()
            from tools.p3_a04_migration import split_sql_statements
            if (type(sql) is not str or type(formatted) is not bool
                    or (parameters is not None and type(parameters) is not dict)
                    or len(split_sql_statements(sql))!=1
                    or transaction_id is not self._active):
                raise ValueError('same original transaction and one reviewed SQL statement required')
            expected=('INTRANS',) if self._active is not None else ('IDLE',)
            isolation=sql==_ISOLATION
            if isolation:
                if self._active is None or not self._first or parameters is not None or formatted:
                    raise ValueError('read-only isolation must be original first statement')
            elif not re.match(r'\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\b',sql,re.I):
                raise ValueError('role and transaction controls belong to native binding')
            try:
                if isolation:self._status(expected)
                else:self._probe(expected)
                bound=re.sub(r'(?<!:):([a-z_][a-z0-9_]*)',r'%(\1)s',sql)
                cursor=self._connection.execute(bound,parameters or {})
                result={'formattedRecords':json.dumps(cursor.fetchall(),default=str)} if formatted else {'numberOfRecordsUpdated':cursor.rowcount}
                self._first=False;self._probe(expected)
                return result
            except Exception:
                # End connection rather than attempt a second transaction on
                # an uncertain SQL/role/origin state. No provider replay grant.
                self._quarantine();raise RuntimeError('native request SQL outcome unconfirmed') from None

    def commit(self,tx):
        with self._lock:
            request_db_origin_policy()
            if tx is None or tx is not self._active:raise ValueError('exact original commit required')
            try:
                self._probe(('INTRANS',))
                if self._connection.execute('COMMIT').statusmessage!='COMMIT':raise RuntimeError()
                self._active=None;self._probe(('IDLE',))
            except Exception:
                self._quarantine();raise RuntimeError('native request commit unconfirmed; read only') from None

    def rollback(self,tx):
        # Cleanup remains possible after policy drift; it cannot mint authority.
        with self._lock:
            if tx is None or tx is not self._active:raise ValueError('exact original rollback required')
            try:
                self._status(('INTRANS','INERROR'))
                if self._connection.execute('ROLLBACK').statusmessage!='ROLLBACK':raise RuntimeError()
                self._active=None;self._probe(('IDLE',))
            except Exception:
                self._quarantine();raise RuntimeError('native request rollback unconfirmed') from None
