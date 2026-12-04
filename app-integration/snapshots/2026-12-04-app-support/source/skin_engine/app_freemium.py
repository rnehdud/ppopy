"""Freemium access and durable quota contract; local integration tests only.

Callers are trusted server adapters, never client requests. A future adapter must
bind account_ref and the verified store record to the authenticated account.
This module grants no public access and performs no provider or payment calls.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

from .app_quota_worker_outcome import require_server_quota_outcome_context
from .config_loader import load
from .subscription_entitlement import evaluate_verified_entitlement


_REF = re.compile(r"sha256:[0-9a-f]{64}\Z")


def _policy() -> dict:
    config = load("app_freemium")
    if any(config[k] is not False for k in ("runtime_enabled", "public_enabled", "real_charge_enabled")):
        raise ValueError("freemium runtime requires a separately verified server integration")
    if "allocation_identity_version" in config:
        previous = config.get("compatible_free_allocation_limits")
        if (not isinstance(config["allocation_identity_version"], str)
                or not config["allocation_identity_version"]
                or not isinstance(previous, dict)
                or set(previous) != {"ai_product_lookup", "routine_review"}
                or any(type(previous[key]) is not int or previous[key] <= 0
                       or type(config["plans"]["free"][key]) is not int
                       or config["plans"]["free"][key] < previous[key] for key in previous)):
            raise ValueError("invalid quota limit increase compatibility")
    return config


def _utc(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() != timedelta(0):
        raise ValueError("server time must be timezone-aware UTC")
    return now.astimezone(timezone.utc)


def usage_period(now: datetime) -> str:
    return _utc(now).astimezone(ZoneInfo(_policy()["timezone"])).strftime("%Y-%m")


def evaluate_feature(feature: str, *, subscription: dict | None, now: datetime) -> dict:
    """Project a feature using a trusted normalized sandbox entitlement.

    None means no subscription. Invalid/unverified records never grant Plus,
    but cannot remove baseline safety, deletion, or existing-result access.
    """
    config = _policy()
    _utc(now)
    if feature not in config["features"]:
        raise ValueError("unknown freemium feature")
    plan = "free"
    verification = "no_subscription"
    if subscription is not None:
        try:
            access = evaluate_verified_entitlement(subscription, now=now)
            if (access["access_granted"] and subscription.get("is_trial") is True
                    and config["introductory_trial"] is False):
                verification = "trial_not_approved"
            else:
                plan = "plus" if access["access_granted"] else "free"
                verification = access["reason_code"]
        except (ValueError, TypeError, KeyError):
            verification = "verification_required"
    mode = config["features"][feature]["access"]
    return {
        "policy_version": config["version"], "feature": feature, "plan": plan,
        "allowed": mode != "plus" or plan == "plus",
        "limit": config["plans"][plan][feature] if mode == "metered" else None,
        "period": ("paid:" + subscription["store"] + ":" + subscription["store_transaction_ref"]
                   if plan == "plus" else usage_period(now)), "verification": verification,
        "runtime_enabled": False,
    }


class FreemiumQuotaStore:
    """Explicitly initialized SQLite proof of the future transactional ledger.

    Pending reservations occupy quota until the server reconciles them. No
    timeout blindly releases a possibly running request. Failed/cancelled work
    releases user quota, while actual provider cost stays in its own ledger.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def initialize(self) -> None:
        _policy()
        with closing(self._connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS freemium_usage (
                account_ref TEXT NOT NULL,
                operation_ref TEXT NOT NULL,
                feature TEXT NOT NULL,
                period TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('reserved','completed','failed','cancelled','cached')),
                created_at TEXT NOT NULL,
                PRIMARY KEY(account_ref, operation_ref)
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS freemium_usage_period ON freemium_usage(account_ref, period, feature, status)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS freemium_usage_operation ON freemium_usage(operation_ref)")
            conn.execute("CREATE TABLE IF NOT EXISTS freemium_paid_owner (period TEXT PRIMARY KEY, account_ref TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _refs(account_ref: str, operation_ref: str) -> None:
        if any(not isinstance(ref, str) or not _REF.fullmatch(ref) for ref in (account_ref, operation_ref)):
            raise ValueError("server-bound opaque digest references required")

    def reserve(self, *, account_ref: str, operation_ref: str, feature: str,
                subscription: dict | None, now: datetime) -> dict:
        self._refs(account_ref, operation_ref)
        decision = evaluate_feature(feature, subscription=subscription, now=now)
        unlimited = decision["plan"] == "plus" and feature == "routine_review"
        if decision["limit"] is None and not unlimited:
            raise ValueError("only metered workflows use the quota ledger")
        if decision["plan"] == "plus" and subscription["is_trial"]:
            raise ValueError("trial has no approved paid allocation")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if decision["plan"] == "plus":
                    # The server adapter must normalize restore/grace to the
                    # original paid transaction, never notification IDs.
                    conn.execute("INSERT OR IGNORE INTO freemium_paid_owner VALUES (?,?)", (decision["period"], account_ref))
                    owner = conn.execute("SELECT account_ref FROM freemium_paid_owner WHERE period=?", (decision["period"],)).fetchone()[0]
                    if owner != account_ref:
                        raise ValueError("paid transaction bound to another account")
                existing = conn.execute(
                    "SELECT account_ref, feature, status, period FROM freemium_usage WHERE operation_ref=?",
                    (operation_ref,),
                ).fetchone()
                if existing is not None and existing["account_ref"] != account_ref:
                    raise ValueError("operation reference already bound to another account")
                if existing is not None and existing["feature"] != feature:
                    raise ValueError("operation reference already bound to another workflow")
                used = conn.execute(
                    "SELECT COUNT(*) FROM freemium_usage WHERE account_ref=? AND period=? AND feature=? AND status IN ('reserved','completed')",
                    (account_ref, decision["period"], feature),
                ).fetchone()[0]
                result = {**decision, "allowed": False, "used": used, "remaining": None if unlimited else max(0, decision["limit"] - used), "dispatch": False}
                pending = conn.execute("SELECT COUNT(*) FROM freemium_usage WHERE account_ref=? AND feature=? AND status='reserved'", (account_ref, feature)).fetchone()[0]
                if existing is not None:
                    result.update(status=existing["status"], reason="existing_operation", operation_period=existing["period"])
                elif unlimited and pending >= _policy()["workflow"]["unlimited_review_max_concurrent"]:
                    result.update(status="in_progress", reason="review_already_running")
                elif not unlimited and used >= decision["limit"]:
                    result.update(status="limit_reached", reason="monthly_limit")
                else:
                    conn.execute(
                        "INSERT INTO freemium_usage VALUES (?,?,?,?,?,'reserved',?)",
                        (account_ref, operation_ref, feature, decision["period"], decision["policy_version"], _utc(now).isoformat()),
                    )
                    result.update(status="reserved", reason="reserved", allowed=True, dispatch=True, used=used + 1, remaining=None if unlimited else decision["limit"] - used - 1)
                conn.commit()
                return result
            except Exception:
                conn.rollback()
                raise

    def settle(self, *, assertion: object) -> dict:
        """Settle an exact server-worker assertion without an account claim.

        Product lookup completes once a useful product candidate exists. An
        ingredient substep can resume within the same operation without a
        second unit. Cancellation is settled after downstream work stops.
        """
        verified = require_server_quota_outcome_context(assertion)
        operation_ref = verified.operation_ref
        outcome = verified.outcome
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT account_ref,status,created_at FROM freemium_usage WHERE operation_ref=?",
                    (operation_ref,),
                ).fetchone()
                if row is None:
                    raise ValueError("reservation missing")
                created_at = datetime.fromisoformat(row["created_at"])
                if verified.observed_at < _utc(created_at):
                    raise ValueError("quota outcome predates reservation")
                if row["status"] not in {"reserved", outcome}:
                    raise ValueError("terminal outcome cannot be overwritten")
                changed = row["status"] == "reserved"
                conn.execute(
                    "UPDATE freemium_usage SET status=? WHERE operation_ref=?",
                    (outcome, operation_ref),
                )
                conn.commit()
                return {"status": outcome, "changed": changed}
            except Exception:
                conn.rollback()
                raise
