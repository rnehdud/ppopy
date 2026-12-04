from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF original Kakao close/unlink readback; no credentials or dispatch/retry.

The short-lived lookup token identifies a grant committed before closure. Only
its original closed audit, token HMAC and same reserved dispatch can join into
an outcome. An old/unlinked ACK cannot authorize SDK cleanup or whole erasure.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
from datetime import timedelta

from .app_account_postgres import _rows
from .app_provider_withdrawal_session_binding_local import _utc
from .app_withdrawal_status_lookup_local import _lookup, WithdrawalLookupOutcomeLocal, _ISSUER
from .config_loader import load


def _policy():
    guard_withdrawal_request_review()
    expected = {"version":"1.0.0","scope":"isolated_local_review","runtime_registered":False,
        "native_transport_connected":False,"operating_member_transport_authorized":False,
        "provider_live_calls_authorized":False,"automatic_retry":False,"whole_erasure_receipt":False,
        "SDK_cleanup_confirmed":False,"reader_role":"miray_app_kakao_withdrawal_status_reader",
        "provider":"kakao","maximum_grant_seconds":300,"payload_fields_read":[],
        "dispatch_attribution":"same_committed_lookup_operation_token_HMAC_and_reserved_dispatch"}
    p = load("app_kakao_withdrawal_lookup_local")
    if p != expected or any(type(p[k]) is not type(v) for k,v in expected.items()):
        raise RuntimeError("original Kakao readback local policy unavailable")
    return p


def _schema(execute, tx, *, session_receipts=False):
    names={"service.app_withdrawal_status_lookup","service.app_kakao_unlink_original_operation",
        "service.app_kakao_unlink_journal","service.app_provider_revoke_journal",
        "identity.app_account","identity.app_auth_binding","audit.access_event"}
    if session_receipts:names.add("service.app_withdrawal_operation_attempt")
    # Keep AccessShareLock on every inspected relation through the read-only
    # transaction. The reader has only column SELECT on identity/audit stores.
    for relation, column in (
        ("service.app_withdrawal_status_lookup", "lookup_ref"),
        ("service.app_kakao_unlink_original_operation", "lookup_ref"),
        ("service.app_kakao_unlink_journal", "account_ref"),
        ("service.app_provider_revoke_journal", "account_ref"),
        ("identity.app_account", "account_ref"),
        ("identity.app_auth_binding", "account_ref"),
        ("audit.access_event", "subject_ref"),
    ):
        execute(f"SELECT {column} FROM {relation} WHERE false",transaction_id=tx)
    rows=_rows(execute("""SELECT n.nspname||'.'||c.relname AS relation,
        c.relkind AS kind,c.relrowsecurity OR c.relforcerowsecurity AS rls,
        (SELECT count(*) FROM pg_catalog.pg_rewrite r WHERE r.ev_class=c.oid) AS rules,
        (SELECT count(*) FROM pg_catalog.pg_inherits i WHERE i.inhparent=c.oid OR i.inhrelid=c.oid) AS inheritance
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname||'.'||c.relname = ANY(CAST(:names AS text[]))""",
        {"names":"{"+",".join(sorted(names))+"}"},transaction_id=tx,formatted=True))
    if (len(rows)!=len(names) or {r.get("relation") for r in rows}!=names
            or any(set(r)!={"relation","kind","rls","rules","inheritance"} or r["kind"]!="r" or r["rls"] is not False
                or any(type(r[k]) is not int or r[k]!=0 for k in ("rules","inheritance")) for r in rows)):
        raise RuntimeError("original Kakao metadata schema unconfirmed")


