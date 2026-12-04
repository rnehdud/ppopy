"""Trusted quota workflow identity for the disabled account runtime.

The request client may choose a supported action through a server-owned route,
but it never supplies the operation reference used for quota idempotence.
"""

from __future__ import annotations

import secrets

from .app_freemium import _policy
from .app_identity import _ref


_SERVER_QUOTA_OPERATION_CONTEXT_ISSUER = object()


def _metered_feature(feature: object) -> str:
    policy = _policy()
    if (
        not isinstance(feature, str)
        or feature not in policy["features"]
        or policy["features"][feature]["access"] != "metered"
    ):
        raise ValueError("quota operation requires a metered workflow")
    return feature


class ServerQuotaOperationContext:
    """Immutable non-JSON operation capability created by the server."""

    __slots__ = ("_operation_ref", "_feature")

    def __init__(
        self,
        operation_ref: object,
        feature: object,
        *,
        _issuer: object = None,
    ):
        if _issuer is not _SERVER_QUOTA_OPERATION_CONTEXT_ISSUER:
            raise TypeError(
                "ServerQuotaOperationContext must be issued by the server workflow"
            )
        object.__setattr__(self, "_operation_ref", _ref(operation_ref, "operation_ref"))
        object.__setattr__(self, "_feature", _metered_feature(feature))

    @property
    def operation_ref(self) -> str:
        return self._operation_ref

    @property
    def feature(self) -> str:
        return self._feature

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ServerQuotaOperationContext is immutable")


def new_server_quota_operation_context(feature: object) -> ServerQuotaOperationContext:
    """Create a new server-owned workflow identity after route authorization."""
    return ServerQuotaOperationContext(
        "sha256:" + secrets.token_hex(32),
        feature,
        _issuer=_SERVER_QUOTA_OPERATION_CONTEXT_ISSUER,
    )


def _issue_server_quota_operation_context(
    operation_ref: object,
    feature: object,
) -> ServerQuotaOperationContext:
    """Deterministic issuer for internal replay and contract tests only."""
    return ServerQuotaOperationContext(
        operation_ref,
        feature,
        _issuer=_SERVER_QUOTA_OPERATION_CONTEXT_ISSUER,
    )


def require_server_quota_operation_context(
    value: object,
) -> ServerQuotaOperationContext:
    if type(value) is not ServerQuotaOperationContext:
        raise ValueError("server-generated quota operation context required")
    return value
