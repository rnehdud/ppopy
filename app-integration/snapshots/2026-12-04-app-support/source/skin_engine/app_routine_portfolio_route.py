"""Account-bound portfolio HTTP handler, not attached to a public runtime."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from http import HTTPStatus
from typing import Any, Callable

from .config_loader import load
from .app_participant_context import require_server_participant_context
from .app_routine_portfolio import PostgresRoutinePortfolioRepository, validate_portfolio, legacy_portfolio_envelope


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


class _SessionChanged(Exception):
    pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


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


class AppRoutinePortfolioRoute:
    """Use a verified session to read or revise the current account's portfolio."""

    def __init__(
        self,
        *,
        verify_session: Callable[[str], object],
        repository: PostgresRoutinePortfolioRepository,
    ) -> None:
        self.verify_session = verify_session
        self.repository = repository

    def handle(self, event: object) -> dict[str, Any]:
        http = deepcopy(load("miray_navigation")["portfolio_http"])
        contract = json.dumps(http, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if http["runtime_enabled"] is not False:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http_context = context.get("http") if isinstance(context, dict) else None
        method = http_context.get("method") if isinstance(http_context, dict) else None
        if (
            method not in {"GET", "PUT"}
            or event.get("rawPath") != http["path"]
            or event.get("rawQueryString", "")
            or event.get("queryStringParameters") not in (None, {})
        ):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("isBase64Encoded", False) is not False:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        headers = event.get("headers")
        if not isinstance(headers, dict):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        authorizations = [value for key, value in headers.items() if str(key).lower() == "authorization"]
        authorization = authorizations[0] if len(authorizations) == 1 else ""
        prefix = http["authorization_scheme"] + " "
        token = authorization[len(prefix):] if isinstance(authorization, str) and authorization.startswith(prefix) else ""
        if not _TOKEN.fullmatch(token):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})

        body = event.get("body")
        if method == "GET" and body not in (None, ""):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        if method == "PUT":
            content_types = [value for key, value in headers.items() if str(key).lower() == "content-type"]
            if content_types != ["application/json"]:
                return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
            if not isinstance(body, str) or not 1 <= len(body.encode("utf-8")) <= int(http["max_request_bytes"]):
                return _response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"code": "invalid_body"})
            try:
                payload = json.loads(body, object_pairs_hook=_unique_object)
            except ValueError:
                return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_json"})
            if not isinstance(payload, dict) or set(payload) != {"expected_revision", "portfolio"}:
                return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
            revision = payload["expected_revision"]
            if type(revision) is not int or revision < 0:
                return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_portfolio"})
            try:
                portfolio = validate_portfolio(payload["portfolio"])
            except ValueError:
                return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_portfolio"})

        try:
            participant = require_server_participant_context(self.verify_session(token))
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            def require_contract():
                current = json.dumps(load("miray_navigation")["portfolio_http"],
                    sort_keys=True, separators=(",", ":"), allow_nan=False)
                if current != contract:
                    raise RuntimeError("current exact portfolio contract required")
            guard_calls = 0
            def before_projection():
                nonlocal guard_calls
                guard_calls += 1
                if guard_calls != 1:
                    raise RuntimeError("one portfolio projection guard required")
                require_contract()
                try:
                    current = require_server_participant_context(self.verify_session(token))
                    if current.participant_id != participant.participant_id:
                        raise ValueError("member changed")
                except (ValueError, PermissionError) as error:
                    raise _SessionChanged() from error
                require_contract()
            require_contract()
            result = (
                self.repository.read(participant=participant, before_projection=before_projection)
                if method == "GET"
                else self.repository.save(participant=participant, portfolio=portfolio, expected_revision=revision,
                    before_write=before_projection, before_commit=require_contract,
                    expected_session_digest=hashlib.sha256(token.encode("utf-8")).hexdigest())
            )
            if guard_calls != 1:
                raise RuntimeError("one portfolio projection guard required")
            require_contract()
        except _SessionChanged:
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except ValueError as error:
            if str(error) in ("portfolio revision conflict", "weekly plan requires current app"):
                return _response(HTTPStatus.CONFLICT, {"code": "revision_conflict"})
            if str(error) == "member access required":
                return _response(HTTPStatus.FORBIDDEN, {"code": "member_required"})
            return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_portfolio"})
        except PermissionError:
            return _response(HTTPStatus.FORBIDDEN, {"code": "member_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        accepts=[v for k,v in headers.items() if str(k).lower()=='accept']
        if accepts != [load('routine_weekly_schedule')['accept']]:
            result=legacy_portfolio_envelope(result)
        return _response(HTTPStatus.OK, result)
