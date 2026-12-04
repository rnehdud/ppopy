"""Prelaunch expiry planning; no persistence, consent grant, or runtime activation.

The future server adapter must supply verified record-scoped consent, never
client assertions. Existing TEST sessions still use their original contract.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .config_loader import load


def service_history_end_at(events: list[tuple[str, datetime]]) -> datetime | None:
    """Earliest trusted, record-scoped end event for the expiry planner.

    The caller selects account-wide or record-specific deletion scope. No
    deletion is executed here. A paid cancellation is not a service withdrawal.
    """
    end_events = load("app_sensitive_retention")["service_history_end_events"]
    deadlines = []
    for kind, occurred_at in events:
        occurred_at = _utc(occurred_at)
        if kind in end_events:
            deadlines.append(occurred_at)
        elif kind != "paid_subscription_end":
            raise ValueError("unknown service history event")
    return min(deadlines) if deadlines else None


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("timestamps must be aware UTC datetimes")
    return value


def plan_sensitive_expiry(
    *, category: str, first_collected_at: datetime,
    consent_policy: str, consent_granted_at: datetime,
    existing_expires_at: datetime | None = None,
    processing_ended_at: datetime | None = None,
) -> datetime | None:
    """Plan the earliest deadline; caller retains original timestamps/provenance.

Recalculation, migration, login and subscription renewal are not new collection.
Pass an existing session/record expiry when adapting legacy or derived records.
    Processing end includes deletion, consent withdrawal and purpose completion.
    None means no fixed date for an active service-history consent, not permission
    to ignore end events. This planner does not verify consent or run deletion.
"""
    config = load("app_sensitive_retention")
    if category not in config["categories"]:
        raise ValueError("unsupported sensitive record category")
    if consent_policy not in config["policies"]:
        raise ValueError("known record-scoped consent policy required")
    collected, granted = _utc(first_collected_at), _utc(consent_granted_at)
    if granted > collected:
        raise ValueError("later consent cannot extend previously collected records")
    policy = config["policies"][consent_policy]
    days = policy["max_days"]
    if policy["mode"] == "fixed_days":
        if type(days) is not int or days <= 0:
            raise ValueError("invalid retention days")
        deadlines = [collected + timedelta(days=days)]
    elif policy["mode"] == "until_service_end" and days is None:
        deadlines = []
    else:
        raise ValueError("unsupported retention mode")
    for value in (existing_expires_at, processing_ended_at):
        if value is not None:
            deadlines.append(_utc(value))
    return min(deadlines) if deadlines else None
