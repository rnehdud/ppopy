"""Account-bound subscription status projection for the disabled app runtime.

The projection only reads the current authenticated account and already
persisted, server-verified subscription heads.  It does not accept a client
subscription reference and cannot buy, restore, verify, or activate billing.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Callable

from .app_account_access import AccountAccessService
from .app_account_postgres import PostgresAccountRepository
from .app_freemium import evaluate_feature
from .app_participant_context import require_server_participant_context
from .subscription_entitlement import evaluate_verified_entitlement, validate_subscription_record


def _rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    raw = result.get("formattedRecords")
    rows = json.loads(raw) if raw else []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise RuntimeError("subscription status result integrity failure")
    for row in rows:
        if isinstance(row.get("entitlement"), str):
            try:
                row["entitlement"] = json.loads(row["entitlement"])
            except json.JSONDecodeError as exc:
                raise RuntimeError("subscription status result integrity failure") from exc
    return rows


def _server_now() -> datetime:
    return datetime.now(timezone.utc)


class PostgresSubscriptionStatusRepository:
    """Read a minimal account-bound display state without payment metadata."""

    def __init__(
        self,
        execute: Callable[..., dict[str, Any]],
        accounts: PostgresAccountRepository,
        access: AccountAccessService,
        *,
        clock: Callable[[], datetime] = _server_now,
    ) -> None:
        self.execute = execute
        self.accounts = accounts
        self.access = access
        self.clock = clock

    def read(
        self, *, participant: object,
        before_projection: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        if before_projection is not None and not callable(before_projection):
            raise TypeError("subscription projection guard must be callable")
        session = require_server_participant_context(participant)
        account_ref = self._current_account(session)
        rows = self._heads(account_ref)
        # Authenticate again after the read, then evaluate the current deadline
        # and recheck the original account. A typed session alone cannot attest
        # to notices or binding changes made during the verifier callback.
        if before_projection is not None:
            before_projection()
        self._require_same_account(session, account_ref)
        if self._heads(account_ref) != rows:
            # A newly bound, renewed or revoked stream cannot leave an old
            # ACTIVE/FREE display behind the final session verification. This
            # is a bounded readback, not store verification or a delivery lock.
            raise RuntimeError("subscription display changed during read")
        if not rows:
            # The server has authenticated an active member but has no bound
            # store stream. This describes the plan display only; it grants no
            # feature access and exposes neither account nor payment metadata.
            self._require_same_account(session, account_ref)
            return {"server_verified": True, "state": "FREE"}

        records: list[dict[str, object]] = []
        for row in rows:
            if set(row) != {"effective_at", "entitlement"}:
                raise RuntimeError("subscription status result integrity failure")
            records.append(validate_subscription_record(row["entitlement"]))

        now = self.clock()
        active = [
            record for record in records
            if evaluate_feature("ai_product_lookup", subscription=record, now=now)["plan"] == "plus"
        ]
        if len(active) > 1:
            raise ValueError("multiple active paid subscriptions require reconciliation")
        selected = active[0] if active else records[0]
        projection = evaluate_verified_entitlement(selected, now=now)
        if projection["reason_code"] == "verification_time_in_future":
            raise ValueError("subscription verification time is in the future")
        # An expired access period can precede the next store event. Project
        # that deadline for display without rewriting the persisted store head.
        state = "EXPIRED" if projection["reason_code"] == "access_period_ended" else selected["state"]
        self._require_same_account(session, account_ref)
        return {
            "server_verified": selected["server_verified"],
            "state": state,
        }

    def _heads(self, account_ref: str) -> list[dict[str, Any]]:
        return _rows(self.execute(
            """SELECT h.effective_at,h.entitlement::text AS entitlement
               FROM service.app_subscription_account a
               JOIN service.app_subscription_head h USING(subscription_ref)
               WHERE a.account_ref=:account_ref
               ORDER BY h.effective_at DESC,a.subscription_ref""",
            {"account_ref": account_ref}, formatted=True,
        ))

    def _current_account(self, session: object) -> str:
        if self.access.requirement("subscription", participant=session) != "available":
            raise PermissionError("member access required")
        return self.accounts.account_for_participant(participant_id=session.participant_id)

    def _require_same_account(self, session: object, account_ref: str) -> None:
        # Re-read current notices, active session and binding after projection.
        # This withholds a stale result; it is not a network-delivery lock.
        if self._current_account(session) != account_ref:
            raise PermissionError("member access required")
