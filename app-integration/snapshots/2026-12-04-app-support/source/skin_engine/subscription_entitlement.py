"""App subscription semantics for local/sandbox review only.

There is no store client, webhook handler, public emitter, or payment activation
path here. The module only normalizes a server-verified store result.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re

from .config_loader import load


_RECORD_FIELDS = {
    "contract_version", "store", "store_environment", "state",
    "server_verified", "access_until", "auto_renews", "is_trial",
    "store_transaction_ref", "verified_at",
}
_SHA256_REF = re.compile(r"sha256:[0-9a-f]{64}\Z")


def _parse_utc(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError(f"{field} must be an RFC3339 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError(f"{field} must be an RFC3339 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError(f"{field} must be UTC")
    return parsed


def _require_utc_datetime(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError(f"{field} must be a timezone-aware UTC datetime")
    return value.astimezone(timezone.utc)


def validate_subscription_record(value: object) -> dict:
    """Validate a normalized record without accepting raw receipts or user data."""
    config = load("subscription_entitlement")
    if not isinstance(value, dict) or set(value) != _RECORD_FIELDS:
        raise ValueError("invalid subscription entitlement fields")
    if value["contract_version"] != config["version"]:
        raise ValueError("unsupported subscription entitlement contract")
    if value["store"] not in config["supported_stores"]:
        raise ValueError("unsupported store")
    if value["store_environment"] not in config["supported_store_environments"]:
        raise ValueError("only configured sandbox environments are accepted")
    state = value["state"]
    if state not in config["states"]:
        raise ValueError("invalid subscription state")
    if any(type(value[key]) is not bool for key in ("server_verified", "auto_renews", "is_trial")):
        raise ValueError("subscription flags must be booleans")
    if state == "VERIFICATION_PENDING":
        if value["server_verified"] or value["store_transaction_ref"] is not None or value["verified_at"] is not None:
            raise ValueError("pending verification cannot contain verified evidence")
    else:
        if not value["server_verified"]:
            raise ValueError("normalized non-pending state requires server verification")
        if not isinstance(value["store_transaction_ref"], str) or not _SHA256_REF.fullmatch(value["store_transaction_ref"]):
            raise ValueError("store transaction reference must be a sha256 digest")
        _parse_utc(value["verified_at"], "verified_at")
    if value["is_trial"] != (state == "TRIALING"):
        raise ValueError("trial flag and state disagree")
    if state in {"CANCEL_AT_PERIOD_END", "EXPIRED", "REVOKED"} and value["auto_renews"]:
        raise ValueError("terminal or cancelling state cannot auto-renew")
    if state in config["access_states"]:
        _parse_utc(value["access_until"], "access_until")
    elif value["access_until"] is not None:
        _parse_utc(value["access_until"], "access_until")
    return deepcopy(value)


def evaluate_verified_entitlement(value: object, *, now: datetime) -> dict:
    """Project sandbox access from a validated server result, failing closed."""
    record = validate_subscription_record(value)
    config = load("subscription_entitlement")
    current = _require_utc_datetime(now, "now")
    if not record["server_verified"]:
        granted, reason = False, "server_verification_required"
    elif _parse_utc(record["verified_at"], "verified_at") > current:
        granted, reason = False, "verification_time_in_future"
    elif record["state"] not in config["access_states"]:
        granted, reason = False, f"state_{record['state'].lower()}"
    elif _parse_utc(record["access_until"], "access_until") <= current:
        granted, reason = False, "access_period_ended"
    else:
        granted, reason = True, f"state_{record['state'].lower()}"
    return {
        "contract_version": config["version"],
        "store": record["store"],
        "store_environment": record["store_environment"],
        "state": record["state"],
        "access_granted": granted,
        "reason_code": reason,
        "access_until": record["access_until"],
    }


def require_runtime_subscription_access(value: object, *, now: datetime) -> dict:
    """Keep public/store/real-charge runtime closed until separately approved."""
    evaluate_verified_entitlement(value, now=now)
    config = load("subscription_entitlement")
    if not config["public_enabled"] or not config["store_billing_enabled"] or not config["real_charge_enabled"]:
        raise ValueError("subscription runtime is disabled")
    raise ValueError("subscription runtime requires a separately reviewed implementation")


def sensitive_record_expires_at(first_collected_at: datetime) -> datetime:
    """Return the independent sensitive-record TTL; subscriptions cannot extend it."""
    config = load("subscription_entitlement")
    collected = _require_utc_datetime(first_collected_at, "first_collected_at")
    retention = config["sensitive_record_retention"]
    if retention != {"max_days": 56, "basis": "record_first_collected_at", "subscription_extends_ttl": False}:
        raise ValueError("unsupported sensitive-record retention contract")
    return collected + timedelta(days=retention["max_days"])
