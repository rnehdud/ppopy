"""Request-bound Data API transport with origin checks and no automatic replay.

Trusted repositories supply SQL; this is not a SQL authorization sandbox.
Nontransactional repository reads run in a READ ONLY transaction and roll back.
Any uncertain SDK outcome quarantines this adapter. A local pause/policy denial
can still roll back its own known transaction without minting new authority.
"""
from collections.abc import Mapping
from functools import lru_cache
import hashlib
import json
import re
import time
from threading import RLock

from .app_public_dispatch import PublicRequestOperation
from .config_loader import load
from .app_request_timing import record

_PROBE = """SELECT o.cluster_identifier,o.database_oid::bigint AS database_oid,o.in_recovery,
 current_database() AS database,current_user AS role,session_user AS principal,
 r.rolsuper,r.rolcreatedb,r.rolcreaterole,r.rolreplication,r.rolbypassrls,r.rolinherit,r.rolcanlogin,
 (SELECT count(*)::integer FROM pg_catalog.pg_auth_members WHERE member=r.oid) AS memberships,
 pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(f.prosrc,'UTF8')),'hex') AS function_sha256,
 f.prosecdef AS security_definer,owner.rolname AS function_owner,l.lanname AS function_language,
 f.proconfig AS function_config
 FROM service.app_withdrawal_database_origin() o
 JOIN pg_catalog.pg_roles r ON r.rolname=current_user
 JOIN pg_catalog.pg_proc f ON f.oid='service.app_withdrawal_database_origin()'::regprocedure
 JOIN pg_catalog.pg_roles owner ON owner.oid=f.proowner
 JOIN pg_catalog.pg_language l ON l.oid=f.prolang"""
_OPERATIONS = {'new_login','member_intake','history_grant','member_read','member_logout','sensitive_withdrawal','account_withdrawal'}


@lru_cache(maxsize=1)
def _loop_snapshot_templates():
    # Cache SQL strings only. No account, binding, row, or authority is cached.
    from .miray_closed_loop_envelope_store_test import (
        ACTIVE_ACCOUNT_SQL,LOCKED_CLOCK_SQL,record_metadata_sql,record_read_snapshot_sql,
        live_query_sql,RECORD_EXISTS_SQL,QUOTA_STATUS_SQL,LOCKED_ACCOUNT_SNAPSHOT_SQL,CIPHERTEXT_CHUNKS_SQL)
    # Reviewed SELECTs only. Their fresh origin/role proof and result travel in
    # one response; no DB fact or authorization is cached between statements.
    from .app_routine_portfolio import PORTFOLIO_SNAPSHOT, PORTFOLIO_STAMP, LOCKED_PORTFOLIO_STAMP
    return frozenset((LOCKED_ACCOUNT_SNAPSHOT_SQL,live_query_sql(RECORD_EXISTS_SQL),live_query_sql(QUOTA_STATUS_SQL),live_query_sql(CIPHERTEXT_CHUNKS_SQL),
        LOCKED_PORTFOLIO_STAMP,PORTFOLIO_SNAPSHOT,PORTFOLIO_STAMP,ACTIVE_ACCOUNT_SQL,LOCKED_CLOCK_SQL,record_metadata_sql(False),record_read_snapshot_sql(),
        "SELECT contract_version,revision,payload FROM service.app_routine_portfolio WHERE account_ref=:account",
        "SELECT pg_advisory_xact_lock(hashtextextended(:key,0))",
        "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
        """SELECT service.lock_active_app_history_participant(
               :account_ref,CAST(:participant_id AS uuid)) AS locked"""))


