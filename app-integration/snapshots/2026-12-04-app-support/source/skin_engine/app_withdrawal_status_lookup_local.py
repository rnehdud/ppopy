from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF durable readback capability prepared before the original account close.

An isolated native caller receives a random, short-lived lookup token only
after its digest commits. Closure binds that row to its audit in the SAME
transaction. A fresh reader can then inspect metadata after session retirement
or server restart, without the old bearer, worker authority or any write/retry.
Operating route, native secure persistence and metadata purge remain held.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
from datetime import timedelta
import hashlib
import hmac
import re
import secrets
from types import MappingProxyType
from uuid import UUID

from .app_account_postgres import _rows
from .app_provider_withdrawal_session_binding_local import PostgresWithdrawalBindingLocal, _utc
from .app_provider_withdrawal_close_local import VerifiedProviderWithdrawalCloseLocal
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_failure

_ISSUER = object()
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _policy():
    guard_withdrawal_request_review()
    expected = {"version":"1.0.0", "scope":"isolated_local_review",
        "runtime_registered":False, "public_enabled":False,
        "operating_member_transport_authorized":False, "provider_live_calls_authorized":False,
        "native_persistence_connected":False, "automatic_retry":False,
        "whole_erasure_receipt":False, "SDK_cleanup_confirmed":False,
        "maximum_grant_seconds":300, "writer_role":"miray_app_account_service",
        "reader_role":"miray_app_withdrawal_status_reader",
        "credential_storage":"SHA256_lookup_token_and_original_session_only_no_raw_credentials",
        "closure_binding":"same_transaction_original_provider_session_operation_and_unique_audit",
        "snapshot":"repeatable_read_read_only_committed_metadata", "payload_fields_read":[]}
    p = load("app_withdrawal_status_lookup_local")
    if p != expected or any(type(p[k]) is not type(v) for k, v in expected.items()):
        raise RuntimeError("withdrawal lookup local policy unavailable")
    return p


def _operation(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("canonical native operation UUID required")
    return value


def _lookup(token, operation_ref):
    _policy()
    return lookup_fields(token,operation_ref)


def lookup_fields(token,operation_ref):
    if type(token) is not str or not _TOKEN.fullmatch(token):
        raise ValueError("bounded original lookup token required")
    return {"lookup_ref":"sha256:"+hashlib.sha256(token.encode("ascii")).hexdigest(),
        "operation_ref":_operation(operation_ref)}


def _metadata_schema(execute, tx, *, session_receipts=False):
    # A row hidden by RLS, a view/rule, or inherited evidence must not appear
    # to be an absent original operation. No credential/payload is inspected.
    names = {"service.app_withdrawal_status_lookup", "service.app_provider_revoke_journal",
        "identity.app_account", "identity.app_auth_binding", "audit.access_event"}
    if session_receipts:names.add("service.app_withdrawal_operation_attempt")
    rows = _rows(execute("""SELECT n.nspname||'.'||c.relname AS relation,
        c.relkind::text AS kind,c.relrowsecurity OR c.relforcerowsecurity AS rls,
        (SELECT count(*) FROM pg_catalog.pg_rewrite r WHERE r.ev_class=c.oid) AS rules,
        (SELECT count(*) FROM pg_catalog.pg_inherits i WHERE i.inhparent=c.oid OR i.inhrelid=c.oid) AS inheritance
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname||'.'||c.relname IN ('service.app_withdrawal_status_lookup',
            'service.app_provider_revoke_journal','identity.app_account','identity.app_auth_binding','audit.access_event','service.app_withdrawal_operation_attempt')""",
        transaction_id=tx,formatted=True))
    rows=[r for r in rows if r.get("relation") in names]
    if (len(rows)!=len(names) or {r.get("relation") for r in rows}!=names
            or any(set(r)!={"relation","kind","rls","rules","inheritance"} or r["kind"]!="r" or r["rls"] is not False
                or any(type(r[k]) is not int or r[k]!=0 for k in ("rules","inheritance")) for r in rows)):
        raise RuntimeError("original withdrawal metadata schema unconfirmed")


class PreparedWithdrawalLookupLocal:
    __slots__ = ("_token", "_operation", "_binding", "_expires_ms")

    def __init__(self, token, operation, binding, expires_ms, *, _issuer=None):
        if _issuer is not _ISSUER: raise TypeError("committed original lookup grant required")
        for name, value in zip(self.__slots__, (token, operation, binding, expires_ms)):
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value): raise AttributeError("lookup grant is immutable")
    def __repr__(self): return "<PreparedWithdrawalLookupLocal redacted>"

    def native_request(self):
        # Trusted isolated native transport ONLY; no JS/vault/log composition.
        return MappingProxyType({"lookup_token":self._token, "operation_ref":self._operation})


