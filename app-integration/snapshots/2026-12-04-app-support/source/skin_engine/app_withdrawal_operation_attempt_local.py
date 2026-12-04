"""OFF durable operation admission across fresh server requests.

The original active bearer AND committed lookup capability are required. A
database reservation commits before challenge issuance or credential capture
by the server flow. Unknown commit never admits that original attempt again.
This is not identity verification, close authority or a provider retry grant.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
from datetime import timedelta
import hashlib
import re

from .app_account_postgres import _rows
from .app_provider_withdrawal_session_binding_local import PostgresWithdrawalBindingLocal, _utc, _ms
from .app_withdrawal_status_lookup_local import (
    PostgresWithdrawalLookupPreparationLocal, PreparedWithdrawalLookupLocal,
    _ISSUER as _LOOKUP_ISSUER, _lookup,
)
from .config_loader import load


def operation_attempt_policy():
    expected = {
        "version":"1.0.0", "scope":"isolated_local_review",
        **{k:False for k in ("runtime_registered","operating_member_transport_authorized",
            "provider_live_calls_authorized","automatic_retry","whole_erasure_receipt","SDK_cleanup_confirmed")},
        "maximum_grant_seconds":300, "writer_role":"miray_app_account_service",
        "authority":"original_active_bearer_and_committed_lookup_digest_operation_only",
        "reservation":"commit_attempt_before_nonce_or_identity_close_provider_dispatch",
        "credential_storage":"HMAC_nonce_reference_only_no_raw_credentials",
        "failure":"unknown_commit_or_response_original_attempt_held_read_only",
        "disposition":"restrictive_lookup_FK_new_paired_expiry_review_required", "payload_fields_read":[],
    }
    p = load("app_withdrawal_operation_attempt_local")
    if p != expected or any(type(p[k]) is not type(v) for k,v in expected.items()):
        raise RuntimeError("isolated durable withdrawal admission policy unavailable")
    return p


class PostgresWithdrawalOperationAttemptLocal:
    def __init__(self, preparation, *, deployment_context):
        operation_attempt_policy()
        if (not reviewed_source_context(deployment_context)
                or type(preparation) is not PostgresWithdrawalLookupPreparationLocal
                or type(preparation._binding) is not PostgresWithdrawalBindingLocal):
            raise ValueError("explicit isolated original lookup preparation required")
        self._preparation = preparation
        require_component_context(deployment_context,preparation)
        self._context=deployment_context
        self._binding = preparation._binding
        self._slot = self._binding._slot

    def __repr__(self): return "<PostgresWithdrawalOperationAttemptLocal redacted>"

    def _schema(self, tx):
        a = self._binding._accounts
        # Lock the schema through reservation commit. No inherited rows, RLS,
        # rule/trigger substitution or changed foreign-key disposition.
        # SELECT obtains ACCESS SHARE through this transaction. Column-scoped
        # INSERT/UPDATE rights must not be widened merely to execute LOCK TABLE.
        a.execute("SELECT lookup_ref FROM service.app_withdrawal_operation_attempt WHERE false", transaction_id=tx)
        rows = _rows(a.execute("""SELECT c.relkind::text AS kind,c.relrowsecurity OR c.relforcerowsecurity AS rls,
            (SELECT count(*) FROM pg_inherits i WHERE i.inhparent=c.oid OR i.inhrelid=c.oid) AS inheritance,
            (SELECT count(*) FROM pg_rewrite r WHERE r.ev_class=c.oid) AS rules,
            (SELECT count(*) FROM pg_trigger t WHERE t.tgrelid=c.oid AND NOT t.tgisinternal) AS triggers,
            (SELECT json_agg(attname||':'||format_type(atttypid,atttypmod)||':'||attnotnull::text ORDER BY attname)
                FROM pg_attribute WHERE attrelid=c.oid AND attnum>0 AND NOT attisdropped)::text AS columns,
            (SELECT json_agg(pg_get_constraintdef(f.oid) ORDER BY pg_get_constraintdef(f.oid))
                FROM pg_constraint f WHERE f.conrelid=c.oid)::text AS constraints,
            (SELECT count(*) FROM pg_constraint f WHERE f.contype='f' AND f.confrelid=c.oid) AS incoming
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='service' AND c.relname='app_withdrawal_operation_attempt'""", transaction_id=tx, formatted=True))
        import json
        expected_columns = ["challenge_claimed_at:timestamp with time zone:false","challenge_nonce_ref:text:false",
            "close_claimed_at:timestamp with time zone:false","lookup_ref:text:true"]
        expected_constraints = sorted([
            "PRIMARY KEY (lookup_ref)",
            "FOREIGN KEY (lookup_ref) REFERENCES service.app_withdrawal_status_lookup(lookup_ref)",
            "CHECK ((challenge_nonce_ref ~ '^sha256:[0-9a-f]{64}$'::text))",
            "CHECK (((challenge_nonce_ref IS NULL) OR (challenge_claimed_at IS NOT NULL)))",
            "CHECK (((close_claimed_at IS NULL) OR (challenge_claimed_at IS NULL) OR ((challenge_nonce_ref IS NOT NULL) AND (close_claimed_at >= challenge_claimed_at))))",
        ])
        if (len(rows) != 1 or set(rows[0]) != {"kind","rls","inheritance","rules","triggers","columns","constraints","incoming"}
                or rows[0]["kind"] != "r" or rows[0]["rls"] is not False
                or any(type(rows[0][k]) is not int or rows[0][k] != 0 for k in ("inheritance","rules","triggers","incoming"))
                # PostgreSQL ORDER BY follows the database collation. Aurora
                # and a local C-locale cluster can order identical constraint
                # strings differently. Preserve exact strings and duplicates.
                or sorted(json.loads(rows[0]["columns"])) != expected_columns
                or sorted(json.loads(rows[0]["constraints"])) != expected_constraints):
            raise RuntimeError("durable attempt schema unconfirmed")

    def _original(self, bearer, lookup_token, operation_ref, tx):
        args = _lookup(lookup_token, operation_ref)
        if type(bearer) is not str or re.fullmatch(r"[A-Za-z0-9_-]{32,200}", bearer) is None:
            raise ValueError("bounded original bearer required")
        digest = hashlib.sha256(bearer.encode("ascii")).hexdigest()
        original = self._binding._read(digest, tx, lock=True)
        args.update(account_ref=original["account_ref"], provider=original["provider"],
            subject_ref=original["provider_subject_ref"], participant_id=original["participant_id"], session_ref="sha256:"+digest)
        rows = _rows(self._binding._accounts.execute("""SELECT
            to_char(issued_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS issued_at,
            to_char(expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at
            FROM service.app_withdrawal_status_lookup
            WHERE lookup_ref=:lookup_ref AND operation_ref=CAST(:operation_ref AS uuid)
              AND account_ref=:account_ref AND provider=:provider AND subject_ref=:subject_ref
              AND participant_id=CAST(:participant_id AS uuid) AND session_ref=:session_ref
              AND issued_at<=clock_timestamp() AND expires_at>clock_timestamp()
              AND withdrawal_event_hash IS NULL AND withdrawn_at IS NULL AND code_ref IS NULL AND nonce_ref IS NULL
            FOR UPDATE""", args, transaction_id=tx, formatted=True))
        if len(rows) != 1 or set(rows[0]) != {"issued_at","expires_at"}:
            raise RuntimeError("committed original capability unavailable")
        issued, expires = _utc(rows[0]["issued_at"]), _utc(rows[0]["expires_at"])
        if not issued < expires <= min(issued+timedelta(seconds=operation_attempt_policy()["maximum_grant_seconds"]),
                _utc(original["session_expires_at"])):
            raise RuntimeError("original grant lifetime changed")
        grant = PreparedWithdrawalLookupLocal(lookup_token, operation_ref, self._binding, _ms(expires), _issuer=_LOOKUP_ISSUER)
        return original, args, grant, _ms(issued)

    def _run(self, *, bearer, lookup_token, operation_ref, action, nonce_ref=None, provider_contract=None):
        operation_attempt_policy()
        if action not in {"challenge","challenge_record","close"}:
            raise ValueError("fixed original operation action required")
        if (action == "close" and provider_contract not in {"jwt","kakao"}) or (action != "close" and provider_contract is not None):
            raise ValueError("fixed original provider wire contract required")
        if nonce_ref is not None and (type(nonce_ref) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}",nonce_ref) is None):
            raise ValueError("trusted nonce digest required")
        if not self._slot.acquire(blocking=False): raise RuntimeError("original account connection busy")
        accounts = self._binding._accounts; tx = None
        try:
            tx = accounts.begin(); self._schema(tx)
            original, args, grant, issued = self._original(bearer, lookup_token, operation_ref, tx)
            providers = {"apple","google"} if provider_contract == "jwt" else {"kakao"}
            if action == "close" and original["provider"] not in providers:
                raise RuntimeError("original provider wire contract changed")
            if action != "close" and original["provider"] != "apple": raise RuntimeError("Apple challenge only")
            if (action == "challenge_record" or (action == "close" and original["provider"] == "apple")) != (nonce_ref is not None):
                raise RuntimeError("same original challenge required")
            args["challenge_nonce_ref"] = nonce_ref
            # The account row lock serializes different original operations,
            # not just callers that happen to share a Python object/connection.
            if _rows(accounts.execute("""SELECT j.lookup_ref FROM service.app_withdrawal_operation_attempt j
                JOIN service.app_withdrawal_status_lookup l USING(lookup_ref)
                WHERE l.account_ref=:account_ref AND l.lookup_ref<>:lookup_ref AND l.expires_at>clock_timestamp()
                  AND (j.challenge_claimed_at IS NOT NULL OR j.close_claimed_at IS NOT NULL)""",
                    args, transaction_id=tx, formatted=True)):
                raise RuntimeError("another original account attempt held")
            if action == "challenge":
                sql = """INSERT INTO service.app_withdrawal_operation_attempt(lookup_ref,challenge_claimed_at)
                    VALUES(:lookup_ref,clock_timestamp()) ON CONFLICT DO NOTHING"""
            elif action == "challenge_record":
                sql = """UPDATE service.app_withdrawal_operation_attempt SET challenge_nonce_ref=:challenge_nonce_ref
                    WHERE lookup_ref=:lookup_ref AND challenge_claimed_at IS NOT NULL
                      AND challenge_nonce_ref IS NULL AND close_claimed_at IS NULL"""
            elif original["provider"] == "apple":
                sql = """UPDATE service.app_withdrawal_operation_attempt SET close_claimed_at=clock_timestamp()
                    WHERE lookup_ref=:lookup_ref AND challenge_claimed_at IS NOT NULL
                      AND challenge_nonce_ref=:challenge_nonce_ref AND close_claimed_at IS NULL"""
            else:
                sql = """INSERT INTO service.app_withdrawal_operation_attempt(lookup_ref,close_claimed_at)
                    VALUES(:lookup_ref,clock_timestamp()) ON CONFLICT DO NOTHING"""
            written = accounts.execute(sql, args, transaction_id=tx)
            if type(written.get("numberOfRecordsUpdated")) is not int or written["numberOfRecordsUpdated"] != 1:
                raise RuntimeError("original attempt already reserved or unconfirmed")
            self._binding._same(original, self._binding._read(args["session_ref"][7:],tx,lock=True), issued,grant._expires_ms)
            accounts.commit(tx); tx = None
            # No authority comes from caller state. The returned opaque grant
            # still undergoes the existing same-transaction close/audit guard.
            return original, grant
        except Exception:
            if tx is not None:
                try: accounts.rollback(tx)
                except Exception: pass
            raise RuntimeError("original withdrawal attempt unconfirmed; do not resubmit") from None
        finally: self._slot.release()

    def reserve_challenge(self, **args): return self._run(action="challenge", **args)
    def record_challenge(self, **args): return self._run(action="challenge_record", **args)
    def reserve_close(self, **args): return self._run(action="close", **args)