@lru_cache(maxsize=1)
def _account_display_templates():
    from .app_account_postgres import current_member_account_sql
    from .app_server_verifiers import MEMBER_ACCESS_SQL
    from .app_routine_portfolio import PORTFOLIO_PUBLIC_SNAPSHOT, PORTFOLIO_PUBLIC_STAMP
    from .app_saved_candidates import SAVED_CANDIDATES_SQL
    return frozenset((current_member_account_sql(), MEMBER_ACCESS_SQL, PORTFOLIO_PUBLIC_SNAPSHOT,
                      PORTFOLIO_PUBLIC_STAMP, SAVED_CANDIDATES_SQL))


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _parameter(name, value):
    if not isinstance(name,str) or not name or not name.replace('_','').isalnum():
        raise ValueError('named SQL parameter required')
    if value is None: encoded={'isNull':True}
    elif type(value) is bool: encoded={'booleanValue':value}
    elif type(value) is int: encoded={'longValue':value}
    elif type(value) is str: encoded={'stringValue':value}
    elif type(value) is bytes: encoded={'blobValue':value}
    else: raise ValueError('unsupported SQL parameter')
    return {'name':name,'value':encoded}


class _Transaction:
    def __repr__(self): return '<PublicDatabaseTransaction>'


class _CancelledBegin(Exception):
    pass


class DatabaseResumePending(RuntimeError):
    """Every Begin was explicitly cancelled before a transaction existed."""


class PublicDatabaseUnavailable(RuntimeError):
    """Infrastructure/pause failure, never an invalid member or user payload."""


class PublicDatabaseOutcomeUnconfirmed(RuntimeError):
    """Safe diagnostic labels only; never authorizes replay or rollback.

    Lambda may log exception text. Keep SQL/message/parameters, transaction IDs,
    request IDs and arbitrary service errors out of that text and our fields.
    """
    def __init__(self, error):
        response=getattr(error,'response',None)
        status=None;code=None;state=None
        if type(response) is dict:
            meta=response.get('ResponseMetadata');detail=response.get('Error')
            if type(meta) is dict:
                value=meta.get('HTTPStatusCode')
                if type(value) is int and 400<=value<=599:status=value
            if type(detail) is dict:
                value=detail.get('Code')
                if value in ('DatabaseErrorException','AccessDeniedException','BadRequestException',
                             'ForbiddenException','TransactionNotFoundException',
                             'DatabaseResumingException','ServiceUnavailableError','InternalServerErrorException'):
                    code=value
                message=detail.get('Message')
                if code=='DatabaseErrorException' and type(message) is str and len(message)<=16384:
                    match=re.search(r'\bSQLSTATE\s*:\s*([0-9A-Z]{5})\b',message,re.IGNORECASE)
                    if match:state=match[1].upper()
        self.http_status,self.service_error_code,self.sqlstate=status,code,state
        labels=dict(http_status=status,service_error_code=code,sqlstate=state,
                    outcome_still_unconfirmed=True,automatic_replay_allowed=False)
        super().__init__('database outcome unconfirmed; no automatic replay; '+
                         json.dumps(labels,sort_keys=True,separators=(',',':')))