class WithdrawalStatusCloseGuardLocal:
    __slots__ = ("_binding", "_args", "_authority", "_transaction")

    def __init__(self, grant, *, _issuer=None):
        if _issuer is not _ISSUER: raise TypeError("prepared original lookup guard required")
        self._binding, self._args = grant._binding, _lookup(grant._token, grant._operation)
        self._authority, self._transaction = None, None

    def __repr__(self): return "<WithdrawalStatusCloseGuardLocal redacted>"

    def bind_verified_credentials(self, authority, *, code, nonce, reference_key):
        _policy()
        if (type(authority) is not VerifiedProviderWithdrawalCloseLocal or self._authority is not None
                or type(reference_key) is not bytes or len(reference_key)<32
                or type(code) is not str):
            raise ValueError("same verified original closure credentials required")
        provider = authority._args["provider"]
        if provider == "kakao":
            from .app_kakao_identity import _ACCESS_TOKEN
            if not _ACCESS_TOKEN.fullmatch(code): raise ValueError("bounded original Kakao token required")
        elif provider not in {"apple","google"} or not 16<=len(code)<=1024:
            raise ValueError("bounded original provider authorization code required")
        if (provider=="apple" and (type(nonce) is not str or not 32<=len(nonce)<=128)) or (provider in {"google","kakao"} and nonce is not None):
            raise ValueError("same original provider nonce required")
        digest = lambda kind, value: "sha256:"+hmac.new(reference_key,
            f"withdrawal-revoke\0{provider}\0{kind}\0{value}".encode(), hashlib.sha256).hexdigest()
        self._args.update(code_ref=digest("code",code), nonce_ref=digest("nonce",nonce) if nonce is not None else None)
        self._authority = authority

    def lock_before_close(self, execute, *, account_ref, transaction_id, authority):
        _policy()
        if (self._transaction is not None or authority is not self._authority
                or execute is not self._binding._accounts.execute):
            raise RuntimeError("original lookup closure transaction required")
        self._transaction = transaction_id
        self._binding._connection(transaction_id)
        args = dict(self._args, account_ref=account_ref, **{
            "provider":authority._args["provider"], "subject_ref":authority._args["subject_ref"],
            "participant_id":authority._participant,
            "session_ref":"sha256:"+authority._args["token_digest"]})
        rows = _rows(execute("""SELECT lookup_ref FROM service.app_withdrawal_status_lookup
            WHERE lookup_ref=:lookup_ref AND operation_ref=CAST(:operation_ref AS uuid)
              AND account_ref=:account_ref AND provider=:provider AND subject_ref=:subject_ref
              AND participant_id=CAST(:participant_id AS uuid) AND session_ref=:session_ref
              AND issued_at<=clock_timestamp() AND expires_at>clock_timestamp()
              AND expires_at<=issued_at+interval '300 seconds'
              AND withdrawal_event_hash IS NULL AND withdrawn_at IS NULL
              AND code_ref IS NULL AND nonce_ref IS NULL FOR UPDATE""",
            args, transaction_id=transaction_id, formatted=True))
        if rows != [{"lookup_ref":args["lookup_ref"]}]:
            raise RuntimeError("original committed lookup grant unavailable")
        self._args = args

    def bind_closed_audit(self, execute, *, account_ref, transaction_id, event_hash, withdrawn_at):
        _policy()
        if (self._transaction is None or self._transaction != transaction_id
                or self._args.get("account_ref") != account_ref
                or execute is not self._binding._accounts.execute
                or type(event_hash) is not str or re.fullmatch(r"[0-9a-f]{64}",event_hash) is None):
            raise RuntimeError("original lookup audit transaction required")
        self._binding._connection(transaction_id)
        args = dict(self._args, event_hash=event_hash, withdrawn_at=withdrawn_at)
        result = execute("""UPDATE service.app_withdrawal_status_lookup l SET
            withdrawal_event_hash=:event_hash,withdrawn_at=CAST(:withdrawn_at AS timestamptz),
            code_ref=:code_ref,nonce_ref=:nonce_ref
            WHERE l.lookup_ref=:lookup_ref AND l.operation_ref=CAST(:operation_ref AS uuid)
              AND l.withdrawal_event_hash IS NULL AND l.expires_at>clock_timestamp()
              AND EXISTS(SELECT 1 FROM identity.app_account a WHERE a.account_ref=l.account_ref
                  AND a.state='WITHDRAWN' AND a.withdrawn_at=CAST(:withdrawn_at AS timestamptz))
              AND EXISTS(SELECT 1 FROM audit.access_event e WHERE e.subject_ref=l.account_ref
                  AND e.event_hash=:event_hash AND e.actor_role='participant'
                  AND e.action='app_account_withdrawal_requested' AND e.zone='app_account_history'
                  AND e.outcome='allowed')
              AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=l.account_ref
                  AND actor_role='participant' AND action='app_account_withdrawal_requested'
                  AND zone='app_account_history' AND outcome='allowed')=1""",
            args, transaction_id=transaction_id)
        if type(result.get("numberOfRecordsUpdated")) is not int or result["numberOfRecordsUpdated"] != 1:
            raise RuntimeError("atomic original closure lookup binding unconfirmed")


