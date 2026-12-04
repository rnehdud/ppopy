"""Local-only encrypted routine delivery; no production crypto or HTTP binding.

Completion and the encrypted result commit in one PostgreSQL transaction.
Injected authenticated encryption must bind the full context below. This seam
does not reuse the Q3 skin-state Encrypt permission, implement KMS Decrypt,
grant history consent, store intake, or reconcile interrupted calculations.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .app_account_access import AccountAccessService
from .app_account_postgres import _rows
from .app_identity import _ref
from .app_participant_context import require_server_participant_context
from .app_quota_operation import require_server_quota_operation_context, _issue_server_quota_operation_context
from .config_loader import load
from .consumer_care_delivery import validate_consumer_care_delivery


_ISSUER = object()


def _config() -> dict:
    config = load("app_routine_result")
    if config["runtime_enabled"] is not False or config["scope"] != "synthetic_test_only":
        raise PermissionError("routine result seam is not an enabled runtime")
    return config


def _result(value: object) -> dict:
    consumer = load("consumer_api")
    if (not isinstance(value, dict)
            or set(value) != {"api_schema_version", "deployment_context", "persistence", "result"}
            or value["api_schema_version"] != consumer["request_schema_version"]
            or value["deployment_context"] != "synthetic_test"
            or value["persistence"] != "none"
            or not isinstance(value["result"], dict)
            or value["result"].get("schema_version") != consumer["care_response_schema_version"]):
        raise ValueError("trusted synthetic engine result contract required")
    _encode(value)  # Bound malformed/cyclic JSON before traversing restored text.
    validate_consumer_care_delivery(value["result"])
    return value


def _encode(value: object) -> bytes:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":"), sort_keys=True).encode("utf-8")
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("invalid routine result JSON") from exc
    if not 0 < len(encoded) <= _config()["max_plaintext_bytes"]:
        raise ValueError("routine result exceeds reviewed plaintext limit")
    return encoded


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate routine result JSON field")
        value[key] = item
    return value


class ServerRoutineResultContext:
    """Immutable engine-worker evidence. A client dictionary cannot complete work."""
    __slots__ = ("account_ref", "operation_ref", "_encoded")

    def __init__(self, account_ref: str, operation: object, result: object, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("routine result must be issued by the engine worker")
        workflow = require_server_quota_operation_context(operation)
        if workflow.feature != "routine_review":
            raise ValueError("routine review operation required")
        object.__setattr__(self, "account_ref", _ref(account_ref, "account_ref"))
        object.__setattr__(self, "operation_ref", workflow.operation_ref)
        object.__setattr__(self, "_encoded", _encode({
            "version": _config()["version"], "operation_ref": workflow.operation_ref,
            "result": _result(result),
        }))

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("routine result context is immutable")


def _issue_server_routine_result_context(*, account_ref: str, operation: object,
                                         result: object) -> ServerRoutineResultContext:
    """Internal engine composition only, after full calculation and authorization."""
    return ServerRoutineResultContext(account_ref, operation, result, _issuer=_ISSUER)


class PostgresRoutineResultRepository:
    def __init__(self, execute: Callable, begin: Callable, commit: Callable,
                 rollback: Callable, *, access: AccountAccessService,
                 history_notice_version: str,
                 encrypt: Callable[[bytes, dict], tuple[bytes, str]],
                 decrypt: Callable[[bytes, str, dict], bytes]):
        if not isinstance(history_notice_version, str) or not history_notice_version.strip():
            raise ValueError("reviewed separate history notice version required")
        _config()
        self.execute = execute; self.begin = begin; self.commit = commit; self.rollback = rollback
        self.access = access; self.history_notice_version = history_notice_version
        self.encrypt = encrypt; self.decrypt = decrypt

    def _authorize(self, participant: object, sensitive_consent: object) -> tuple[object, str]:
        _config()
        session = require_server_participant_context(participant)
        requirement = self.access.requirement("record_storage", participant=session,
                                            sensitive_consent=sensitive_consent)
        if requirement != "available":
            raise PermissionError(requirement)
        account = self.access.accounts.account_for_participant(participant_id=session.participant_id)
        rows = _rows(self.execute(
            """SELECT consent_ref FROM service.app_history_consent
               WHERE account_ref=:account_ref AND status='ACTIVE' AND policy=:policy
                 AND notice_version=:notice AND granted_at<=clock_timestamp()""",
            {"account_ref": account, "policy": load("app_sensitive_retention")["launch_policy"],
             "notice": self.history_notice_version}, formatted=True,
        ))
        if len(rows) != 1:
            raise PermissionError("current separate history notice required")
        return session, account

    def require_storage_access(self, *, participant: object, sensitive_consent: object) -> str:
        """Preflight the configured optional notice without allocating work."""
        _, account = self._authorize(participant, sensitive_consent)
        return account

    def _lock_consent(self, tx: str, session: object, account: str) -> str:
        notices = load("beta_privacy")["notices"]
        rows = _rows(self.execute(
            """SELECT service.lock_active_app_routine_result_consent(
                :account_ref,CAST(:participant_id AS uuid),:history_notice,
                :terms,:general,:sensitive) AS consent_ref""",
            {"account_ref": account, "participant_id": session.participant_id,
             "history_notice": self.history_notice_version,
             "terms": notices["service_terms"]["version"],
             "general": notices["general_personal_information"]["version"],
             "sensitive": notices["sensitive_information"]["version"]},
            transaction_id=tx, formatted=True,
        ))
        if len(rows) != 1 or rows[0].get("consent_ref") is None:
            raise PermissionError("current separate history consent required")
        return _ref(rows[0]["consent_ref"], "consent_ref")

    def _operation(self, tx: str, workflow: object, account: str, *, writing: bool = True) -> dict | None:
        if writing:
            self.execute("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
                         {"lock_key": f"quota-operation:{workflow.operation_ref}"}, transaction_id=tx)
        rows = _rows(self.execute(
            """SELECT account_ref,feature,status,created_at FROM service.app_quota_usage
               WHERE operation_ref=:operation_ref""" + (" FOR UPDATE" if writing else ""),
            {"operation_ref": workflow.operation_ref}, transaction_id=tx, formatted=True,
        ))
        if len(rows) > 1:
            raise RuntimeError("routine operation integrity failure")
        if rows and (rows[0]["account_ref"] != account or rows[0]["feature"] != "routine_review"):
            raise PermissionError("routine operation does not belong to current member")
        return rows[0] if rows else None

    @staticmethod
    def _record_ref(account: str, workflow: object) -> str:
        # Domain-separated server references, not a digest of sensitive intake.
        value = json.dumps([_config()["purpose"], account, workflow.operation_ref], separators=(",", ":"))
        return "sha256:" + hashlib.sha256(value.encode()).hexdigest()

    def _context(self, account: str, workflow: object, consent: str) -> dict:
        return {"purpose": _config()["purpose"], "version": _config()["version"],
                "account_ref": account, "operation_ref": workflow.operation_ref,
                "consent_ref": consent, "history_notice_version": self.history_notice_version}

    def complete(self, *, participant: object, sensitive_consent: object,
                 operation: object, result: object, observed_at: datetime) -> None:
        session, account = self._authorize(participant, sensitive_consent)
        workflow = require_server_quota_operation_context(operation)
        if (type(result) is not ServerRoutineResultContext
                or result.account_ref != account or result.operation_ref != workflow.operation_ref
                or workflow.feature != "routine_review"):
            raise ValueError("matching trusted routine worker result required")
        if (not isinstance(observed_at, datetime) or observed_at.tzinfo is None
                or observed_at.utcoffset() != timedelta(0)):
            raise ValueError("trusted UTC completion time required")
        tx = self.begin()
        try:
            self._complete_in_transaction(tx, session, account, workflow, result, observed_at)
            self.commit(tx)
        except Exception:
            self.rollback(tx)
            raise

    def _complete_in_transaction(self, tx, session, account, workflow, result, observed_at, *,
                                 delete_after=None, require_review_authority: Callable[[], None] | None = None):
        """Internal worker composition; the caller owns the outer transaction.

        Retains the same consent, worker evidence, reservation and ACK checks.
        This helper grants no transaction/account authority to HTTP callers.
        """
        # A loop composition carries additional trusted review conditions.
        # Keep them per call: binding a mutable repository-wide callback could
        # let another composition replace this worker's original authority.
        check_authority = require_review_authority if require_review_authority is not None else _config
        check_authority()
        _config()
        if (type(result) is not ServerRoutineResultContext
                or result.account_ref != account or result.operation_ref != workflow.operation_ref
                or workflow.feature != "routine_review"):
            raise ValueError("matching trusted routine worker result required")
        if (not isinstance(observed_at, datetime) or observed_at.tzinfo is None
                or observed_at.utcoffset() != timedelta(0)):
            raise ValueError("trusted UTC completion time required")
        if delete_after is not None and (
                not isinstance(delete_after, datetime) or delete_after.tzinfo is None
                or delete_after.utcoffset() != timedelta(0) or delete_after <= observed_at):
            raise ValueError("live UTC parent retention bound required")
        consent = self._lock_consent(tx, session, account)
        usage = self._operation(tx, workflow, account)
        if usage is None or usage["status"] != "reserved":
            raise ValueError("reserved routine required; terminal work must be read")
        created = datetime.fromisoformat(usage["created_at"])
        if observed_at < created:
            raise ValueError("routine completion predates reservation")
        check_authority()
        ciphertext, key = self.encrypt(result._encoded, self._context(account, workflow, consent))
        check_authority()
        if (not isinstance(ciphertext, bytes) or not 0 < len(ciphertext) <= _config()["max_ciphertext_bytes"]
                or not isinstance(key, str) or not key.strip()):
            raise ValueError("authenticated encryption must return protected bytes and key reference")
        # Recheck natural expiry after crypto work while locks retain binding.
        if self._lock_consent(tx, session, account) != consent:
            raise PermissionError("history consent changed during routine completion")
        check_authority()
        inserted = self.execute(
            """INSERT INTO care_sensitive.app_history_record(
               record_ref,account_ref,consent_ref,category,payload_ciphertext,
               encryption_key_ref,first_collected_at,delete_after,state)
               VALUES(:record_ref,:account_ref,:consent_ref,:category,:ciphertext,
                      :key,clock_timestamp(),CAST(:delete_after AS timestamptz),:state)""",
            {"record_ref": self._record_ref(account, workflow), "account_ref": account,
             "consent_ref": consent, "category": _config()["category"],
             "ciphertext": ciphertext, "key": key,
             "delete_after": delete_after.isoformat() if delete_after else None,
             "state": "PENDING_DELETE" if delete_after else "ACTIVE"}, transaction_id=tx,
        )
        if (type(inserted.get("numberOfRecordsUpdated")) is not int
                or inserted["numberOfRecordsUpdated"] != 1):
            raise RuntimeError("routine result insert acknowledgement invalid")
        check_authority()
        settled = self.execute(
            """UPDATE service.app_quota_usage SET status='completed',
               settled_at=CAST(:observed_at AS timestamptz)
               WHERE account_ref=:account_ref AND operation_ref=:operation_ref AND status='reserved'""",
            {"account_ref": account, "operation_ref": workflow.operation_ref,
             "observed_at": observed_at.isoformat()}, transaction_id=tx,
        )
        if (type(settled.get("numberOfRecordsUpdated")) is not int
                or settled["numberOfRecordsUpdated"] != 1):
            raise RuntimeError("routine completion acknowledgement invalid")
        check_authority()

    def read(self, *, participant: object, sensitive_consent: object, operation: object) -> dict | None:
        require_server_quota_operation_context(operation)
        value, _ = self._read(participant, sensitive_consent, operation)
        return value

    def _read_in_transaction(self, tx, session, account, workflow, expected_consent,
                             require_review_authority: Callable[[], None]):
        """Internal loop delivery read, including a live inherited expiry.

        Does not change the existing standalone latest-result HTTP contract.
        The caller must retain the loop parent/consent locks and recheck them
        before commit. A missing result is an integrity failure, not a recompute.
        """
        require_review_authority()
        consent = self._lock_consent(tx, session, account)
        if consent != expected_consent:
            raise PermissionError("routine result and loop consent differ")
        usage = self._operation(tx, workflow, account, writing=False)
        require_review_authority()
        rows = _rows(self.execute("""SELECT consent_ref,category,state,delete_after,
            first_collected_at,clock_timestamp() AS observed_at,
            encode(payload_ciphertext,'hex') AS ciphertext_hex,encryption_key_ref
            FROM care_sensitive.app_history_record
            WHERE record_ref=:record_ref AND account_ref=:account_ref FOR SHARE""",
            {"record_ref": self._record_ref(account, workflow), "account_ref": account},
            transaction_id=tx, formatted=True))
        require_review_authority()
        if len(rows) != 1 or usage is None or usage['status'] != 'completed':
            raise RuntimeError("atomic loop result is missing or incomplete")
        row = rows[0]
        now = datetime.fromisoformat(row['observed_at'])
        deadline = datetime.fromisoformat(row['delete_after']) if row['delete_after'] else None
        if (row['consent_ref'] != consent or row['category'] != _config()['category']
                or row['state'] != ('PENDING_DELETE' if deadline else 'ACTIVE')
                or datetime.fromisoformat(row['first_collected_at']) > now
                or (deadline is not None and deadline <= now)):
            raise PermissionError("live same-consent routine result required")
        ciphertext = bytes.fromhex(row['ciphertext_hex'])
        if not 0 < len(ciphertext) <= _config()['max_ciphertext_bytes']:
            raise ValueError("invalid protected routine result size")
        require_review_authority()
        plaintext = self.decrypt(ciphertext, row['encryption_key_ref'], self._context(account, workflow, consent))
        require_review_authority()
        if not isinstance(plaintext, bytes) or not 0 < len(plaintext) <= _config()['max_plaintext_bytes']:
            raise ValueError("invalid decrypted routine result size")
        envelope = json.loads(plaintext, object_pairs_hook=_unique_object)
        if (not isinstance(envelope, dict) or set(envelope) != {'version','operation_ref','result'}
                or envelope['version'] != _config()['version']
                or envelope['operation_ref'] != workflow.operation_ref):
            raise ValueError("routine delivery binding invalid")
        value = _result(envelope['result'])
        _encode(envelope)
        if self._lock_consent(tx, session, account) != consent:
            raise PermissionError("routine result consent changed")
        require_review_authority()
        return value

    def read_latest(self, *, participant: object, sensitive_consent: object,
                    before_release: Callable[[dict], None] | None = None) -> dict:
        """Server chooses one current member completion; no client identity input.

        A missing/ended latest delivery does not fall back to an older result.
        Reads never compute, reserve, refund, settle or extend retention.
        """
        value, completed_at = self._read(participant, sensitive_consent, None, before_release)
        return {"state": "available" if value is not None else "unavailable",
                "completed_at": completed_at if value is not None else None,
                "result": value}

    def _read(self, participant: object, sensitive_consent: object,
              operation: object | None, before_release: Callable[[dict], None] | None = None
              ) -> tuple[dict | None, str | None]:
        session, account = self._authorize(participant, sensitive_consent)
        workflow = require_server_quota_operation_context(operation) if operation is not None else None
        if workflow is not None and workflow.feature != "routine_review":
            raise ValueError("routine review operation required")
        completed_at = None
        tx = self.begin()
        try:
            # A read-only caller needs no UPDATE permission for quota row locks.
            # The snapshot sees atomic completion+record together while consent
            # locks retain withdrawal/account boundaries during decryption.
            self.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ", transaction_id=tx)
            consent = self._lock_consent(tx, session, account)
            if workflow is None:
                latest_usage = _rows(self.execute(
                    """SELECT operation_ref,created_at,settled_at,clock_timestamp() AS observed_at
                       FROM service.app_quota_usage WHERE account_ref=:account_ref
                       AND feature='routine_review' AND status='completed'
                       ORDER BY settled_at DESC NULLS LAST,operation_ref DESC LIMIT 1""",
                    {"account_ref": account}, transaction_id=tx, formatted=True,
                ))
                if len(latest_usage) > 1:
                    raise RuntimeError("latest routine operation integrity failure")
                if latest_usage:
                    item = latest_usage[0]
                    ended = datetime.fromisoformat(item["settled_at"])
                    created = datetime.fromisoformat(item["created_at"])
                    observed = datetime.fromisoformat(item["observed_at"])
                    if ended.tzinfo is None or not created <= ended <= observed:
                        raise ValueError("invalid routine completion time")
                    completed_at = ended.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                    workflow = _issue_server_quota_operation_context(item["operation_ref"], "routine_review")
            usage = self._operation(tx, workflow, account, writing=False) if workflow is not None else None
            rows = _rows(self.execute(
                """SELECT consent_ref,category,state,delete_after,
                   encode(payload_ciphertext,'hex') AS ciphertext_hex,encryption_key_ref
                   FROM care_sensitive.app_history_record
                   WHERE record_ref=:record_ref AND account_ref=:account_ref""",
                {"record_ref": self._record_ref(account, workflow), "account_ref": account},
                transaction_id=tx, formatted=True,
            )) if workflow is not None else []
            if len(rows) > 1 or (rows and (usage is None or usage["status"] != "completed")):
                raise RuntimeError("routine delivery integrity failure")
            value = None
            if rows:
                row = rows[0]
                # A new opt-in never restores a result from an ended consent.
                if (row["consent_ref"] == consent and row["state"] == "ACTIVE"
                        and row["delete_after"] is None and row["category"] == _config()["category"]):
                    ciphertext = bytes.fromhex(row["ciphertext_hex"])
                    if not 0 < len(ciphertext) <= _config()["max_ciphertext_bytes"]:
                        raise ValueError("invalid protected routine result size")
                    plaintext = self.decrypt(ciphertext, row["encryption_key_ref"], self._context(account, workflow, consent))
                    if not isinstance(plaintext, bytes) or not 0 < len(plaintext) <= _config()["max_plaintext_bytes"]:
                        raise ValueError("invalid decrypted routine result size")
                    envelope = json.loads(plaintext, object_pairs_hook=_unique_object)
                    if (not isinstance(envelope, dict) or set(envelope) != {"version", "operation_ref", "result"}
                            or envelope["version"] != _config()["version"]
                            or envelope["operation_ref"] != workflow.operation_ref):
                        raise ValueError("routine delivery binding invalid")
                    value = _result(envelope["result"])
                    _encode(envelope)  # Reject non-finite data from a damaged adapter.
            self._lock_consent(tx, session, account)
            self.commit(tx)
        except Exception:
            self.rollback(tx)
            raise
        if before_release is not None:
            before_release({"state": "available" if value is not None else "unavailable",
                            "completed_at": completed_at if value is not None else None, "result": value})
        latest_session, latest_account = self._authorize(participant, sensitive_consent)
        if latest_account != account or latest_session.participant_id != session.participant_id:
            raise PermissionError("member binding changed during routine read")
        latest = _rows(self.execute(
            """SELECT consent_ref FROM service.app_history_consent
               WHERE account_ref=:account_ref AND status='ACTIVE' AND policy=:policy
                 AND notice_version=:notice AND granted_at<=clock_timestamp()""",
            {"account_ref": account, "policy": load("app_sensitive_retention")["launch_policy"],
             "notice": self.history_notice_version}, formatted=True,
        ))
        if len(latest) != 1 or latest[0]["consent_ref"] != consent:
            raise PermissionError("history consent changed during routine read")
        return value, completed_at