class _PublicDataApiTransport:
    def __init__(self, client, *, operation, purpose):
        self._operation=operation
        self._purpose=purpose
        self._client=client
        self._lock=RLock()
        self._active=None
        self._transaction_id=None
        self._first=False
        self._poisoned=False
        self._sdk_calls=0
        self._sdk_seconds=0.0
        policy=self._reviewed_binding()
        self._policy_identity=_fingerprint(policy)
        self._origin_pin = _fingerprint(policy['origin'])
        self._credentials_pin = _fingerprint({'credentials':policy['credentials'], 'owner_secret_arn':policy['owner_secret_arn']})
        self._origin=dict(policy['origin'])
        self._credential=dict(policy['credentials'][purpose])
        meta=getattr(client,'meta',None)
        retries=getattr(getattr(meta,'config',None),'retries',None)
        if (getattr(meta,'region_name',None)!='ap-northeast-2'
                or getattr(getattr(meta,'service_model',None),'service_name',None)!='rds-data'
                or not isinstance(retries,Mapping) or retries.get('total_max_attempts')!=1
                or any(not callable(getattr(client,name,None)) for name in
                       ('begin_transaction','execute_statement','commit_transaction','rollback_transaction'))):
            raise ValueError('same-region Data API with SDK retries disabled required')

    def __repr__(self): return '<PublicRequestDataApi redacted>'

    def _reviewed_binding(self):
        self._operation.check()
        p,deployment,version,scope,operations=self._binding_contract()
        if (p.get('version')!=version
                or p.get('scope')!=scope
                or type(p.get('origin')) is not dict or type(p.get('credentials')) is not dict
                or not p['credentials'] or self._purpose not in p['credentials']
                or _fingerprint(p['origin'])!=deployment['database_origin_sha256']
                or _fingerprint({'credentials':p['credentials'],'owner_secret_arn':p.get('owner_secret_arn')})!=deployment['credential_policy_sha256']):
            raise PermissionError('exact public origin and credential review required')
        origin=p['origin']
        if (set(origin)!={'cluster_arn','database','cluster_identifier','database_oid','function_sha256','function_owner'}
                or not re.fullmatch(r'arn:aws:rds:ap-northeast-2:000000000000:cluster:[A-Za-z0-9-]+',str(origin['cluster_arn']))
                or origin['database']!='skinanalysis'
                or type(origin['cluster_identifier']) is not str or not origin['cluster_identifier'].isascii()
                or not origin['cluster_identifier'].isdigit()
                or not 0<int(origin['cluster_identifier'])<2**64
                or str(int(origin['cluster_identifier']))!=origin['cluster_identifier']
                or type(origin['database_oid']) is not int or not 0<origin['database_oid']<2**32
                or not re.fullmatch(r'[a-f0-9]{64}',str(origin['function_sha256']))
                or origin['function_owner']!='miray_app_withdrawal_origin_owner'):
            raise ValueError('reviewed primary source origin required')
        secrets=[]
        roles=[]
        for credential in p['credentials'].values():
            if (type(credential) is not dict or set(credential)!={'secret_arn','role','operations'}
                    or not re.fullmatch(r'arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:[A-Za-z0-9/_+=.@-]+',str(credential['secret_arn']))
                    or not re.fullmatch(r'miray_[a-z0-9_]+',str(credential['role']))
                    or type(credential['operations']) is not list or not credential['operations']
                    or len(set(credential['operations']))!=len(credential['operations'])
                    or any(op not in operations for op in credential['operations'])):
                raise ValueError('explicit limited credential purposes required')
            secrets.append(credential['secret_arn'])
            roles.append(credential['role'])
        if (len(set(secrets))!=len(secrets) or len(set(roles))!=len(roles)
                # RDS-managed administrator secrets use the reserved
                # rds!cluster-UUID suffix. This is an exclusion reference;
                # runtime IAM never grants access to the administrator secret.
                or not re.fullmatch(r'arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:(?:[A-Za-z0-9/_+=.@-]+|rds!cluster-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}-[A-Za-z0-9]{6})',str(p.get('owner_secret_arn')))
                or p['owner_secret_arn'] in secrets
                or self._operation._operation not in p['credentials'][self._purpose]['operations']):
            raise PermissionError('distinct non-owner credential for this operation required')
        return p

    def _check(self):
        if self._poisoned: raise RuntimeError('database outcome unconfirmed; adapter quarantined')
        try:
            if _fingerprint(self._reviewed_binding())!=self._policy_identity:
                raise PermissionError('public database binding changed')
        except (PermissionError,ValueError,KeyError,TypeError):
            raise PublicDatabaseUnavailable('public database work unavailable') from None

    def _call(self, name, *, _cancelled_begin=False, _metric=None, **kwargs):
        if self._poisoned: raise RuntimeError('database adapter quarantined')
        started=time.monotonic()
        self._sdk_calls+=1
        try:
            result=getattr(self._client,name)(**kwargs)
            if type(result) is not dict or result.get('ResponseMetadata',{}).get('HTTPStatusCode')!=200:
                raise RuntimeError('Data API ACK unavailable')
            return result
        except Exception as error:
            response=getattr(error,'response',None)
            if (_cancelled_begin and name=='begin_transaction' and type(response) is dict
                    and type(response.get('Error')) is dict
                    and response['Error'].get('Code')=='DatabaseResumingException'
                    and (not isinstance(self, PublicRequestDataApi) or
                         isinstance(response.get('ResponseMetadata'), dict) and response['ResponseMetadata'].get('HTTPStatusCode') == 400)):
                # AWS documents this pre-transaction request as cancelled.
                raise _CancelledBegin() from None
            self._poisoned=True
            raise PublicDatabaseOutcomeUnconfirmed(error) from None
        finally:
            elapsed=time.monotonic()-started
            self._sdk_seconds+=elapsed
            for metric in ("db", "db_"+self._purpose, "db_"+name):
                record(metric,elapsed)
            if _metric is not None:record(_metric,elapsed)

    def _binding(self):
        return {'resourceArn':self._origin['cluster_arn'],'secretArn':self._credential['secret_arn'],'database':self._origin['database']}

    def _execute(self, sql, parameters=None, *, formatted=False, metric=None):
        self._check()
        kwargs={**self._binding(),'transactionId':self._transaction_id,'sql':sql,
                'parameters':[_parameter(k,v) for k,v in (parameters or {}).items()]}
        if formatted: kwargs['formatRecordsAs']='JSON'
        return self._call('execute_statement',_metric=metric,**kwargs)

    def _probe(self):
        self._check()
        result=self._execute(_PROBE,formatted=True,metric='db_origin_probe')
        expected=self._expected_probe()
        self._validate_probe(result,expected)

    def _expected_probe(self):
        expected={key:self._origin[key] for key in ('cluster_identifier','database_oid','database','function_sha256','function_owner')}
        expected.update(in_recovery=False,role=self._credential['role'],principal=self._credential['role'],
                        rolsuper=False,rolcreatedb=False,rolcreaterole=False,rolreplication=False,rolbypassrls=False,
                        rolinherit=False,rolcanlogin=True,memberships=0,security_definer=True,
                        function_language='sql',function_config=['search_path=pg_catalog'])
        return expected

    def _validate_probe(self,result,expected):
        try: rows=json.loads(result['formattedRecords'])
        except (KeyError,TypeError,ValueError): rows=None
        if rows!=[expected] or (rows and any(type(rows[0][k]) is not type(v) for k,v in expected.items())):
            raise PublicDatabaseUnavailable('public database origin or bounded role not confirmed')

    def _member_read_snapshot(self,sql,parameters):
        # Exact read-only repository query, not arbitrary SQL. Both the origin
        # proof and current bearer/notices are freshly read in one statement.
        expected=self._expected_probe()
        key='poppy_expected_origin'
        if key in parameters:raise ValueError('reserved snapshot parameter')
        query="""WITH origin_snapshot AS MATERIALIZED (""" + _PROBE + """),
            allowed_origin AS MATERIALIZED (
                SELECT * FROM origin_snapshot WHERE to_jsonb(origin_snapshot)=CAST(:poppy_expected_origin AS jsonb)
            ), member_snapshot AS MATERIALIZED (
                SELECT member.* FROM allowed_origin CROSS JOIN LATERAL (""" + sql + """) member
            )
            SELECT 'origin' AS snapshot_kind,to_jsonb(o)::text AS snapshot_row FROM origin_snapshot o
            UNION ALL SELECT 'member',to_jsonb(m)::text FROM member_snapshot m"""
        result=self._execute(query,{**parameters,key:json.dumps(expected)},formatted=True,metric='db_fused_read')
        try:
            rows=json.loads(result['formattedRecords'])
            if (type(rows) is not list or any(type(r) is not dict or set(r)!={'snapshot_kind','snapshot_row'}
                    or r['snapshot_kind'] not in ('origin','member') for r in rows)):
                raise ValueError('snapshot shape')
            origin=[json.loads(r['snapshot_row']) for r in rows if r['snapshot_kind']=='origin']
            members=[json.loads(r['snapshot_row']) for r in rows if r['snapshot_kind']=='member']
            self._validate_probe({'formattedRecords':json.dumps(origin)},expected)
            if any(type(r) is not dict for r in members):
                raise ValueError('member shape')
        except (KeyError,TypeError,ValueError):
            raise PublicDatabaseUnavailable('public member snapshot unavailable') from None
        return {**result,'formattedRecords':json.dumps(members)}

    def _member_append_snapshot(self, parameters):
        from .miray_closed_loop_envelope_store_test import record_append_snapshot_sql
        expected = self._expected_probe()
        key = 'poppy_expected_origin'
        if key in parameters:
            raise ValueError('reserved snapshot parameter')
        result = self._execute(record_append_snapshot_sql(origin_probe=_PROBE),
                               {**parameters, key: json.dumps(expected)}, formatted=True,metric='db_fused_write')
        rows = json.loads(result['formattedRecords'])
        origins = [json.loads(row['payload']) for row in rows if row['part'] == 'origin']
        self._validate_probe({'formattedRecords': json.dumps(origins)}, expected)
        return {**result, 'formattedRecords': json.dumps([row for row in rows if row['part'] != 'origin'])}

    def _member_quota_mutation(self,sql,parameters):
        from .app_member_quota_queries import GUARDED_MUTATIONS,INSERT_USAGE_SQL
        expected=self._expected_probe();key='poppy_expected_origin'
        if key in parameters:raise ValueError('reserved snapshot parameter')
        query=("WITH origin_snapshot AS MATERIALIZED ("+_PROBE+"""),
            allowed_origin AS MATERIALIZED (
                SELECT * FROM origin_snapshot WHERE to_jsonb(origin_snapshot)=CAST(:poppy_expected_origin AS jsonb)
            ), changed AS ("""+GUARDED_MUTATIONS[(self._purpose,sql)]+""" RETURNING 1)
            SELECT 'origin' AS kind,to_jsonb(o)::text AS payload FROM origin_snapshot o
            UNION ALL SELECT 'ack',jsonb_build_object('count',count(*)::integer)::text FROM changed""")
        result=self._execute(query,{**parameters,key:json.dumps(expected)},formatted=True,metric='db_fused_write')
        rows=json.loads(result['formattedRecords'])
        if (type(rows) is not list or any(type(row) is not dict or set(row)!={'kind','payload'}
                or row['kind'] not in ('origin','ack') for row in rows)):
            raise PublicDatabaseUnavailable('quota mutation snapshot unavailable')
        self._validate_probe({'formattedRecords':json.dumps(
            [json.loads(row['payload']) for row in rows if row['kind']=='origin'])},expected)
        acks=[json.loads(row['payload']) for row in rows if row['kind']=='ack']
        if len(acks)!=1 or set(acks[0])!={'count'} or type(acks[0]['count']) is not int or acks[0]['count'] not in (0,1):
            raise PublicDatabaseUnavailable('quota mutation acknowledgement unavailable')
        if sql==INSERT_USAGE_SQL and acks[0]['count']!=1:
            raise PublicDatabaseUnavailable('quota reservation acknowledgement unavailable')
        return {**result,'numberOfRecordsUpdated':acks[0]['count']}

    def _can_snapshot_member_read(self,sql,formatted):
        if type(self) is not PublicRequestDataApi or self._operation._operation not in ('member_read', 'member_intake'):
            return False
        from .app_member_read_queries import READ_TEMPLATES, STATEMENT_TEMPLATES
        from .app_member_quota_queries import QUOTA_READ_TEMPLATES
        if not formatted:
            return (self._purpose, sql) in STATEMENT_TEMPLATES
        if (self._purpose, sql) in READ_TEMPLATES or (self._purpose,sql) in QUOTA_READ_TEMPLATES:
            return True
        from .app_server_verifiers import MEMBER_LOGIN_SQL
        from .miray_closed_loop_envelope_store_test import LIVE_RECORD_AUTHORITY_SQL
        return ((self._purpose == 'account' and self._operation._operation == 'member_read' and sql in _account_display_templates())
                or (self._purpose in ('loop_read', 'loop_write') and sql in _loop_snapshot_templates())
                or sql in (LIVE_RECORD_AUTHORITY_SQL, MEMBER_LOGIN_SQL, MEMBER_LOGIN_SQL+" AND accepted_notice_versions->>'history_storage'=:history_storage"))

    def _begin(self, *, read_only=False, probe_on_open=True, read_committed=False):
        with self._lock:
            self._check()
            if self._active is not None: raise RuntimeError('original transaction still active')
            retry=self._resume_policy()
            attempts,delay=retry['max_attempts'],retry['delay_seconds']
            for attempt in range(attempts):
                self._check()
                try:
                    result=self._call('begin_transaction',_cancelled_begin=True,**self._binding())
                    break
                except _CancelledBegin:
                    if attempt+1==attempts:
                        self._poisoned=True
                        raise DatabaseResumePending('database resume bound exhausted') from None
                    time.sleep(delay)
            tx=result.get('transactionId')
            if type(tx) is not str or not tx:
                self._poisoned=True
                raise RuntimeError('database begin unconfirmed')
            self._transaction_id=tx
            self._active=_Transaction()
            self._first=True
            try:
                if read_only:
                    self._execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ ONLY' if read_committed else 'SET TRANSACTION READ ONLY')
                    if probe_on_open:
                        self._probe()
                    self._first=False
            except Exception:
                if not self._poisoned: self.rollback(self._active)
                raise
            return self._active

    def begin(self):
        return self._begin()

    def _require_transaction(self, transaction):
        if transaction is None or transaction is not self._active:
            raise ValueError('same original transaction required')

    def execute(self, sql, parameters=None, *, transaction_id=None, formatted=False):
        with self._lock:
            self._check()
            if (type(sql) is not str or not sql.strip() or type(formatted) is not bool
                    or (parameters is not None and not isinstance(parameters,Mapping))):
                raise ValueError('reviewed SQL and named parameters required')
            # Validate all values before issuing a new transaction.
            for key,value in (parameters or {}).items(): _parameter(key,value)
            if transaction_id is None:
                tx=self._begin(read_only=True)
                try:
                    result=self._execute(sql,parameters,formatted=formatted)
                    self._probe()
                    return result
                finally:
                    if not self._poisoned: self.rollback(tx)
            self._require_transaction(transaction_id)
            if sql in ('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ',
                       'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'):
                if not self._first or parameters is not None or formatted:
                    raise ValueError('transaction isolation must be the first statement')
                result=self._execute(sql)
                # Like begin_read_only(), this exact transaction-local SET
                # returns no member data and grants no authority. Public member
                # queries prove origin in/before every subsequent statement,
                # and commit always probes again (even for an empty transaction).
                # Do not spend an extra round trip proving the setup statement.
                if not (type(self) is PublicRequestDataApi
                        and self._operation._operation in ('member_read', 'member_intake')):
                    self._probe()
                self._first=False
                return result
            if (type(self) is PublicRequestDataApi and formatted and self._purpose == 'loop_write'
                    and self._operation._operation == 'member_intake'):
                from .miray_closed_loop_envelope_store_test import record_append_snapshot_sql
                if sql == record_append_snapshot_sql():
                    self._first = False
                    return self._member_append_snapshot(parameters or {})
            if self._can_snapshot_member_read(sql,formatted):
                self._first=False
                return self._member_read_snapshot(sql,parameters or {})
            if (type(self) is PublicRequestDataApi and self._purpose=='loop_reserve'
                    and self._operation._operation=='member_intake' and not formatted):
                from .app_member_quota_queries import GUARDED_MUTATIONS
                if (self._purpose,sql) in GUARDED_MUTATIONS:
                    self._first=False
                    return self._member_quota_mutation(sql,parameters or {})
            self._probe()
            self._first=False
            return self._execute(sql,parameters,formatted=formatted)

    def begin_read_only(self):
        """Private request verifier lifetime; no business write uses this lease."""
        return self._begin(read_only=True)

    def commit(self, transaction):
        with self._lock:
            self._require_transaction(transaction)
            self._probe()
            # Recheck pause after the probe response, immediately before commit.
            self._check()
            result=self._call('commit_transaction',resourceArn=self._origin['cluster_arn'],
                              secretArn=self._credential['secret_arn'],transactionId=self._transaction_id)
            if (type(result.get('transactionStatus')) is not str
                    or result['transactionStatus'].casefold()!='transaction committed'):
                self._poisoned=True
                raise RuntimeError('database commit status unconfirmed')
            self._active=None;self._transaction_id=None

    def rollback(self, transaction):
        with self._lock:
            self._require_transaction(transaction)
            # Use the original frozen binding even after pause/config drift.
            result=self._call('rollback_transaction',resourceArn=self._origin['cluster_arn'],
                              secretArn=self._credential['secret_arn'],transactionId=self._transaction_id)
            if (type(result.get('transactionStatus')) is not str
                    or result['transactionStatus'].casefold()!='rollback complete'):
                self._poisoned=True
                raise RuntimeError('database rollback status unconfirmed')
            self._active=None;self._transaction_id=None