def require_lookup_close_guard(value, authority):
    _policy()
    if (type(value) is not WithdrawalStatusCloseGuardLocal
            or type(authority) is not VerifiedProviderWithdrawalCloseLocal
            or value._authority is not authority):
        raise ValueError("same typed original lookup closure guard required")


class PostgresWithdrawalLookupPreparationLocal:
    def __init__(self, binding, *, deployment_context):
        _policy()
        if not reviewed_source_context(deployment_context) or type(binding) is not PostgresWithdrawalBindingLocal:
            raise ValueError("explicit isolated original binding required")
        # The binding proof and preparation share the actual account connection.
        require_component_context(deployment_context,binding)
        self._context=deployment_context
        # They must not independently begin transactions on that connection.
        self._binding, self._slot = binding, binding._slot

    def prepare(self, *, bearer, operation_ref):
        p = _policy(); operation_ref = _operation(operation_ref)
        if type(bearer) is not str or re.fullmatch(r"[A-Za-z0-9_-]{32,200}",bearer) is None:
            raise ValueError("bounded original bearer required")
        if not self._slot.acquire(blocking=False): raise RuntimeError("original lookup preparation running")
        accounts = self._binding._accounts; tx = None
        try:
            token = secrets.token_urlsafe(32); args = _lookup(token, operation_ref)
            digest = hashlib.sha256(bearer.encode("ascii")).hexdigest()
            tx = accounts.begin(); original = self._binding._read(digest, tx, lock=True)
            issued = _utc(original["now"])
            expires = min(issued+timedelta(seconds=p["maximum_grant_seconds"]), _utc(original["session_expires_at"]))
            args.update(account_ref=original["account_ref"], provider=original["provider"],
                subject_ref=original["provider_subject_ref"], participant_id=original["participant_id"],
                session_ref="sha256:"+digest, issued_at=issued.isoformat(), expires_at=expires.isoformat())
            written = accounts.execute("""INSERT INTO service.app_withdrawal_status_lookup(
                lookup_ref,account_ref,provider,subject_ref,participant_id,session_ref,operation_ref,issued_at,expires_at)
                VALUES(:lookup_ref,:account_ref,:provider,:subject_ref,CAST(:participant_id AS uuid),
                    :session_ref,CAST(:operation_ref AS uuid),CAST(:issued_at AS timestamptz),CAST(:expires_at AS timestamptz))""",
                args, transaction_id=tx)
            if type(written.get("numberOfRecordsUpdated")) is not int or written["numberOfRecordsUpdated"] != 1:
                raise RuntimeError("original lookup insertion unconfirmed")
            self._binding._same(original,self._binding._read(digest,tx,lock=True),
                int(issued.timestamp()*1000),int(expires.timestamp()*1000))
            accounts.commit(tx); tx = None
            return PreparedWithdrawalLookupLocal(token,operation_ref,self._binding,int(expires.timestamp()*1000),_issuer=_ISSUER)
        except Exception:
            diagnostic_failure()
            if tx is not None:
                try: accounts.rollback(tx)
                except Exception: pass
            raise RuntimeError("original lookup preparation unconfirmed; no closure or automatic retry") from None
        finally: self._slot.release()

    def close_guard(self, grant):
        _policy()
        if type(grant) is not PreparedWithdrawalLookupLocal or grant._binding is not self._binding:
            raise ValueError("same committed original lookup grant required")
        return WithdrawalStatusCloseGuardLocal(grant,_issuer=_ISSUER)