class PostgresKakaoWithdrawalStatusLookupLocal:
    def __init__(self, execute, begin, commit, rollback, *, deployment_context):
        _policy()
        if not reviewed_source_context(deployment_context) or not all(callable(x) for x in (execute,begin,commit,rollback)):
            raise ValueError("explicit isolated Kakao read-only adapters required")
        self.execute,self.begin,self.commit,self.rollback=execute,begin,commit,rollback
        require_repository_context(deployment_context,execute,begin,commit,rollback)
        self._context=deployment_context

    def read(self, *, lookup_token, operation_ref):
        p=_policy();args=_lookup(lookup_token,operation_ref);tx=None
        try:
            tx=self.begin()
            self.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",transaction_id=tx)
            role=_rows(self.execute("""SELECT current_user AS role,
                r.rolcanlogin AS login,r.rolinherit AS inherit,
                r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls AS privileged,
                CASE WHEN to_regclass('service.app_withdrawal_operation_attempt') IS NULL THEN false ELSE
                  has_column_privilege(current_user,'service.app_withdrawal_operation_attempt','close_claimed_at','SELECT') END AS session_receipts
                FROM pg_catalog.pg_roles r WHERE r.rolname=current_user""",transaction_id=tx,formatted=True))
            if len(role)!=1 or type(role[0].get("session_receipts")) is not bool:raise RuntimeError("original receipt reader unavailable")
            session_receipts=role[0].pop("session_receipts")
            if role!=[{"role":p["reader_role"],"login":False,"inherit":False,"privileged":False}]:
                raise RuntimeError("limited original Kakao reader required")
            _schema(self.execute,tx,session_receipts=session_receipts)
            rows=_rows(self.execute((_SESSION_READ_SQL if session_receipts else _PROVIDER_READ_SQL),args,transaction_id=tx,formatted=True))
            fields={"original_binding","original_closure","no_closure_recorded","provider_state","journal_count",
                "link_count","original_dispatch","issued_at","expires_at","withdrawn_at","reserved_at","outcome_at","read_at"}
            if len(rows)!=1 or set(rows[0])!=fields or rows[0]["original_binding"] is not True:
                raise RuntimeError("original Kakao snapshot unavailable")
            r=rows[0];now=_utc(r["read_at"]);issued=_utc(r["issued_at"]);expires=_utc(r["expires_at"])
            if not issued<=now<expires<=issued+timedelta(seconds=p["maximum_grant_seconds"]):
                raise RuntimeError("original Kakao lookup expired")
            closed=r["original_closure"] is True
            if not closed and r["no_closure_recorded"] is not True:
                raise RuntimeError("original Kakao closure attribution unavailable")
            state=r["provider_state"]
            if state is None:
                if (type(r["journal_count"]) is not int or r["journal_count"]!=0
                        or type(r["link_count"]) is not int or r["link_count"]!=0
                        or any(r[k] is not None for k in ("original_dispatch","reserved_at","outcome_at"))):
                    raise RuntimeError("absent original Kakao journal unavailable")
                state="NOT_RECORDED"
            else:
                if (not closed or type(r["journal_count"]) is not int or r["journal_count"]!=1
                        or type(r["link_count"]) is not int or r["link_count"]!=1
                        or r["original_dispatch"] is not True
                        or state not in {"DISPATCH_RESERVED","ACKNOWLEDGED","UNCONFIRMED"}):
                    raise RuntimeError("original Kakao dispatch unavailable")
                reserved=_utc(r["reserved_at"])
                if not issued<=_utc(r["withdrawn_at"])<=reserved<=now:
                    raise RuntimeError("original Kakao journal time unavailable")
                if state=="DISPATCH_RESERVED":
                    if r["outcome_at"] is not None: raise RuntimeError("original Kakao reservation unavailable")
                elif not reserved<=_utc(r["outcome_at"])<=now:
                    raise RuntimeError("original Kakao outcome time unavailable")
            if closed and not issued<=_utc(r["withdrawn_at"])<expires:
                raise RuntimeError("original Kakao closure time unavailable")
            self.commit(tx);tx=None
            return WithdrawalLookupOutcomeLocal({"account_closed":closed,"closure_state":"CLOSED" if closed else "NOT_RECORDED",
                "provider_state":state,"provider_acknowledged_in_record":state=="ACKNOWLEDGED",
                "journal_record_present":state!="NOT_RECORDED","read_at":r["read_at"],"SDK_cleanup_confirmed":False,
                "whole_deletion_completed":False,"automatic_retry":False,"operationally_eligible":False},
                int(expires.timestamp()*1000),_issuer=_ISSUER)
        except Exception:
            if tx is not None:
                try: self.rollback(tx)
                except Exception: pass
            raise RuntimeError("original Kakao withdrawal lookup unconfirmed; no retry or deletion") from None