class PublicRequestDataApi(_PublicDataApiTransport):
    """Only the original HTTP dispatch capability admits member repositories."""
    def begin_read_only(self):
        # The caller issues each statement through execute(transaction_id=...),
        # which proves origin in or before every query. Standalone execute()
        # uses the original eager check before its direct _execute().
        return self._begin(read_only=True, probe_on_open=False)

    def __init__(self,client,*,operation,purpose):
        if type(operation) is not PublicRequestOperation:
            raise TypeError('dispatch-issued request operation required')
        super().__init__(client,operation=operation,purpose=purpose)

    def _check(self):
        try:
            self._operation.check()
            self._check_binding()
        except (PermissionError, ValueError, KeyError, TypeError):
            raise PublicDatabaseUnavailable('public database work unavailable') from None

    def _check_binding(self):
        """Local adapter checks after the owning operation has been checked.

        The loop database checks its shared operation once before checking all
        four adapters, without an I/O or yield between them. Direct adapter
        calls still enter through _check and check that operation themselves.
        """
        if self._poisoned:
            raise RuntimeError('database outcome unconfirmed; adapter quarantined')
        try:
            policy, deployment, version, scope, operations = self._binding_contract()
            # The constructor validated every ARN, role and allowed operation.
            # Recheck exact config content and both independent deployment pins
            # before every call. No bearer, consent or DB result is memoized.
            if (_fingerprint(policy) != self._policy_identity
                    or deployment['database_origin_sha256'] != self._origin_pin
                    or deployment['credential_policy_sha256'] != self._credentials_pin
                    or policy['version'] != version or policy['scope'] != scope
                    or self._operation._operation not in operations
                    or self._operation._operation not in self._credential['operations']
                    or type(policy['origin']) is not dict or type(policy['credentials']) is not dict
                    or any(type(c) is not dict or type(c['operations']) is not list for c in policy['credentials'].values())):
                raise PermissionError('public database binding changed')
        except (PermissionError, ValueError, KeyError, TypeError):
            raise PublicDatabaseUnavailable('public database work unavailable') from None

    def _binding_contract(self):
        return (load('app_public_database_binding_review'),load('app_public_runtime_review')['deployment'],
            '1.0.0-public-request-database-binding-review-20261020',
            'public_request_adapter_binding_not_database_provisioning',_OPERATIONS)

    @property
    def _poisoned(self):return self._request_poisoned

    @_poisoned.setter
    def _poisoned(self,value):
        self._request_poisoned=value
        if value:self._operation._quarantine()

    def _call(self,name,**kwargs):
        # A known transaction may roll back after a pause, but no credential
        # may issue cleanup or new work after this request has lost an ACK.
        if self._operation._uncertain:raise RuntimeError('public request outcome uncertain; all database credentials stopped')
        return super()._call(name,**kwargs)

    def _resume_policy(self):
        retry=load('app_login_plan')['database_resume_retry']
        attempts,delay=retry['max_attempts'],retry['delay_seconds']
        if (type(attempts) is not int or not 1<=attempts<=3 or type(delay) is not int or not 0<=delay<=2
                or retry.get('retryable_error_code')!='DatabaseResumingException'
                or retry.get('existing_transaction_or_commit_retry') is not False):
            raise ValueError('existing bounded pre-transaction resume policy required')
        return retry