class WithdrawalLookupOutcomeLocal:
    __slots__ = ("_status", "_expires_ms")

    def __init__(self, status, expires_ms, *, _issuer=None):
        if _issuer is not _ISSUER: raise TypeError("committed lookup snapshot required")
        object.__setattr__(self,"_status",MappingProxyType(status))
        object.__setattr__(self,"_expires_ms",expires_ms)

    def __setattr__(self, name, value): raise AttributeError("lookup outcome is immutable")
    def __repr__(self): return "<WithdrawalLookupOutcomeLocal redacted>"
    def status(self): return self._status


class PostgresWithdrawalStatusLookupLocal:
    def __init__(self, execute, begin, commit, rollback, *, deployment_context):
        _policy()
        if not reviewed_source_context(deployment_context) or not all(callable(f) for f in (execute,begin,commit,rollback)):
            raise ValueError("explicit isolated read-only adapters required")
        self.execute,self.begin,self.commit,self.rollback = execute,begin,commit,rollback
        require_repository_context(deployment_context,execute,begin,commit,rollback)
        self._context=deployment_context

    def read(self, *, lookup_token, operation_ref):
        args = _lookup(lookup_token,operation_ref); tx = None; commit_started = False
        try:
            tx = self.begin()
            self.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",transaction_id=tx)
            role = _rows(self.execute("""SELECT current_user AS role,
                r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls AS privileged,
                CASE WHEN to_regclass('service.app_withdrawal_operation_attempt') IS NULL THEN false ELSE
                  has_column_privilege(current_user,'service.app_withdrawal_operation_attempt','close_claimed_at','SELECT') END AS session_receipts
                FROM pg_catalog.pg_roles r WHERE r.rolname=current_user""",transaction_id=tx,formatted=True))
            if len(role)!=1 or type(role[0].get("session_receipts")) is not bool:
                raise RuntimeError("original receipt reader unavailable")
            session_receipts=role[0].pop("session_receipts")
            if role != [{"role":_policy()["reader_role"],"privileged":False}]:
                raise RuntimeError("limited original lookup role required")
            _metadata_schema(self.execute,tx,session_receipts=session_receipts)
            rows = _rows(self.execute((_SESSION_READ_SQL if session_receipts else _PROVIDER_READ_SQL),
                args,transaction_id=tx,formatted=True))
            fields = {"account_state","provider","original_binding","original_closure","no_closure_recorded",
                "provider_state","journal_count","original_dispatch","issued_at","expires_at","withdrawn_at","reserved_at","outcome_at","read_at"}
            if len(rows)!=1 or set(rows[0])!=fields or rows[0]["original_binding"] is not True:
                raise RuntimeError("original lookup snapshot unavailable")
            r=rows[0]; now=_utc(r["read_at"]); issued=_utc(r["issued_at"]); expires=_utc(r["expires_at"])
            if not issued<=now<expires<=issued+timedelta(seconds=_policy()["maximum_grant_seconds"]):
                raise RuntimeError("original lookup expired")
            closed = r["original_closure"] is True
            if not closed and r["no_closure_recorded"] is not True:
                raise RuntimeError("original closure attribution unavailable")
            state=r["provider_state"]
            if state is None:
                if type(r["journal_count"]) is not int or r["journal_count"] != 0 or any(r[k] is not None for k in ("original_dispatch","reserved_at","outcome_at")):
                    raise RuntimeError("absent original journal unavailable")
                state="NOT_RECORDED"
            else:
                if not closed or type(r["journal_count"]) is not int or r["journal_count"] != 1 or r["original_dispatch"] is not True or state not in {
                        "CODE_EXCHANGE_RESERVED","REVOKE_RESERVED","ACKNOWLEDGED","UNCONFIRMED"}:
                    raise RuntimeError("original journal unavailable")
                reserved=_utc(r["reserved_at"])
                if not issued<=_utc(r["withdrawn_at"])<=reserved<=now:
                    raise RuntimeError("original journal time unavailable")
                if state=="CODE_EXCHANGE_RESERVED":
                    if r["outcome_at"] is not None: raise RuntimeError("original exchange reservation unavailable")
                elif not reserved<=_utc(r["outcome_at"])<=now:
                    raise RuntimeError("original journal outcome time unavailable")
            if closed and not issued<=_utc(r["withdrawn_at"])<expires:
                raise RuntimeError("original closure time unavailable")
            if closed and session_receipts and r['provider'] in ('apple','google'):
                if r['provider']=='google':
                    from .app_stored_google_token_status_local import read_original_status
                else:
                    from .app_stored_apple_token_status_local import read_original_status
                stored_state=read_original_status(self.execute,tx,lookup_args=args)
                if stored_state is not None and stored_state!='NOT_RECORDED':
                    if state!='NOT_RECORDED':
                        raise RuntimeError('overlapping original provider records unconfirmed')
                    state=stored_state
            commit_started = True
            self.commit(tx); tx=None
            return WithdrawalLookupOutcomeLocal({"account_closed":closed,
                "closure_state":"CLOSED" if closed else "NOT_RECORDED",
                "provider_state":state,"provider_acknowledged_in_record":state=="ACKNOWLEDGED",
                "journal_record_present":state!="NOT_RECORDED", "read_at":r["read_at"],
                "SDK_cleanup_confirmed":False,"whole_deletion_completed":False,
                "automatic_retry":False,"operationally_eligible":False},int(expires.timestamp()*1000),_issuer=_ISSUER)
        except Exception:
            if tx is not None and not commit_started:
                try: self.rollback(tx)
                except Exception: pass
            raise RuntimeError("original withdrawal lookup unconfirmed; no retry or deletion") from None


