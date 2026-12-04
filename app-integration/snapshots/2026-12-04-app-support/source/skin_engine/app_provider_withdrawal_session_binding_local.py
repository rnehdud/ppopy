"""OFF signed native withdrawal binding from the original authenticated bearer.

Uses explicit isolated adapters and a synthetic signing key. No member notice,
sensitive consent, StoreKit access or client account/provider claim is required
to leave. It neither closes an account nor registers an HTTP/runtime route.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
import base64
from datetime import datetime, timezone
import hashlib
import json
import re
from threading import Lock
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from .app_account_postgres import PostgresAccountRepository, _rows
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_stage,diagnostic_failure
from .app_withdrawal_proof_profile_local import proof_scope


def binding_policy():
    p = load("app_provider_withdrawal_binding_local")
    if (p.get("version") != "1.0.0" or p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in ("runtime_registered", "native_plugin_registered",
                "operating_credential_access_authorized", "operating_member_transport_authorized",
                "actual_OS_member_attestation", "persistent_writes", "automatic_retry", "whole_erasure_receipt"))
            or p.get("method") != "withdrawal_binding" or p.get("account_role") != "miray_app_account_service"
            or p.get("identity") != "original_bearer_single_active_server_provider_binding_no_client_claims"
            or p.get("notice_requirement") != "none_for_leaving_service"
            or p.get("credential_storage") != "native_invocation_memory_only_no_JS_logs_or_vault_write"
            or p.get("signature") != "pinned_P256_SHA256_raw64"
            or p.get("owner") != "original_native_epoch_and_vault_before_after_await_terminal_on_failure"
            or p.get("provider_binding_contract") != "apple_google_kakao_server_only"
            or any(type(p.get(k)) is not int or p[k] != v for k, v in {
                "maximum_proof_seconds":300, "maximum_request_bytes":512,
                "maximum_response_bytes":8192, "maximum_payload_bytes":4096}.items())):
        raise RuntimeError("native withdrawal binding policy unavailable")
    return p


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result: raise ValueError("duplicate binding request key")
        result[key] = value
    return result


def _ms(value):
    number = int(value.timestamp() * 1000)
    if not 0 <= number <= 9007199254740991: raise ValueError("bounded UTC clock required")
    return number


def _utc(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset().total_seconds() != 0:
        raise ValueError("UTC database time required")
    return result


class PostgresWithdrawalBindingLocal:
    """Read-only proof, rechecked across signing/commit/serialization.

