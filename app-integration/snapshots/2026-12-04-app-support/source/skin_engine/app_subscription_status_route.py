"""Disabled HTTP seam for the authenticated account subscription display."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from http import HTTPStatus
from typing import Any, Callable

from .app_participant_context import require_server_participant_context
from .app_subscription_status import PostgresSubscriptionStatusRepository
from .config_loader import load


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


class _SessionRequired(Exception):
    pass


class _RouteNotDeployed(Exception):
    pass


def _review_contract() -> tuple[dict, dict]:
    http = deepcopy(load("miray_navigation")["subscription_status_http"])
    if (not isinstance(http, dict)
            or set(http) != {"runtime_enabled", "method", "path", "authorization_scheme"}
            or type(http["runtime_enabled"]) is not bool
            or any(not isinstance(http[key], str) or not http[key]
                   for key in ("method", "path", "authorization_scheme"))):
        raise ValueError("invalid subscription display HTTP contract")
    if http["runtime_enabled"] is not False:
        raise _RouteNotDeployed()
    policy = deepcopy(load("subscription_entitlement"))
    if (not isinstance(policy, dict) or not isinstance(policy.get("states"), list)
            or not policy["states"] or any(not isinstance(state, str) or not state for state in policy["states"])
            or len(set(policy["states"])) != len(policy["states"])):
        raise ValueError("invalid subscription display states")
    return http, policy


def _response(status: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": int(status),
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
        "body": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        "isBase64Encoded": False,
    }


class AppSubscriptionStatusRoute:
    """Read the current member's minimal subscription display state only."""

    def __init__(
        self,
        *,
        verify_session: Callable[[str], object],
        repository: PostgresSubscriptionStatusRepository,
    ) -> None:
        self.verify_session = verify_session
        self.repository = repository

    def handle(self, event: object) -> dict[str, Any]:
        try:
            contract = _review_contract()
            http, policy = contract
        except _RouteNotDeployed:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        request = context.get("http") if isinstance(context, dict) else None
        method = request.get("method") if isinstance(request, dict) else None
        if (
            method != http["method"]
            or event.get("rawPath") != http["path"]
            or event.get("rawQueryString", "")
        ):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("body") not in (None, "") or event.get("isBase64Encoded", False) is not False:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        headers = event.get("headers")
        if not isinstance(headers, dict):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        authorizations = [value for key, value in headers.items() if str(key).lower() == "authorization"]
        if len(authorizations) != 1:
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        authorization = authorizations[0]
        prefix = http["authorization_scheme"] + " "
        token = authorization[len(prefix):] if isinstance(authorization, str) and authorization.startswith(prefix) else ""
        if not _TOKEN.fullmatch(token):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        try:
            participant = require_server_participant_context(self.verify_session(token))
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        guard_calls = 0

        def before_projection() -> None:
            nonlocal guard_calls
            guard_calls += 1
            if guard_calls != 1:
                raise ValueError("subscription projection guard repeated")
            try:
                current = require_server_participant_context(self.verify_session(token))
                if current.participant_id != participant.participant_id:
                    raise ValueError("session changed")
            except (PermissionError, ValueError) as error:
                raise _SessionRequired() from error
            if _review_contract() != contract:
                raise ValueError("subscription display contract changed")

        try:
            result = self.repository.read(participant=participant, before_projection=before_projection)
        except _SessionRequired:
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except _RouteNotDeployed:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        except (PermissionError, ValueError) as error:
            if str(error) == "member access required" or isinstance(error, PermissionError):
                return _response(HTTPStatus.FORBIDDEN, {"code": "member_required"})
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            if guard_calls != 1 or _review_contract() != contract:
                raise ValueError("subscription projection guard unconfirmed")
        except _RouteNotDeployed:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        states = {"FREE", *policy["states"]}
        if (not isinstance(result, dict) or set(result) != {"server_verified", "state"}
                or type(result.get("server_verified")) is not bool
                or not isinstance(result.get("state"), str) or result["state"] not in states
                or result["server_verified"] != (result["state"] != "VERIFICATION_PENDING")):
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, result)