_SESSION_READ_SQL = """SELECT a.state AS account_state,l.provider,
                (b.provider=l.provider AND b.provider_subject_ref=l.subject_ref
                  AND (SELECT count(*) FROM identity.app_auth_binding WHERE account_ref=l.account_ref)=1) AS original_binding,
                ((l.withdrawal_event_hash IS NOT NULL OR (l.code_ref IS NULL AND l.nonce_ref IS NULL
                  AND l.withdrawn_at IS NULL AND attempt.challenge_claimed_at IS NULL AND attempt.challenge_nonce_ref IS NULL
                  AND attempt.close_claimed_at=a.withdrawn_at
                  AND e.event_hash=encode(sha256(convert_to(e.previous_hash||'|participant|app_account_withdrawal_requested|app_account_history|'
                    ||l.account_ref||'|allowed|sha256:'||encode(sha256(convert_to('withdrawal-session-close'||chr(1)||l.lookup_ref||chr(1)
                      ||l.operation_ref::text||chr(1)||l.session_ref,'UTF8')),'hex'),'UTF8')),'hex'))) AND a.state='WITHDRAWN'
                  AND a.withdrawn_at=coalesce(l.withdrawn_at,attempt.close_claimed_at) AND a.created_at<=a.withdrawn_at
                  AND (l.withdrawal_event_hash IS NULL OR e.event_hash=l.withdrawal_event_hash) AND e.actor_role='participant'
                  AND e.action='app_account_withdrawal_requested' AND e.zone='app_account_history' AND e.outcome='allowed'
                  AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=l.account_ref
                    AND actor_role='participant' AND action='app_account_withdrawal_requested'
                    AND zone='app_account_history' AND outcome='allowed')=1) AS original_closure,
                (l.withdrawal_event_hash IS NULL AND l.withdrawn_at IS NULL AND l.code_ref IS NULL AND l.nonce_ref IS NULL
                  AND a.state='ACTIVE' AND a.withdrawn_at IS NULL
                  AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=l.account_ref
                    AND actor_role='participant' AND action='app_account_withdrawal_requested'
                    AND zone='app_account_history' AND outcome='allowed')=0
                  AND (SELECT count(*) FROM service.app_provider_revoke_journal WHERE account_ref=l.account_ref)=0) AS no_closure_recorded,
                j.state AS provider_state,
                (SELECT count(*) FROM service.app_provider_revoke_journal WHERE account_ref=l.account_ref) AS journal_count,
                CASE WHEN j.account_ref IS NULL THEN NULL ELSE
                  (j.code_ref=l.code_ref AND j.nonce_ref IS NOT DISTINCT FROM l.nonce_ref) END AS original_dispatch,
                to_char(l.issued_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS issued_at,
                to_char(l.expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at,
                to_char(coalesce(l.withdrawn_at,CASE WHEN attempt.challenge_claimed_at IS NULL THEN attempt.close_claimed_at END) AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS withdrawn_at,
                to_char(j.reserved_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS reserved_at,
                to_char(j.observed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS outcome_at,
                to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS read_at
                FROM service.app_withdrawal_status_lookup l JOIN identity.app_account a USING(account_ref)
                JOIN identity.app_auth_binding b USING(account_ref)
                LEFT JOIN service.app_withdrawal_operation_attempt attempt ON attempt.lookup_ref=l.lookup_ref
                LEFT JOIN audit.access_event e ON e.subject_ref=l.account_ref AND e.action='app_account_withdrawal_requested'
                  AND (l.withdrawal_event_hash IS NULL OR e.event_hash=l.withdrawal_event_hash)
                LEFT JOIN service.app_provider_revoke_journal j ON j.account_ref=l.account_ref
                  AND j.provider=l.provider AND j.withdrawal_event_hash=l.withdrawal_event_hash AND j.withdrawn_at=l.withdrawn_at
                WHERE l.lookup_ref=:lookup_ref AND l.operation_ref=CAST(:operation_ref AS uuid)
                  AND l.provider IN ('apple','google')
                  AND l.issued_at<=clock_timestamp() AND l.expires_at>clock_timestamp()
                  AND l.expires_at<=l.issued_at+interval '300 seconds'"""
