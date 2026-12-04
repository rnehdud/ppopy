"""Durable local proof for the approved service-history retention lifecycle.

This module stores metadata only. It does not contain care payloads, grant
consent, or enable the launch runtime. A future server adapter must bind every
operation to an authenticated account and a versioned consent record.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3

from .app_sensitive_retention import plan_sensitive_expiry
from .config_loader import load


_REF = re.compile(r"sha256:[0-9a-f]{64}\Z")


def _ref(value: str, field: str) -> str:
    if not isinstance(value, str) or not _REF.fullmatch(value):
        raise ValueError(f"{field} must be an opaque sha256 reference")
    return value


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("timestamps must be timezone-aware UTC")
    return value.astimezone(timezone.utc)


def _text(value: datetime) -> str:
    return _utc(value).isoformat()


def _parsed(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class AppHistoryStore:
    """Transactional consent/end/deletion metadata contract for local tests."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def initialize(self) -> None:
        config = load("app_sensitive_retention")
        if config["runtime_enabled"] is not False:
            raise ValueError("history proof cannot initialize an enabled runtime")
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("""CREATE TABLE IF NOT EXISTS history_consent(
                account_ref TEXT NOT NULL,
                consent_ref TEXT NOT NULL,
                policy TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('ACTIVE','ENDED')),
                granted_at TEXT NOT NULL,
                ended_at TEXT,
                end_reason TEXT,
                PRIMARY KEY(account_ref, consent_ref),
                CHECK((status='ACTIVE' AND ended_at IS NULL AND end_reason IS NULL)
                    OR (status='ENDED' AND ended_at IS NOT NULL AND end_reason IS NOT NULL))
            )""")
            conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_active_history_consent
                ON history_consent(account_ref) WHERE status='ACTIVE'""")
            conn.execute("""CREATE TABLE IF NOT EXISTS history_record(
                record_ref TEXT PRIMARY KEY,
                account_ref TEXT NOT NULL,
                consent_ref TEXT NOT NULL,
                category TEXT NOT NULL,
                first_collected_at TEXT NOT NULL,
                delete_after TEXT,
                state TEXT NOT NULL CHECK(state IN ('ACTIVE','PENDING_DELETE')),
                FOREIGN KEY(account_ref,consent_ref) REFERENCES history_consent(account_ref,consent_ref)
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS history_end_event(
                event_ref TEXT PRIMARY KEY,
                account_ref TEXT NOT NULL,
                consent_ref TEXT NOT NULL,
                reason TEXT NOT NULL,
                occurred_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS history_deletion_tombstone(
                record_ref TEXT PRIMARY KEY,
                deleted_at TEXT NOT NULL,
                backup_expires_at TEXT NOT NULL,
                reason TEXT NOT NULL
            )""")

    def grant(self, *, account_ref: str, consent_ref: str, policy: str,
              granted_at: datetime) -> None:
        _ref(account_ref, "account_ref")
        _ref(consent_ref, "consent_ref")
        config = load("app_sensitive_retention")
        if policy != config["launch_policy"] or policy != "launch_sensitive_service_v2":
            raise ValueError("only the approved launch history policy can be newly granted")
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(
                "INSERT INTO history_consent VALUES(?,?,?,'ACTIVE',?,NULL,NULL)",
                (account_ref, consent_ref, policy, _text(granted_at)),
            )

    def add_record(self, *, record_ref: str, account_ref: str, consent_ref: str,
                   category: str, first_collected_at: datetime,
                   existing_expires_at: datetime | None = None) -> dict:
        for field, value in (("record_ref", record_ref), ("account_ref", account_ref), ("consent_ref", consent_ref)):
            _ref(value, field)
        if category not in load("app_sensitive_retention")["categories"]:
            raise ValueError("unsupported history category")
        collected = _utc(first_collected_at)
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                consent = conn.execute(
                    "SELECT policy,status,granted_at FROM history_consent WHERE account_ref=? AND consent_ref=?",
                    (account_ref, consent_ref),
                ).fetchone()
                if consent is None or consent["status"] != "ACTIVE":
                    raise ValueError("active record-scoped consent required")
                expiry = plan_sensitive_expiry(
                    category=category,
                    first_collected_at=collected,
                    consent_policy=consent["policy"],
                    consent_granted_at=_parsed(consent["granted_at"]),
                    existing_expires_at=existing_expires_at,
                )
                # Any inherited deadline is already scheduled and must never be
                # presented as an indefinitely active launch-policy record.
                state = "PENDING_DELETE" if expiry else "ACTIVE"
                conn.execute(
                    "INSERT INTO history_record VALUES(?,?,?,?,?,?,?)",
                    (record_ref, account_ref, consent_ref, category, _text(collected),
                     _text(expiry) if expiry else None,
                     state),
                )
                conn.commit()
                return {"record_ref": record_ref, "delete_after": expiry, "state": state}
            except Exception:
                conn.rollback()
                raise

    def end(self, *, event_ref: str, account_ref: str, consent_ref: str,
            reason: str, occurred_at: datetime) -> dict:
        for field, value in (("event_ref", event_ref), ("account_ref", account_ref), ("consent_ref", consent_ref)):
            _ref(value, field)
        config = load("app_sensitive_retention")
        if reason == "paid_subscription_end":
            return {"ended": False, "records_scheduled": 0, "reason": "subscription_is_not_service_end"}
        if reason not in config["service_history_end_events"]:
            raise ValueError("unsupported service-history end reason")
        ended_at = _utc(occurred_at)
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior_event = conn.execute("SELECT occurred_at FROM history_end_event WHERE event_ref=?", (event_ref,)).fetchone()
                if prior_event is not None:
                    conn.commit()
                    return {"ended": False, "records_scheduled": 0, "reason": "duplicate_event"}
                consent = conn.execute(
                    "SELECT status,ended_at FROM history_consent WHERE account_ref=? AND consent_ref=?",
                    (account_ref, consent_ref),
                ).fetchone()
                if consent is None:
                    raise ValueError("consent record missing")
                if consent["status"] == "ENDED":
                    raise ValueError("ended consent cannot be extended or replaced")
                conn.execute(
                    "INSERT INTO history_end_event VALUES(?,?,?,?,?)",
                    (event_ref, account_ref, consent_ref, reason, _text(ended_at)),
                )
                conn.execute(
                    "UPDATE history_consent SET status='ENDED',ended_at=?,end_reason=? WHERE account_ref=? AND consent_ref=?",
                    (_text(ended_at), reason, account_ref, consent_ref),
                )
                rows = conn.execute(
                    "SELECT record_ref,delete_after FROM history_record WHERE account_ref=? AND consent_ref=?",
                    (account_ref, consent_ref),
                ).fetchall()
                for row in rows:
                    existing = _parsed(row["delete_after"])
                    deadline = min(existing, ended_at) if existing else ended_at
                    conn.execute(
                        "UPDATE history_record SET delete_after=?,state='PENDING_DELETE' WHERE record_ref=?",
                        (_text(deadline), row["record_ref"]),
                    )
                conn.commit()
                return {"ended": True, "records_scheduled": len(rows), "reason": reason}
            except Exception:
                conn.rollback()
                raise

    def purge_due(self, *, now: datetime, limit: int = 100) -> dict:
        current = _utc(now)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("purge limit must be between 1 and 500")
        backup_days = load("app_sensitive_retention")["backup_retention_days"]
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    """SELECT r.record_ref,COALESCE(c.end_reason,'legacy_expiry') AS deletion_reason
                       FROM history_record r
                       JOIN history_consent c
                         ON c.account_ref=r.account_ref AND c.consent_ref=r.consent_ref
                       WHERE r.delete_after IS NOT NULL AND r.delete_after<=?
                       ORDER BY r.delete_after,r.record_ref LIMIT ?""",
                    (_text(current), limit),
                ).fetchall()
                for row in rows:
                    conn.execute(
                        "INSERT OR IGNORE INTO history_deletion_tombstone VALUES(?,?,?,?)",
                        (row["record_ref"], _text(current), _text(current + timedelta(days=backup_days)),
                         row["deletion_reason"]),
                    )
                    conn.execute("DELETE FROM history_record WHERE record_ref=?", (row["record_ref"],))
                conn.commit()
                return {"deleted_records": len(rows), "more_may_remain": len(rows) == limit}
            except Exception:
                conn.rollback()
                raise

    def snapshot(self, *, record_ref: str) -> dict | None:
        _ref(record_ref, "record_ref")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT category,delete_after,state FROM history_record WHERE record_ref=?",
                (record_ref,),
            ).fetchone()
            return dict(row) if row else None

    def tombstone(self, *, record_ref: str) -> dict | None:
        _ref(record_ref, "record_ref")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT deleted_at,backup_expires_at,reason FROM history_deletion_tombstone WHERE record_ref=?",
                (record_ref,),
            ).fetchone()
            return dict(row) if row else None
