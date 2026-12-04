"""TEST-only scheduled retention worker; it has no HTTP route or public mode."""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Mapping


def _runtime():
    from tools import p3_a04_runtime
    return p3_a04_runtime


def _returned_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Require an explicit DB JSON result; missing data is not zero deletion."""
    encoded=result.get("formattedRecords")
    if not isinstance(encoded,str) or not encoded:
        raise RuntimeError("retention DB result was not confirmed")
    try:
        rows=json.loads(encoded)
    except (ValueError,TypeError) as error:
        raise RuntimeError("retention DB result was not confirmed") from error
    if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
        raise RuntimeError("retention DB result was not confirmed")
    return rows


def _confirmed_delete(result, *, field, expected, fields):
    rows=_returned_rows(result)
    if len(rows)>1 or (rows and (set(rows[0])!=set(fields) or rows[0].get(field)!=expected)):
        raise RuntimeError("retention deletion identity was not confirmed")
    return rows[0] if rows else None


def _confirmed_write(result):
    count=result.get("numberOfRecordsUpdated")
    if type(count) is not int or count!=1:
        raise RuntimeError("retention evidence write was not confirmed")


def _confirmed_history_delete_evidence(row: Mapping[str, Any]) -> tuple[str, str]:
    """Do not turn malformed DELETE RETURNING metadata into a tombstone."""
    from skin_engine.config_loader import load
    requested=row.get("requested_at")
    reason=row.get("reason_code")
    if not isinstance(requested,str) or not isinstance(reason,str):
        raise RuntimeError("history deletion evidence was not confirmed")
    try:
        parsed=datetime.fromisoformat(requested.replace("Z","+00:00"))
    except ValueError as error:
        raise RuntimeError("history deletion evidence was not confirmed") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RuntimeError("history deletion evidence was not confirmed")
    allowed={"legacy_expiry",*load("app_sensitive_retention")["service_history_end_events"]}
    if reason not in allowed:
        raise RuntimeError("history deletion evidence was not confirmed")
    return requested,reason


def _backup_days(*, history=False):
    from skin_engine.config_loader import load
    value=(load("app_sensitive_retention")["backup_retention_days"] if history else
           load("soft_launch_policy")["retention"]["automatic_backup_retention_days"])
    if type(value) is not int or value<=0:
        raise RuntimeError("retention backup policy unavailable")
    return value


def purge_expired_sessions(*, limit: int = 100, _runtime_adapter=None) -> dict[str, int | bool]:
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("retention purge limit must be between 1 and 500")
    if os.environ.get("SKINANALYSIS_ENVIRONMENT") != "test" or os.environ.get("PUBLIC_PILOT_ENABLED") != "false":
        raise RuntimeError("retention worker is TEST-only and public-disabled")

    runtime = _runtime() if _runtime_adapter is None else _runtime_adapter
    backup_days=_backup_days()
    transaction_id = runtime._transaction()
    deleted_count=0
    commit_started=False
    try:
        rows = _returned_rows(runtime._execute(
            """SELECT participant_id::text AS participant_id
               FROM service.participant_session
               WHERE expires_at<=now()
               ORDER BY expires_at, participant_id
               LIMIT :limit""",
            {"limit": limit}, transaction_id=transaction_id, formatted=True,
        ))
        for row in rows:
            participant_id = str(row["participant_id"])
            deleted=_confirmed_delete(runtime._execute(
                """DELETE FROM service.participant_session
                   WHERE participant_id=CAST(:participant_id AS uuid) AND expires_at<=now()
                   RETURNING participant_id::text AS participant_id""",
                {"participant_id":participant_id},transaction_id=transaction_id,formatted=True,
            ),field="participant_id",expected=participant_id,fields=("participant_id",))
            if deleted is None:
                continue
            subject_ref = runtime._subject_ref(participant_id)
            runtime._append_audit(
                action="retention_expired_records_deleted",
                zone="all_subject_stores",
                participant_id=participant_id,
                transaction_id=transaction_id,
            )
            _confirmed_write(runtime._execute(
                """INSERT INTO audit.deletion_tombstone
                   (subject_ref, requested_at, operational_deleted_at, backup_expires_at, reason_code)
                   VALUES (:subject_ref, now(), now(), now() + CAST(:backup_days AS integer)*interval '1 day', 'retention_expiry')
                   ON CONFLICT (subject_ref) DO UPDATE SET
                       operational_deleted_at=LEAST(audit.deletion_tombstone.operational_deleted_at, EXCLUDED.operational_deleted_at),
                       backup_expires_at=LEAST(audit.deletion_tombstone.backup_expires_at, EXCLUDED.backup_expires_at)""",
                {"subject_ref": subject_ref,"backup_days":backup_days}, transaction_id=transaction_id,
            ))
            deleted_count+=1
        commit_started=True
        runtime._commit(transaction_id)
    except Exception:
        if not commit_started:
            runtime._rollback(transaction_id)
        raise
    return {"deleted_sessions": deleted_count, "more_may_remain": len(rows) == limit}


def _guard_app_history_worker(*, restore_rehearsal: bool = False) -> None:
    if os.environ.get("SKINANALYSIS_ENVIRONMENT") != "test" or os.environ.get("PUBLIC_PILOT_ENABLED") != "false":
        raise RuntimeError("app history retention worker is TEST-only and public-disabled")
    if restore_rehearsal and os.environ.get("RESTORE_REHEARSAL_ISOLATED") != "true":
        raise RuntimeError("restore re-purge requires an isolated TEST restore target")


def purge_due_app_history_records(*, limit: int = 100, _runtime_adapter=None) -> dict[str, int | bool]:
    """Delete due encrypted service-history rows and leave payload-free tombstones.

    The deployed schedule must keep reserved concurrency at one. Deletion is
    idempotent inside one transaction without requiring broad table UPDATE
    privilege. Account, consent and end-event ledgers remain for lifecycle
    evidence; only the encrypted record is removed here.
    """
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("app history purge limit must be between 1 and 500")
    _guard_app_history_worker()
    runtime = _runtime() if _runtime_adapter is None else _runtime_adapter
    backup_days=_backup_days(history=True)
    transaction_id = runtime._transaction()
    deleted_count=0
    commit_started=False
    try:
        rows = _returned_rows(runtime._execute(
            """SELECT r.record_ref
               FROM care_sensitive.app_history_record r
               JOIN service.app_history_consent c
                 ON c.account_ref=r.account_ref AND c.consent_ref=r.consent_ref
               WHERE r.state='PENDING_DELETE' AND r.delete_after<=now()
               ORDER BY r.delete_after, r.record_ref
               LIMIT :limit""",
            {"limit": limit}, transaction_id=transaction_id, formatted=True,
        ))
        for row in rows:
            record_ref=str(row["record_ref"])
            deleted=_confirmed_delete(runtime._execute(
                """DELETE FROM care_sensitive.app_history_record r
                   USING service.app_history_consent c
                   WHERE r.record_ref=:record_ref AND r.state='PENDING_DELETE' AND r.delete_after<=now()
                     AND c.account_ref=r.account_ref AND c.consent_ref=r.consent_ref
                   RETURNING r.record_ref,
                     to_char(r.delete_after AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS requested_at,
                     COALESCE(c.end_reason,'legacy_expiry') AS reason_code""",
                {"record_ref":record_ref},transaction_id=transaction_id,formatted=True,
            ),field="record_ref",expected=record_ref,fields=("record_ref","requested_at","reason_code"))
            if deleted is None:
                continue
            requested_at,reason_code=_confirmed_history_delete_evidence(deleted)
            _confirmed_write(runtime._execute(
                """INSERT INTO audit.deletion_tombstone
                   (subject_ref, requested_at, operational_deleted_at, backup_expires_at, reason_code)
                   VALUES (:record_ref, CAST(:requested_at AS timestamptz), now(),
                           now() + CAST(:backup_days AS integer)*interval '1 day', :reason_code)
                   ON CONFLICT (subject_ref) DO UPDATE SET
                       requested_at=LEAST(audit.deletion_tombstone.requested_at, EXCLUDED.requested_at),
                       operational_deleted_at=LEAST(audit.deletion_tombstone.operational_deleted_at, EXCLUDED.operational_deleted_at)""",
                {
                    "record_ref": record_ref,
                    "requested_at": requested_at,
                    "reason_code": reason_code,
                    "backup_days":backup_days,
                },
                transaction_id=transaction_id,
            ))
            deleted_count+=1
        commit_started=True
        runtime._commit(transaction_id)
    except Exception:
        if not commit_started:
            runtime._rollback(transaction_id)
        raise
    return {"deleted_history_records": deleted_count, "more_may_remain": len(rows) == limit}


def reapply_app_history_deletions_after_restore(*, limit: int = 100) -> dict[str, int | bool]:
    """Re-delete records resurrected in an isolated point-in-time restore.

    This path is deliberately unavailable to the normal TEST runtime.  It uses
    the restored payload-free tombstone as the allowlist and never extends the
    original seven-day backup deadline.
    """
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("app history restore re-purge limit must be between 1 and 500")
    _guard_app_history_worker(restore_rehearsal=True)
    runtime = _runtime()
    transaction_id = runtime._transaction()
    deleted_count=0
    commit_started=False
    try:
        rows = _returned_rows(runtime._execute(
            """SELECT r.record_ref
               FROM care_sensitive.app_history_record r
               JOIN audit.deletion_tombstone t ON t.subject_ref=r.record_ref
               ORDER BY r.record_ref
               LIMIT :limit""",
            {"limit": limit}, transaction_id=transaction_id, formatted=True,
        ))
        for row in rows:
            record_ref=str(row["record_ref"])
            deleted=_confirmed_delete(runtime._execute(
                """DELETE FROM care_sensitive.app_history_record r
                   USING audit.deletion_tombstone t
                   WHERE r.record_ref=:record_ref AND t.subject_ref=r.record_ref
                   RETURNING r.record_ref""",
                {"record_ref":record_ref},transaction_id=transaction_id,formatted=True,
            ),field="record_ref",expected=record_ref,fields=("record_ref",))
            if deleted is None:
                continue
            _confirmed_write(runtime._execute(
                """UPDATE audit.deletion_tombstone
                   SET reapplied_after_restore_at=COALESCE(reapplied_after_restore_at, now())
                   WHERE subject_ref=:record_ref""",
                {"record_ref": str(row["record_ref"])}, transaction_id=transaction_id,
            ))
            deleted_count+=1
        commit_started=True
        runtime._commit(transaction_id)
    except Exception:
        if not commit_started:
            runtime._rollback(transaction_id)
        raise
    return {"repurged_history_records": deleted_count, "more_may_remain": len(rows) == limit}


def app_history_handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    if set(event) != {"source"}:
        raise ValueError("invalid app history retention worker event")
    if event.get("source") == "scheduled_app_history_retention":
        return purge_due_app_history_records()
    if event.get("source") == "isolated_restore_repurge":
        return reapply_app_history_deletions_after_restore()
    raise ValueError("invalid app history retention worker event")


def purge_expired_app_auth_issue_buckets() -> dict[str, int | bool]:
    """Bounded TEST-only cleanup of HMAC-only unauthenticated issue counters."""
    if os.environ.get("SKINANALYSIS_ENVIRONMENT") != "test" or os.environ.get("PUBLIC_PILOT_ENABLED") != "false":
        raise RuntimeError("app auth issue retention worker is TEST-only and public-disabled")
    result = _runtime()._execute(
        """WITH expired AS (
               SELECT ctid FROM service.app_protection_issue_bucket
               WHERE expires_at < now() ORDER BY expires_at LIMIT 1000
           )
           DELETE FROM service.app_protection_issue_bucket AS bucket
           USING expired WHERE bucket.ctid = expired.ctid""",
    )
    count = result.get("numberOfRecordsUpdated")
    if type(count) is not int or count < 0:
        raise RuntimeError("app auth issue cleanup was not confirmed")
    return {"deleted_buckets": count, "more_may_remain": count == 1000}


def app_auth_issue_retention_handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    if set(event) != {"source"} or event.get("source") != "scheduled_app_auth_issue_retention":
        raise ValueError("invalid app auth issue retention worker event")
    return purge_expired_app_auth_issue_buckets()


def purge_expired_email_otp_state() -> dict[str, int | bool]:
    """Bounded TEST-only cleanup for digested OTP challenges and send counters."""
    if os.environ.get("SKINANALYSIS_ENVIRONMENT") != "test" or os.environ.get("PUBLIC_PILOT_ENABLED") != "false":
        raise RuntimeError("email OTP retention worker is TEST-only and public-disabled")
    runtime = _runtime()
    transaction_id = runtime._transaction()
    try:
        counts = []
        for table in ("app_email_login_challenge", "app_email_otp_send_bucket"):
            result = runtime._execute(
                f"""WITH expired AS (
                       SELECT ctid FROM service.{table}
                       WHERE expires_at<now() ORDER BY expires_at LIMIT 1000
                   )
                   DELETE FROM service.{table} AS item
                   USING expired WHERE item.ctid=expired.ctid""",
                transaction_id=transaction_id,
            )
            count = result.get("numberOfRecordsUpdated")
            if type(count) is not int or count < 0:
                raise RuntimeError("email OTP cleanup was not confirmed")
            counts.append(count)
        runtime._commit(transaction_id)
    except Exception:
        runtime._rollback(transaction_id)
        raise
    return {
        "deleted_challenges": counts[0], "deleted_send_buckets": counts[1],
        "more_may_remain": any(count == 1000 for count in counts),
    }


def email_otp_retention_handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    if set(event) != {"source"} or event.get("source") != "scheduled_email_otp_retention":
        raise ValueError("invalid email OTP retention worker event")
    return purge_expired_email_otp_state()


def handler(event: Mapping[str, Any], _context: Any) -> dict[str, int | bool]:
    if set(event) != {"source"} or event.get("source") != "scheduled_retention":
        raise ValueError("invalid retention worker event")
    return purge_expired_sessions()