_PROVIDER_READ_SQL = """SELECT a.state AS account_state,l.provider,
                (b.provider=l.provider AND b.provider_subject_ref=l.subject_ref
                  AND (SELECT count(*) FROM identity.app_auth_binding WHERE account_ref=l.account_ref)=1) AS original_binding,
                (l.withdrawal_event_hash IS NOT NULL AND a.state='WITHDRAWN'
                  AND a.withdrawn_at=l.withdrawn_at AND a.created_at<=a.withdrawn_at
                  AND e.event_hash=l.withdrawal_event_hash AND e.actor_role='participant'
                  AND e.action='app_account_withdrawal_requested' AND e.zone='app_account_history' AND e.outcome='allowed'
                  AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=l.account_ref
                    AND actor_role='participant' AND action='app_account_withdrawal_requested'
                    AND zone='app_account_history' AND outcome='allowed')=1) AS original_closure,
                (l.withdrawal_event_hash IS NULL AND l.withdrawn_at IS NULL AND l.code_ref IS NULL AND l.nonce_ref IS NULL
                  AND a.state='ACTIVE' AND a.withdrawn_at IS NULL
                  AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=l.account_ref
                    AND actor_role='participant' AND action='app_account_withdrawal_requested'
                    AND zone='app_account_history' AND outcome='allowed')=0
                  AND (SELECT count(*) FROM service.app_provider_revoke_journal WHERE account_ref=l.account_ref)=0) AS no_closure_recorded,
                j.state AS provider_state,
                (SELECT count(*) FROM service.app_provider_revoke_journal WHERE account_ref=l.account_ref) AS journal_count,
                CASE WHEN j.account_ref IS NULL THEN NULL ELSE
                  (j.code_ref=l.code_ref AND j.nonce_ref IS NOT DISTINCT FROM l.nonce_ref) END AS original_dispatch,
                to_char(l.issued_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS issued_at,
                to_char(l.expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at,
                to_char(l.withdrawn_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS withdrawn_at,
                to_char(j.reserved_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS reserved_at,
                to_char(j.observed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS outcome_at,
                to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS read_at
                FROM service.app_withdrawal_status_lookup l JOIN identity.app_account a USING(account_ref)
                JOIN identity.app_auth_binding b USING(account_ref)
                LEFT JOIN audit.access_event e ON e.subject_ref=l.account_ref AND e.event_hash=l.withdrawal_event_hash
                LEFT JOIN service.app_provider_revoke_journal j ON j.account_ref=l.account_ref
                  AND j.provider=l.provider AND j.withdrawal_event_hash=l.withdrawal_event_hash AND j.withdrawn_at=l.withdrawn_at
                WHERE l.lookup_ref=:lookup_ref AND l.operation_ref=CAST(:operation_ref AS uuid)
                  AND l.provider IN ('apple','google')
                  AND l.issued_at<=clock_timestamp() AND l.expires_at>clock_timestamp()
                  AND l.expires_at<=l.issued_at+interval '300 seconds'"""