_SESSION_READ_SQL = """SELECT
                (b.provider='kakao' AND b.provider_subject_ref=l.subject_ref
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
                    AND zone='app_account_history' AND outcome='allowed')=0) AS no_closure_recorded,
                j.state AS provider_state,
                ((SELECT count(*) FROM service.app_kakao_unlink_journal WHERE account_ref=l.account_ref)
                  +(SELECT count(*) FROM service.app_provider_revoke_journal WHERE account_ref=l.account_ref)) AS journal_count,
                (SELECT count(*) FROM service.app_kakao_unlink_original_operation WHERE account_ref=l.account_ref) AS link_count,
                CASE WHEN j.account_ref IS NULL THEN NULL ELSE
                  (o.lookup_ref IS NOT NULL AND o.account_ref=l.account_ref AND o.withdrawal_event_hash=l.withdrawal_event_hash
                    AND o.dispatch_ref=j.dispatch_ref AND o.credential_ref=l.code_ref AND l.nonce_ref IS NULL) END AS original_dispatch,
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
                LEFT JOIN service.app_kakao_unlink_journal j ON j.account_ref=l.account_ref
                  AND j.withdrawal_event_hash=l.withdrawal_event_hash AND j.withdrawn_at=l.withdrawn_at
                LEFT JOIN service.app_kakao_unlink_original_operation o ON o.lookup_ref=l.lookup_ref
                WHERE l.lookup_ref=:lookup_ref AND l.operation_ref=CAST(:operation_ref AS uuid) AND l.provider='kakao'
                  AND l.issued_at<=clock_timestamp() AND l.expires_at>clock_timestamp()
                  AND l.expires_at<=l.issued_at+interval '300 seconds'"""
_PROVIDER_READ_SQL = """SELECT
                (b.provider='kakao' AND b.provider_subject_ref=l.subject_ref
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
                    AND zone='app_account_history' AND outcome='allowed')=0) AS no_closure_recorded,
                j.state AS provider_state,
                ((SELECT count(*) FROM service.app_kakao_unlink_journal WHERE account_ref=l.account_ref)
                  +(SELECT count(*) FROM service.app_provider_revoke_journal WHERE account_ref=l.account_ref)) AS journal_count,
                (SELECT count(*) FROM service.app_kakao_unlink_original_operation WHERE account_ref=l.account_ref) AS link_count,
                CASE WHEN j.account_ref IS NULL THEN NULL ELSE
                  (o.lookup_ref IS NOT NULL AND o.account_ref=l.account_ref AND o.withdrawal_event_hash=l.withdrawal_event_hash
                    AND o.dispatch_ref=j.dispatch_ref AND o.credential_ref=l.code_ref AND l.nonce_ref IS NULL) END AS original_dispatch,
                to_char(l.issued_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS issued_at,
                to_char(l.expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at,
                to_char(l.withdrawn_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS withdrawn_at,
                to_char(j.reserved_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS reserved_at,
                to_char(j.observed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS outcome_at,
                to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS read_at
                FROM service.app_withdrawal_status_lookup l JOIN identity.app_account a USING(account_ref)
                JOIN identity.app_auth_binding b USING(account_ref)
                LEFT JOIN audit.access_event e ON e.subject_ref=l.account_ref AND e.event_hash=l.withdrawal_event_hash
                LEFT JOIN service.app_kakao_unlink_journal j ON j.account_ref=l.account_ref
                  AND j.withdrawal_event_hash=l.withdrawal_event_hash AND j.withdrawn_at=l.withdrawn_at
                LEFT JOIN service.app_kakao_unlink_original_operation o ON o.lookup_ref=l.lookup_ref
                WHERE l.lookup_ref=:lookup_ref AND l.operation_ref=CAST(:operation_ref AS uuid) AND l.provider='kakao'
                  AND l.issued_at<=clock_timestamp() AND l.expires_at>clock_timestamp()
                  AND l.expires_at<=l.issued_at+interval '300 seconds'"""
