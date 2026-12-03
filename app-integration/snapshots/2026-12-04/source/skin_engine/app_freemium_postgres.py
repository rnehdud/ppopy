"""PostgreSQL quota repository for the reviewed, disabled freemium contract.

The repository reads only server-persisted subscription heads bound to the
authenticated account.  It cannot activate billing, login, public access, or
provider dispatch by itself.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .app_freemium import _policy, _utc, evaluate_feature
from .app_owner_review_allowance import owner_review_access
from .app_identity import _ref
from .app_participant_context import require_server_participant_context
from .app_history_lock import lock_active_history_participant
from .config_loader import load
from .app_quota_worker_outcome import require_server_quota_outcome_context
from .app_member_quota_queries import (
    QUOTA_LOCKS_SQL, MEMBER_NOTICES_SQL, RESERVATION_STATE_SQL, QUOTA_PROJECTION_SQL,
    BOUND_SUBSCRIPTIONS_SQL, MEMBER_SUBSCRIPTIONS_SQL, ACCOUNT_SUBSCRIPTIONS_SQL)
from tools.p3_a05_retention import _returned_rows


def _rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    raw = result.get("formattedRecords")
    rows = json.loads(raw) if raw else []
    for row in rows:
        if isinstance(row.get("entitlement"), str):
            row["entitlement"] = json.loads(row["entitlement"])
    return rows


def _derived_ref(*parts: str) -> str:
    return "sha256:" + hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _free_bounds(now: datetime) -> tuple[datetime, datetime]:
    local = _utc(now).astimezone(ZoneInfo(_policy()["timezone"]))
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _utc_text(value: datetime) -> str:
    return _utc(value).isoformat().replace("+00:00", "Z")


def _allocation_projection(account_ref: str, feature: str, subscription: dict | None,
                           current: datetime) -> tuple[dict, dict]:
    """One allocation identity for reservation and read-only presentation."""
    policy = _policy()
    # A limit increase changes presentation, not the identity of already-used
    # monthly/paid allocations. Keep the original ledger and usage rows intact.
    identity_version = policy.get("allocation_identity_version", policy["version"])
    decision = evaluate_feature(feature, subscription=subscription, now=current)
    if decision["plan"] == "free":
        starts_at, ends_at = _free_bounds(current)
        source_ref = _derived_ref("free", identity_version, decision["period"])
        period_kind = "calendar_month"
        review = owner_review_access(account_ref, feature, current)
        if review:
            # A separate finite free review allocation. No old usage/cap UPDATE,
            # subscription fabrication, client flag, or recurring renewal.
            source_ref = _derived_ref("owner-review", review["version"], review["grant_id"])
            starts_at = datetime.fromisoformat(review["starts_at"].replace("Z", "+00:00"))
            ends_at = datetime.fromisoformat(review["expires_at"].replace("Z", "+00:00"))
            decision = {**decision, "limit": review["max_units"]}
    else:
        starts_at = datetime.fromisoformat(subscription["verified_at"].replace("Z", "+00:00"))
        ends_at = datetime.fromisoformat(subscription["access_until"].replace("Z", "+00:00"))
        source_ref = subscription["store_transaction_ref"]
        period_kind = "paid_transaction" if feature == "ai_product_lookup" else "unlimited_paid"
    return decision, {
        "allocation_ref": _derived_ref("allocation", identity_version, account_ref, feature, source_ref),
        "account_ref": account_ref, "plan": decision["plan"], "feature": feature,
        "period_kind": period_kind, "source_ref": source_ref,
        "starts_at": _utc_text(starts_at), "ends_at": _utc_text(ends_at),
    }


def _allocation_matches(row: dict, expected: dict, *, feature: str, policy: dict, review: bool = False) -> bool:
    """Accept only the current cap or the explicit original free cap.

    Existing allocation rows are immutable to the quota caller. Do not update
    them, create a replacement allowance, or accept arbitrary lower caps.
    """
    if set(row) != set(expected):
        return False
    if any(row[key] != value for key, value in expected.items() if key != "max_units"):
        return False
    maximum = row["max_units"]
    if maximum is not None and type(maximum) is not int:
        return False
    allowed = {expected["max_units"]}
    if not review and expected["plan"] == "free" and "allocation_identity_version" in policy:
        allowed.add(policy["compatible_free_allocation_limits"][feature])
    return maximum in allowed


class PostgresFreemiumQuotaRepository:
    """Atomically allocate, reserve, and settle reviewed feature units."""

    def __init__(self, execute: Callable[..., dict[str, Any]], begin: Callable[[], str],
                 commit: Callable[[str], None], rollback: Callable[[str], None]):
        self.execute = execute
        self.begin = begin
        self.commit = commit
        self.rollback = rollback
        self._batch_reads = getattr(getattr(execute,'__self__',None),'member_sql_batches',False) is True

    def _lock(self, transaction_id: str, key: str) -> None:
        self.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
            {"lock_key": key}, transaction_id=transaction_id,
        )

    def _require_member_in_transaction(self, transaction_id: str, *, account_ref: str,
                                       participant: object) -> None:
        session = require_server_participant_context(participant)
        # The reviewed SECURITY DEFINER function locks account/binding/session
        # without granting the caller UPDATE on account bindings. Its AWS apply
        # remains a separate approval/deployment dependency.
        if not self._batch_reads:
            lock_active_history_participant(self.execute, account_ref=account_ref,
                participant_id=session.participant_id, transaction_id=transaction_id)
        notices = load("beta_privacy")["notices"]
        rows = _rows(self.execute(
            MEMBER_NOTICES_SQL if self._batch_reads else """SELECT p.accepted_notice_versions->>'service_terms' AS service_terms,
                      p.accepted_notice_versions->>'general_personal_information' AS general_privacy
               FROM service.participant_session p
               WHERE p.participant_id=CAST(:participant_id AS uuid)
                 AND p.expires_at>clock_timestamp()""",
            {"participant_id":session.participant_id,**({'account_ref':account_ref} if self._batch_reads else {})}, transaction_id=transaction_id, formatted=True,
        ))
        self._validate_member_notices(rows, notices)

    @staticmethod
    def _validate_member_notices(rows, notices):
        if (len(rows) != 1 or rows[0].get("service_terms") != notices["service_terms"]["version"]
                or rows[0].get("general_privacy") != notices["general_personal_information"]["version"]):
            raise ValueError("current versioned member notices required during quota reservation")

    def _subscription(self, transaction_id: str, *, account_ref: str,
                      subscription_ref: str | None) -> dict[str, Any] | None:
        if subscription_ref is None:
            return None
        _ref(subscription_ref, "subscription_ref")
        rows = _rows(self.execute(
            """SELECT h.entitlement::text AS entitlement
               FROM service.app_subscription_account a
               JOIN service.app_subscription_head h USING(subscription_ref)
               WHERE a.subscription_ref=:subscription_ref AND a.account_ref=:account_ref""",
            {"subscription_ref": subscription_ref, "account_ref": account_ref},
            transaction_id=transaction_id, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("subscription is not bound to the authenticated account")
        return rows[0]["entitlement"]

    def _bound_subscription(
        self, transaction_id: str, *, account_ref: str, now: datetime,
    ) -> dict[str, Any] | None:
        """Resolve the account's usable subscription without a client claim.

        One account can retain historical store streams. Exactly one currently
        usable paid stream may grant Plus. Multiple usable streams require
        server reconciliation instead of choosing a transaction opportunistically.
        """
        rows = _rows(self.execute(
            BOUND_SUBSCRIPTIONS_SQL,
            {"account_ref": account_ref},
            transaction_id=transaction_id, formatted=True,
        ))
        return self._select_bound_subscription(rows, now=now)

    @staticmethod
    def _select_bound_subscription(rows, *, now):
        eligible = [
            row for row in rows
            if evaluate_feature(
                "ai_product_lookup", subscription=row["entitlement"], now=now,
            )["plan"] == "plus"
        ]
        if len(eligible) > 1:
            raise ValueError("multiple active paid subscriptions require reconciliation")
        if eligible:
            return eligible[0]["entitlement"]
        return rows[0]["entitlement"] if rows else None

    def _subscription_snapshot(self, transaction_id, *, account_ref, now, participant=None):
        """Fresh bounded-role read, not a subscription or member authority cache."""
        params = {'account_ref': account_ref}
        part = 'account'
        sql = ACCOUNT_SUBSCRIPTIONS_SQL
        if participant is not None:
            params['participant_id'] = require_server_participant_context(participant).participant_id
            part, sql = 'member', MEMBER_SUBSCRIPTIONS_SQL
        batch = _rows(self.execute(sql, params, transaction_id=transaction_id, formatted=True))
        if any(set(row) != {'part', 'payload'} or row['part'] not in (part, 'subscription') for row in batch):
            raise RuntimeError('member subscription snapshot invalid')
        members = [json.loads(row['payload']) for row in batch if row['part'] == part]
        if participant is not None:
            self._validate_member_notices(members, load('beta_privacy')['notices'])
        elif members != [{'state': 'ACTIVE'}]:
            raise ValueError('active authenticated account required')
        subscriptions = [json.loads(row['payload']) for row in batch if row['part'] == 'subscription']
        if any(type(row) is not dict or set(row) != {'subscription_ref', 'effective_at', 'entitlement'} for row in subscriptions):
            raise RuntimeError('bound subscription snapshot invalid')
        # UNION ALL does not promise input ordering. Preserve the original
        # effective_at DESC, subscription_ref order before selecting history.
        subscriptions.sort(key=lambda row: row['subscription_ref'])
        subscriptions.sort(key=lambda row: self._settlement_time(row['effective_at']), reverse=True)
        for row in subscriptions:
            row['entitlement'] = json.loads(row['entitlement'])
        return self._select_bound_subscription(subscriptions, now=now)

    def reserve(self, *, account_ref: str, operation_ref: str, feature: str,
                now: datetime, subscription_ref: str | None = None,
                resolve_bound_subscription: bool = False,
                participant: object | None = None) -> dict[str, Any]:
        _ref(account_ref, "account_ref")
        _ref(operation_ref, "operation_ref")
        if resolve_bound_subscription and subscription_ref is not None:
            raise ValueError("explicit and account-resolved subscription modes conflict")
        if resolve_bound_subscription or participant is not None:
            require_server_participant_context(participant)
        policy = _policy()
        if feature not in {"ai_product_lookup", "routine_review"}:
            raise ValueError("only metered workflows use the quota ledger")
        current = _utc(now)
        transaction_id = self.begin()
        try:
            # Operation references are server-generated workflow identities. Lock
            # them across all accounts before taking the account quota lock so a
            # replay cannot reserve the same workflow against another account.
            if self._batch_reads:
                locks=_rows(self.execute(QUOTA_LOCKS_SQL,
                    dict(operation_key=f"quota-operation:{operation_ref}",quota_key=f"quota:{account_ref}:{feature}"),
                    transaction_id=transaction_id,formatted=True))
                if locks!=[{'locked':1}]:raise RuntimeError('quota lock acknowledgement invalid')
            else:
                self._lock(transaction_id, f"quota-operation:{operation_ref}")
                self._lock(transaction_id, f"quota:{account_ref}:{feature}")
            if participant is not None:
                self._require_member_in_transaction(transaction_id, account_ref=account_ref, participant=participant)
            # Member mode already holds a shared active-account lock through the
            # reviewed function. Do not grant the quota caller account UPDATE.
            account_lock = " FOR UPDATE" if participant is None else ""
            combined = self._batch_reads and participant is not None and resolve_bound_subscription
            account = None if combined else _rows(self.execute(
                "SELECT state FROM identity.app_account WHERE account_ref=:account_ref" + account_lock,
                {"account_ref": account_ref}, transaction_id=transaction_id, formatted=True,
            ))
            if not combined and (len(account) != 1 or account[0]["state"] != "ACTIVE"):
                raise ValueError("active authenticated account required")
            if combined:
                subscription = self._subscription_snapshot(transaction_id, account_ref=account_ref, now=current)
            elif resolve_bound_subscription:
                subscription = self._bound_subscription(
                    transaction_id, account_ref=account_ref, now=current,
                )
            else:
                subscription = self._subscription(
                    transaction_id, account_ref=account_ref, subscription_ref=subscription_ref,
                )
            decision, allocation_parameters = _allocation_projection(account_ref, feature, subscription, current)
            if decision["plan"] == "plus" and subscription["is_trial"]:
                raise ValueError("trial has no approved paid allocation")
            allocation_ref = allocation_parameters["allocation_ref"]
            source_ref = allocation_parameters["source_ref"]
            period_kind = allocation_parameters["period_kind"]
            maximum = decision["limit"]
            maximum_sql = "NULL" if maximum is None else ":max_units"
            if maximum is not None:
                allocation_parameters["max_units"] = maximum
            self.execute(
                """INSERT INTO service.app_quota_allocation(
                       allocation_ref,account_ref,plan,feature,period_kind,source_ref,
                       starts_at,ends_at,max_units)
                   VALUES(:allocation_ref,:account_ref,:plan,:feature,:period_kind,:source_ref,
                       CAST(:starts_at AS timestamptz),CAST(:ends_at AS timestamptz),"""
                + maximum_sql + ") ON CONFLICT (account_ref,feature,source_ref) DO NOTHING",
                allocation_parameters,
                transaction_id=transaction_id,
            )
            snapshot=None
            if self._batch_reads:
                batch=_rows(self.execute(RESERVATION_STATE_SQL,
                    dict(account_ref=account_ref,feature=feature,source_ref=source_ref,
                         operation_ref=operation_ref,allocation_ref=allocation_ref),
                    transaction_id=transaction_id,formatted=True))
                if any(set(row)!={'part','payload'} or row['part'] not in ('allocation','operation','counts') for row in batch):
                    raise RuntimeError('quota snapshot shape invalid')
                snapshot={key:[json.loads(row['payload']) for row in batch if row['part']==key]
                          for key in ('allocation','operation','counts')}
                counts=snapshot['counts']
                if (len(counts)!=1 or set(counts[0])!={'used','pending'}
                        or any(type(v) is not int or v<0 for v in counts[0].values())):
                    raise RuntimeError('quota snapshot counts invalid')
            allocations = snapshot['allocation'] if snapshot is not None else _rows(self.execute(
                """SELECT allocation_ref,plan,period_kind,max_units
                   FROM service.app_quota_allocation
                   WHERE account_ref=:account_ref AND feature=:feature AND source_ref=:source_ref""",
                {"account_ref": account_ref, "feature": feature, "source_ref": source_ref},
                transaction_id=transaction_id, formatted=True,
            ))
            expected = {"allocation_ref": allocation_ref, "plan": decision["plan"],
                        "period_kind": period_kind, "max_units": maximum}
            if len(allocations) != 1 or not _allocation_matches(allocations[0], expected, feature=feature, policy=policy, review=bool(owner_review_access(account_ref,feature,current)) and decision["plan"]=="free"):
                raise RuntimeError("quota allocation integrity failure")

            existing = snapshot['operation'] if snapshot is not None else _rows(self.execute(
                """SELECT account_ref,feature,status,allocation_ref
                   FROM service.app_quota_usage
                   WHERE operation_ref=:operation_ref""",
                {"operation_ref": operation_ref},
                transaction_id=transaction_id, formatted=True,
            ))
            if len(existing) > 1:
                raise RuntimeError("operation reference integrity failure")
            if existing and existing[0]["account_ref"] != account_ref:
                raise ValueError("operation reference already bound to another account")
            if existing and existing[0]["feature"] != feature:
                raise ValueError("operation reference already bound to another workflow")
            used_rows = snapshot['counts'] if snapshot is not None else _rows(self.execute(
                """SELECT count(*)::integer AS used FROM service.app_quota_usage
                   WHERE account_ref=:account_ref AND allocation_ref=:allocation_ref
                     AND feature=:feature AND status IN ('reserved','completed')""",
                {"account_ref": account_ref, "allocation_ref": allocation_ref, "feature": feature},
                transaction_id=transaction_id, formatted=True,
            ))
            used = int(used_rows[0]["used"])
            unlimited = maximum is None
            result = {**decision, "allowed": False, "used": used,
                      "remaining": None if unlimited else max(0, maximum - used),
                      "dispatch": False, "allocation_ref": allocation_ref}
            if existing:
                result.update(status=existing[0]["status"], reason="existing_operation")
            elif unlimited:
                pending = snapshot['counts'][0]['pending'] if snapshot is not None else _rows(self.execute(
                    """SELECT count(*)::integer AS pending FROM service.app_quota_usage
                       WHERE account_ref=:account_ref AND feature=:feature AND status='reserved'""",
                    {"account_ref": account_ref, "feature": feature},
                    transaction_id=transaction_id, formatted=True,
                ))[0]["pending"]
                if int(pending) >= policy["workflow"]["unlimited_review_max_concurrent"]:
                    result.update(status="in_progress", reason="review_already_running")
                else:
                    result.update(self._insert_usage(
                        transaction_id, account_ref, operation_ref, allocation_ref, feature, current,
                    ))
                    result.update(allowed=True, used=used + 1)
            elif used >= maximum:
                result.update(status="limit_reached", reason="allocation_limit")
            else:
                result.update(self._insert_usage(
                    transaction_id, account_ref, operation_ref, allocation_ref, feature, current,
                ))
                result.update(allowed=True, used=used + 1, remaining=maximum - used - 1)
            if participant is not None:
                # Row locks serialize explicit changes; wall-clock expiry can
                # still pass during allocation work, so recheck before commit.
                self._require_member_in_transaction(transaction_id, account_ref=account_ref, participant=participant)
            self.commit(transaction_id)
            return result
        except Exception:
            self.rollback(transaction_id)
            raise

    def _insert_usage(self, transaction_id: str, account_ref: str, operation_ref: str,
                      allocation_ref: str, feature: str, now: datetime) -> dict[str, Any]:
        self.execute(
            """INSERT INTO service.app_quota_usage(
                   account_ref,operation_ref,allocation_ref,feature,status,created_at)
               VALUES(:account_ref,:operation_ref,:allocation_ref,:feature,'reserved',
                   CAST(:created_at AS timestamptz))""",
            {"account_ref": account_ref, "operation_ref": operation_ref,
             "allocation_ref": allocation_ref, "feature": feature,
             "created_at": _utc_text(now)}, transaction_id=transaction_id,
        )
        return {"status": "reserved", "reason": "reserved", "dispatch": True}

    def read_status(self, *, account_ref: str, participant: object, now: datetime) -> dict[str, Any]:
        """Read the current two allocations without creating or consuming one.

        A repeatable snapshot keeps both features and settlement counts coherent.
        The existing member lock prevents account closure or notice withdrawal
        overtaking this read; wall-clock expiry is checked again before commit.
        This projection is display data, never permission to dispatch work.
        """
        _ref(account_ref, "account_ref")
        require_server_participant_context(participant)
        current = _utc(now)
        policy = _policy()
        transaction_id = self.begin()
        try:
            self.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ", transaction_id=transaction_id)
            # Only the base repository's member check can be folded here.
            # Subclasses may enforce a stronger draft/portfolio admission guard.
            if self._batch_reads and type(self) is PostgresFreemiumQuotaRepository:
                subscription = self._subscription_snapshot(transaction_id, account_ref=account_ref,
                                                           now=current, participant=participant)
            else:
                self._require_member_in_transaction(transaction_id, account_ref=account_ref, participant=participant)
                subscription = self._bound_subscription(transaction_id, account_ref=account_ref, now=current)
            projections={feature:_allocation_projection(account_ref,feature,subscription,current)
                         for feature in ('ai_product_lookup','routine_review')}
            snapshots=None
            if self._batch_reads:
                requested=[{key:allocation[key] for key in ('account_ref','feature','source_ref','allocation_ref')}
                           for _,allocation in projections.values()]
                batch=_rows(self.execute(QUOTA_PROJECTION_SQL,{'allocations':json.dumps(requested)},
                    transaction_id=transaction_id,formatted=True))
                if (len(batch)!=len(projections) or any(set(row)!={'feature','allocation','counts'} for row in batch)
                        or {row['feature'] for row in batch}!=set(projections)):
                    raise RuntimeError('quota projection snapshot invalid')
                snapshots={row['feature']:row for row in batch}
            features = []
            for feature in ("ai_product_lookup", "routine_review"):
                decision, allocation = projections[feature]
                snapshot=snapshots[feature] if snapshots is not None else None
                rows = ([json.loads(snapshot['allocation'])] if snapshot['allocation'] is not None else []) if snapshot is not None else _rows(self.execute(
                    """SELECT allocation_ref,plan,period_kind,max_units
                       FROM service.app_quota_allocation
                       WHERE account_ref=:account_ref AND feature=:feature AND source_ref=:source_ref""",
                    {key: allocation[key] for key in ("account_ref", "feature", "source_ref")},
                    transaction_id=transaction_id, formatted=True,
                ))
                expected = {key: allocation[key] for key in ("allocation_ref", "plan", "period_kind")}
                expected["max_units"] = decision["limit"]
                if len(rows) > 1 or (rows and not _allocation_matches(rows[0], expected, feature=feature, policy=policy, review=bool(owner_review_access(account_ref,feature,current)) and decision["plan"]=="free")):
                    raise RuntimeError("quota allocation integrity failure")
                counts = [json.loads(snapshot['counts'])] if snapshot is not None else _rows(self.execute(
                    """SELECT count(*) FILTER (WHERE status IN ('reserved','completed'))::integer AS used,
                              count(*) FILTER (WHERE status='reserved')::integer AS pending
                       FROM service.app_quota_usage
                       WHERE account_ref=:account_ref AND allocation_ref=:allocation_ref AND feature=:feature""",
                    {key: allocation[key] for key in ("account_ref", "allocation_ref", "feature")},
                    transaction_id=transaction_id, formatted=True,
                ))
                if (len(counts) != 1 or set(counts[0]) != {"used", "pending"}
                        or any(type(counts[0][key]) is not int or counts[0][key] < 0 for key in ("used", "pending"))
                        or counts[0]["pending"] > counts[0]["used"]
                        or (not rows and counts[0]["used"] != 0)):
                    raise RuntimeError("quota usage integrity failure")
                maximum = decision["limit"]
                feature_status = {
                    "feature": feature, "limit": maximum, **counts[0],
                    "remaining": None if maximum is None else max(0, maximum - counts[0]["used"]),
                    "period_ends_at": allocation["ends_at"],
                }
                review = owner_review_access(account_ref, feature, current) if decision["plan"] == "free" else None
                if review: feature_status["review_access"] = review
                features.append(feature_status)
            self._require_member_in_transaction(transaction_id, account_ref=account_ref, participant=participant)
            self.commit(transaction_id)
            return {"policy_version": policy["version"], "plan": decision["plan"], "features": features}
        except Exception:
            self.rollback(transaction_id)
            raise

    def _settlement_clock(self, transaction_id):
        rows = _returned_rows(self.execute("SELECT clock_timestamp() AS checked_at",
            transaction_id=transaction_id, formatted=True))
        if len(rows) != 1 or set(rows[0]) != {"checked_at"}:
            raise RuntimeError("quota settlement clock unconfirmed")
        return self._settlement_time(rows[0]["checked_at"])

    @staticmethod
    def _settlement_time(value):
        if type(value) is not str:
            raise RuntimeError("quota settlement timestamp unconfirmed")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise RuntimeError("quota settlement timestamp unconfirmed") from error
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise RuntimeError("quota settlement timestamp unconfirmed")
        return parsed.astimezone(timezone.utc)

    def _settle_in_transaction(self, transaction_id, verified, *, withdrawals=None):
        """Shared terminal settlement; caller owns operation lock and transaction.

        The isolated recovery caller additionally supplies already locked exact
        withdrawal identities. No new reservation, dispatch or refund occurs.
        """
        verified = require_server_quota_outcome_context(verified)
        operation_ref = verified.operation_ref
        outcome = verified.outcome
        current = verified.observed_at
        started = self._settlement_clock(transaction_id)
        if current > started:
            raise ValueError("quota outcome is in the future")
        sql = """SELECT account_ref,status,created_at,settled_at
            FROM service.app_quota_usage WHERE operation_ref=:operation_ref"""
        args = {"operation_ref": operation_ref}
        rows = _returned_rows(self.execute(sql + " FOR UPDATE", args,
            transaction_id=transaction_id, formatted=True))
        if not rows:
            raise ValueError("reservation missing")
        fields = {"account_ref", "status", "created_at", "settled_at"}
        if len(rows) != 1 or set(rows[0]) != fields:
            raise RuntimeError("operation reference integrity failure")
        row = rows[0]; account_ref = _ref(row["account_ref"], "account_ref")
        created = self._settlement_time(row["created_at"])
        if created > current:
            raise ValueError("quota outcome predates reservation")
        if withdrawals is not None:
            if account_ref not in withdrawals:
                raise ValueError("quota operation outside withdrawal authority")
            if created > self._settlement_time(withdrawals[account_ref]):
                raise ValueError("quota reservation postdates withdrawal")
        if row["status"] not in {"reserved", outcome}:
            raise ValueError("terminal outcome cannot be overwritten")
        changed = row["status"] == "reserved"
        if changed:
            if row["settled_at"] is not None:
                raise RuntimeError("reserved quota chronology unconfirmed")
            returned = _returned_rows(self.execute("""UPDATE service.app_quota_usage
                SET status=:outcome,settled_at=CAST(:settled_at AS timestamptz)
                WHERE account_ref=:account_ref AND operation_ref=:operation_ref AND status='reserved'
                RETURNING account_ref,status,created_at,settled_at""",
                {**args, "account_ref": account_ref, "outcome": outcome, "settled_at": _utc_text(current)},
                transaction_id=transaction_id, formatted=True))
            if (len(returned) != 1 or set(returned[0]) != fields
                    or returned[0]["account_ref"] != account_ref or returned[0]["status"] != outcome
                    or self._settlement_time(returned[0]["created_at"]) != created
                    or self._settlement_time(returned[0]["settled_at"]) != current):
                raise RuntimeError("quota terminal write unconfirmed")
            settled = current
        else:
            settled = self._settlement_time(row["settled_at"])
            if not created <= settled <= started:
                raise RuntimeError("terminal quota chronology unconfirmed")
        after = _returned_rows(self.execute(sql, args, transaction_id=transaction_id, formatted=True))
        if (len(after) != 1 or set(after[0]) != fields or after[0]["account_ref"] != account_ref
                or after[0]["status"] != outcome or self._settlement_time(after[0]["created_at"]) != created
                or self._settlement_time(after[0]["settled_at"]) != settled):
            raise RuntimeError("quota terminal readback unconfirmed")
        if self._settlement_clock(transaction_id) < started:
            raise RuntimeError("quota settlement clock moved backwards")
        return {"status": outcome, "changed": changed}

    def settle(self, *, assertion: object) -> dict[str, Any]:
        """Settle trusted stopped work even after its phone session is closed."""
        verified = require_server_quota_outcome_context(assertion)
        transaction_id = self.begin()
        try:
            self._lock(transaction_id, f"quota-operation:{verified.operation_ref}")
            result = self._settle_in_transaction(transaction_id, verified)
            self.commit(transaction_id)
            return result
        except Exception:
            self.rollback(transaction_id)
            raise
