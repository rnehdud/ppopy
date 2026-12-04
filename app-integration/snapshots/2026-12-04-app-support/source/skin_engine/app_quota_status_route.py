"""Unregistered, disabled HTTP seam for account-bound quota display only."""
from __future__ import annotations

from datetime import datetime, timedelta
from copy import deepcopy
import re
from typing import Callable

from .app_authenticated_freemium import AuthenticatedFreemiumService
from .app_freemium import _policy, _utc
from .app_participant_context import require_server_participant_context
from .app_subscription_status_route import _response, _SessionRequired, _RouteNotDeployed
from .config_loader import load


def _review_contract() -> tuple[dict, dict, dict]:
    http = deepcopy(load("miray_navigation")["quota_status_http"])
    if (not isinstance(http, dict)
            or set(http) != {"runtime_enabled", "method", "path", "authorization_scheme"}
            or type(http["runtime_enabled"]) is not bool
            or any(not isinstance(http[key], str) or not http[key]
                   for key in ("method", "path", "authorization_scheme"))):
        raise ValueError("invalid quota display HTTP contract")
    if http["runtime_enabled"] is not False:
        raise _RouteNotDeployed()
    return http, deepcopy(_policy()), deepcopy(load("subscription_entitlement"))


def validate_quota_status(result: object) -> dict:
    """Allowlisted display projection; internal ledger identities never leave."""
    policy = _policy()
    if (not isinstance(result, dict) or set(result) != {"policy_version", "plan", "features"}
            or result["policy_version"] != policy["version"] or result["plan"] not in ("free", "plus")
            or not isinstance(result["features"], list) or len(result["features"]) != 2):
        raise ValueError("invalid quota display")
    for item, feature in zip(result["features"], ("ai_product_lookup", "routine_review")):
        if (not isinstance(item, dict)
                or set(item) != {"feature", "limit", "used", "pending", "remaining", "period_ends_at"} | ({"review_access"} if "review_access" in item else set())
                or item["feature"] != feature):
            raise ValueError("invalid quota display")
        maximum = policy["plans"][result["plan"]][feature]
        if "review_access" in item:
            # This endpoint accepts only the exact server-configured review
            # projection. It never accepts a client account, flag or grant.
            p = load("app_owner_review_allowance")
            r = item["review_access"]
            expected = {k: p.get(k) for k in ("version", "grant_id", "starts_at", "expires_at", "max_units")}
            if (feature != "routine_review" or result["plan"] != "free" or p.get("enabled") is not True
                    or p.get("version") != "poppy-owner-routine-review-v1" or not isinstance(r, dict) or r != expected
                    or type(p.get("max_units")) is not int or not 1 <= p["max_units"] <= 30
                    or item["period_ends_at"] != p.get("expires_at")):
                raise ValueError("invalid owner review projection")
            start = _utc(datetime.fromisoformat(p["starts_at"].replace("Z", "+00:00")))
            end = _utc(datetime.fromisoformat(p["expires_at"].replace("Z", "+00:00")))
            if not start < end <= start + timedelta(days=7):
                raise ValueError("invalid owner review period")
            maximum = p["max_units"]
        if (item["limit"] != maximum or (maximum is not None and type(item["limit"]) is not int)
                or any(type(item[key]) is not int or item[key] < 0 for key in ("used", "pending"))
                or item["pending"] > item["used"]):
            raise ValueError("invalid quota display")
        expected = None if maximum is None else max(0, maximum - item["used"])
        if item["remaining"] != expected or (expected is not None and type(item["remaining"]) is not int):
            raise ValueError("invalid quota display")
        if not isinstance(item["period_ends_at"], str):
            raise ValueError("invalid quota display")
        _utc(datetime.fromisoformat(item["period_ends_at"].replace("Z", "+00:00")))
    return result


class AppQuotaStatusRoute:
    def __init__(self, *, verify_session: Callable[[str], object], service: AuthenticatedFreemiumService):
        self.verify_session = verify_session
        self.service = service

    def handle(self, event: object) -> dict:
        try:
            contract = _review_contract()
            http = contract[0]
        except _RouteNotDeployed:
            return _response(503, {"code": "route_not_deployed"})
        except Exception:
            return _response(503, {"code": "temporarily_unavailable"})
        if not isinstance(event, dict):
            return _response(400, {"code": "invalid_request"})
        context = event.get("requestContext")
        request = context.get("http") if isinstance(context, dict) else None
        if (not isinstance(request, dict) or request.get("method") != http["method"]
                or event.get("rawPath") != http["path"] or event.get("rawQueryString", "")):
            return _response(404, {"code": "not_found"})
        if event.get("body") not in (None, "") or event.get("isBase64Encoded", False) is not False:
            return _response(400, {"code": "invalid_request"})
        headers = event.get("headers")
        values = [v for k, v in headers.items() if str(k).lower() == "authorization"] if isinstance(headers, dict) else []
        prefix = http["authorization_scheme"] + " "
        token = values[0][len(prefix):] if len(values) == 1 and isinstance(values[0], str) and values[0].startswith(prefix) else ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,200}", token):
            return _response(401, {"code": "session_required"})
        try:
            participant = require_server_participant_context(self.verify_session(token))
        except (ValueError, PermissionError):
            return _response(401, {"code": "session_required"})
        except Exception:
            return _response(503, {"code": "temporarily_unavailable"})
        guard_calls = 0

        def after_read() -> None:
            nonlocal guard_calls
            guard_calls += 1
            if guard_calls != 1:
                raise ValueError("quota display guard repeated")
            try:
                current = require_server_participant_context(self.verify_session(token))
                if current.participant_id != participant.participant_id:
                    raise ValueError("session changed")
            except (ValueError, PermissionError) as error:
                raise _SessionRequired() from error
            if _review_contract() != contract:
                raise ValueError("quota display contract changed")

        try:
            result = validate_quota_status(self.service.read_for_participant(participant=participant, after_read=after_read))
            if guard_calls != 1 or _review_contract() != contract:
                raise ValueError("quota display guard unconfirmed")
        except _SessionRequired:
            return _response(401, {"code": "session_required"})
        except _RouteNotDeployed:
            return _response(503, {"code": "route_not_deployed"})
        except PermissionError:
            return _response(403, {"code": "member_required"})
        except Exception:
            return _response(503, {"code": "temporarily_unavailable"})
        return _response(200, result)
