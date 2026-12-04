"""Normalized quota outcome assertions for trusted server workers only.

No HTTP adapter may pass a client body to this validator. A future worker or
orchestrator must determine the terminal state after provider work has stopped
and construct the exact metadata-only assertion server-side.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any

from .app_identity import _ref
from .config_loader import load


_FIELDS = {
    "contract_version",
    "source",
    "operation_ref",
    "outcome",
    "server_verified",
    "observed_at",
}
_SERVER_QUOTA_OUTCOME_CONTEXT_ISSUER = object()


def _config() -> dict[str, Any]:
    config = load("app_quota_worker_outcome")
    if (
        config.get("status") != "reviewed_disabled_contract"
        or config.get("runtime_enabled") is not False
        or config.get("public_enabled") is not False
        or config.get("client_assertions_allowed") is not False
    ):
        raise RuntimeError("unsupported quota worker outcome contract")
    if config.get("sources") != {
        "workflow_worker": ["completed", "failed"],
        "workflow_orchestrator": ["cancelled"],
        "server_cache": ["cached"],
    }:
        raise RuntimeError("unsupported quota worker outcome sources")
    return config


def _utc(value: object) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("observed_at must be RFC3339 UTC")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("observed_at must be RFC3339 UTC") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("observed_at must be UTC")
    return parsed.astimezone(timezone.utc)


def validate_server_quota_outcome(value: object) -> dict[str, Any]:
    """Accept an exact metadata-only assertion from a trusted server worker."""
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise ValueError("invalid quota outcome assertion fields")
    config = _config()
    if value["contract_version"] != config["version"]:
        raise ValueError("unsupported quota outcome assertion contract")
    if value["server_verified"] is not True:
        raise ValueError("server-verified quota outcome required")
    source = value["source"]
    if source not in config["sources"]:
        raise ValueError("unsupported quota outcome source")
    if value["outcome"] not in config["sources"][source]:
        raise ValueError("quota outcome does not match its server source")
    result = dict(value)
    result["operation_ref"] = _ref(value["operation_ref"], "operation_ref")
    result["observed_at"] = _utc(value["observed_at"])
    return result


class ServerQuotaOutcomeContext:
    """Non-JSON capability issued by a trusted workflow component only."""

    __slots__ = ("_outcome",)

    def __init__(self, outcome: object, *, _issuer: object = None):
        if _issuer is not _SERVER_QUOTA_OUTCOME_CONTEXT_ISSUER:
            raise TypeError(
                "ServerQuotaOutcomeContext must be issued by a trusted server worker"
            )
        object.__setattr__(
            self,
            "_outcome",
            MappingProxyType(validate_server_quota_outcome(outcome)),
        )

    @property
    def operation_ref(self) -> str:
        return self._outcome["operation_ref"]

    @property
    def outcome(self) -> str:
        return self._outcome["outcome"]

    @property
    def observed_at(self) -> datetime:
        return self._outcome["observed_at"]

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ServerQuotaOutcomeContext is immutable")


def _issue_server_quota_outcome_context(
    outcome: object,
) -> ServerQuotaOutcomeContext:
    """Issue after trusted work stops; this does not observe provider work."""
    return ServerQuotaOutcomeContext(
        outcome,
        _issuer=_SERVER_QUOTA_OUTCOME_CONTEXT_ISSUER,
    )


def require_server_quota_outcome_context(
    value: object,
) -> ServerQuotaOutcomeContext:
    if type(value) is not ServerQuotaOutcomeContext:
        raise ValueError("trusted server worker outcome context required")
    return value