The trusted native adapter retains its original non-admin connection. The
exact guarded Data API adapter instead owns each original transaction and
checks source/role/principal before and after every SQL statement.
There are no implicit credentials, role switches or provider calls here.
"""
    def __init__(self, *, accounts, signing_key, deployment_context, proof_profile=None):
        binding_policy()
        if (not reviewed_source_context(deployment_context) or type(accounts) is not PostgresAccountRepository
                or not isinstance(signing_key, ec.EllipticCurvePrivateKey)
                or not isinstance(signing_key.curve, ec.SECP256R1)):
            raise ValueError("explicit isolated account and P256 adapters required")
        proof_scope(proof_profile, signing_key, "withdrawal_binding")
        require_component_context(deployment_context,proof_profile)
        require_repository_context(deployment_context,accounts.execute,accounts.begin,accounts.commit,accounts.rollback)
        self._context=deployment_context
        self._proof_profile = proof_profile
        self._accounts, self._key = accounts, signing_key
        from .app_withdrawal_data_api_origin_local import DataApiWithdrawalRequestDBLocal
        db = getattr(getattr(accounts, "execute", None), "__self__", None)
        self._data_api_db = db if type(db) is DataApiWithdrawalRequestDBLocal else None
        self._original = None
        self._slot = Lock()
        self._connection(None)

    def __repr__(self): return "<PostgresWithdrawalBindingLocal redacted>"

    def _connection(self, tx):
        diagnostic_stage('binding_connection')
        if self._data_api_db is not None:
            self._data_api_db.binding_connection_identity(self._accounts, tx)
        rows = _rows(self._accounts.execute("""SELECT current_user AS role,
            pg_backend_pid() AS backend,current_database() AS database,
            r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls AS privileged
            FROM pg_catalog.pg_roles r WHERE r.rolname=current_user""", transaction_id=tx, formatted=True))
        if (len(rows) != 1 or set(rows[0]) != {"role", "backend", "database", "privileged"}
                or rows[0]["role"] != (self._data_api_db.binding_account_role()
                    if self._data_api_db is not None else binding_policy()["account_role"])
                or rows[0]["privileged"] is not False
                or type(rows[0]["backend"]) is not int or rows[0]["backend"] <= 0
                or type(rows[0]["database"]) is not str):
            raise RuntimeError("original non-admin account connection required")
        identity = (self._data_api_db.binding_connection_identity(self._accounts, tx, rows[0])
                    if self._data_api_db is not None else (rows[0]["backend"], rows[0]["database"]))
        if self._original is not None and identity != self._original:
            raise RuntimeError("original account database connection changed")
        self._original = identity

    def _read(self, digest, tx, *, lock=False):
        self._connection(tx)
        query = """SELECT a.account_ref,b.provider,b.provider_subject_ref,
            p.participant_id::text AS participant_id,
            to_char(p.expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS session_expires_at,
            to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS now
            FROM identity.app_account a JOIN service.app_account_participant m USING(account_ref)
            JOIN service.participant_session p USING(participant_id)
            JOIN identity.app_auth_binding b USING(account_ref)
            WHERE a.state='ACTIVE' AND encode(p.token_digest,'hex')=:digest
                AND p.expires_at>clock_timestamp() AND b.provider IN ('apple','google','kakao')
                AND (SELECT count(*) FROM identity.app_auth_binding WHERE account_ref=a.account_ref)=1
            """ + ("FOR UPDATE OF a FOR SHARE OF p" if lock else "")
        parameters = {"digest":digest}
        if self._data_api_db is not None and self._data_api_db._role_profile=='separated_account':
            from .app_withdrawal_binding_helper_local import policy,SQL
            policy();query=SQL;parameters['lock']=lock
        rows = _rows(self._accounts.execute(query,parameters,transaction_id=tx,formatted=True))
        diagnostic_stage('binding_session_match')
        if len(rows) != 1 or set(rows[0]) != {"account_ref", "provider", "provider_subject_ref", "participant_id", "session_expires_at", "now"}:
            raise RuntimeError("single active original provider session required")
        r = rows[0]
        if any(type(r[k]) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", r[k]) is None
                for k in ("account_ref", "provider_subject_ref")) or r["provider"] not in {"apple", "google", "kakao"}:
            raise RuntimeError("server provider binding invalid")
        _utc(r["session_expires_at"]); _utc(r["now"])
        if type(r["participant_id"]) is not str or str(UUID(r["participant_id"])) != r["participant_id"]:
            raise RuntimeError("canonical bound participant required")
        if lock:
            diagnostic_stage('binding_link_lock')
            # Existing 0017 helper locks the link without exposing UPDATE on it.
            # Account FOR UPDATE also blocks a new provider FK insertion. The
            # provider identity is re-read; this proof is not close authority.
            locked = _rows(self._accounts.execute("""SELECT service.lock_active_app_history_participant(
                :account_ref,CAST(:participant_id AS uuid)) AS locked""", r, transaction_id=tx, formatted=True))
            if locked != [{"locked":True}]: raise RuntimeError("original account link unconfirmed")
        return r

    @staticmethod
    def _same(original, current, issued, expires):
        if (any(current[k] != original[k] for k in ("account_ref", "provider", "provider_subject_ref", "participant_id", "session_expires_at"))
                or not issued <= _ms(_utc(current["now"])) < expires):
            raise RuntimeError("original provider binding changed or expired")

    def dispatch(self, *, bearer, body):
        p = binding_policy()
        scope = proof_scope(self._proof_profile, self._key, "withdrawal_binding")
        if (type(bearer) is not str or re.fullmatch(r"[A-Za-z0-9_-]{32,200}", bearer) is None
                or type(body) is not bytes or not 1 <= len(body) <= p["maximum_request_bytes"]):
            raise ValueError("bounded original bearer and native request required")
        try:
            request = json.loads(body, object_pairs_hook=_pairs)
            if (type(request) is not dict or set(request) != {"method", "request_id"}
                    or request["method"] != p["method"] or type(request["request_id"]) is not str
                    or str(UUID(request["request_id"])) != request["request_id"]): raise ValueError()
        except Exception:
            raise ValueError("native UUID request only; no account or provider claims") from None
        if not self._slot.acquire(blocking=False): raise RuntimeError("binding request already running")
        tx = None
        try:
            digest = hashlib.sha256(bearer.encode("ascii")).hexdigest()
            tx = self._accounts.begin()
            original = self._read(digest, tx, lock=True)
            issued = _ms(_utc(original["now"]))
            expires = min(issued + p["maximum_proof_seconds"] * 1000, _ms(_utc(original["session_expires_at"])))
            if expires <= issued: raise RuntimeError("original session expired")
            payload = json.dumps({"version":p["version"], "scope":scope, "kind":p["method"],
                "request_id":request["request_id"], "account_ref":original["account_ref"], "provider":original["provider"],
                "session_ref":"sha256:" + digest, "session_expires_at":original["session_expires_at"],
                "issued_ms":issued, "expires_ms":expires}, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if len(payload) > p["maximum_payload_bytes"]: raise RuntimeError("binding payload unavailable")
            signature = self._key.sign(payload, ec.ECDSA(hashes.SHA256()))
            r, s = utils.decode_dss_signature(signature)
            signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
            self._same(original, self._read(digest, tx, lock=True), issued, expires)
            self._accounts.commit(tx); tx = None
            response = json.dumps({"version":p["version"], "scope":scope,
                "payload":base64.b64encode(payload).decode("ascii"),
                "signature":base64.b64encode(signature).decode("ascii")}, sort_keys=True, separators=(",", ":")).encode()
            if len(response) > p["maximum_response_bytes"]: raise RuntimeError("binding response unavailable")
            self._same(original, self._read(digest, None), issued, expires)
            return response
        except Exception:
            diagnostic_failure()
            if tx is not None:
                try: self._accounts.rollback(tx)
                except Exception: pass
            raise RuntimeError("native withdrawal binding unconfirmed; no automatic retry") from None
        finally:
            self._slot.release()
