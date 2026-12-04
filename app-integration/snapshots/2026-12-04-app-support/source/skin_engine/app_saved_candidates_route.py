"""Account-bound saved-candidates HTTP handler, not attached to a public runtime."""

from __future__ import annotations

import json
import hashlib
import re
from copy import deepcopy
from http import HTTPStatus
from typing import Any, Callable

from .app_participant_context import require_server_participant_context
from .app_saved_candidates import PostgresSavedCandidatesRepository, validate_saved_candidates
from .config_loader import load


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


def _member_contract() -> dict[str, str]:
    privacy = load("beta_privacy")
    return {"age": privacy["age_gate"]["allowed_value"],
            "terms": privacy["notices"]["service_terms"]["version"],
            "privacy": privacy["notices"]["general_personal_information"]["version"]}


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


class AppSavedCandidatesRoute:
    """Read or revise the authenticated member's saved product candidates only."""

    def __init__(self, *, verify_session: Callable[[str], object], repository: PostgresSavedCandidatesRepository) -> None:
        self.verify_session = verify_session
        self.repository = repository

    def handle(self, event: object) -> dict[str, Any]:
        http = deepcopy(load("miray_navigation")["saved_candidates_http"])
        contract = json.dumps(http, sort_keys=True, separators=(",", ":"), allow_nan=False)
        member_contract = _member_contract()
        if http["runtime_enabled"] is not False:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http_context = context.get("http") if isinstance(context, dict) else None
        method = http_context.get("method") if isinstance(http_context, dict) else None
        if (method not in ("GET", "PUT") or event.get("rawPath") != http["path"]
                or event.get("rawQueryString", "") != ""
                or event.get("queryStringParameters") not in (None, {})):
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
            try:
                size = len(body.encode("utf-8")) if isinstance(body, str) else 0
            except UnicodeEncodeError:
                return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_body"})
            if not 1 <= size <= int(http["max_request_bytes"]):
                return _response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"code": "invalid_body"})
            try:
                payload = json.loads(body, object_pairs_hook=_unique_object)
            except (ValueError, RecursionError):
                return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_json"})
            if not isinstance(payload, dict) or set(payload) != {"expected_revision", "candidates"}:
                return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
            revision = payload["expected_revision"]
            if type(revision) is not int or revision < 0:
                return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_candidates"})
            try:
                candidates = validate_saved_candidates(payload["candidates"])
            except ValueError:
                return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_candidates"})

        try:
            participant = require_server_participant_context(self.verify_session(token))
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            def require_contract():
                current = json.dumps(load("miray_navigation")["saved_candidates_http"],
                                     sort_keys=True, separators=(",", ":"), allow_nan=False)
                if current != contract or _member_contract() != member_contract:
                    raise RuntimeError("current exact saved candidates contract required")
            guard_calls = 0
            def projection_guard(phase: int):
                nonlocal guard_calls
                if phase != guard_calls:
                    raise RuntimeError("ordered saved candidates projection guards required")
                guard_calls += 1
                if guard_calls > 2:
                    raise RuntimeError("two saved candidates projection guards required")
                require_contract()
                try:
                    current = require_server_participant_context(self.verify_session(token))
                    if current.participant_id != participant.participant_id:
                        raise ValueError("member changed")
                except (ValueError, PermissionError) as error:
                    raise _SessionChanged() from error
                require_contract()
            require_contract()
            result = (self.repository.read(participant=participant, before_projection=lambda: projection_guard(0),
                                           after_projection=lambda: projection_guard(1)) if method == "GET"
                      else self.repository.save(participant=participant, candidates=candidates,
                                                expected_revision=revision,
                                                before_write=lambda: projection_guard(0),
                                                before_commit=require_contract,
                                                expected_session_digest=hashlib.sha256(token.encode("utf-8")).hexdigest()))
            if guard_calls != (2 if method == "GET" else 1):
                raise RuntimeError("exact saved candidates authority guards required")
            require_contract()
        except _SessionChanged:
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except ValueError as error:
            if str(error) == "saved candidates revision conflict":
                return _response(HTTPStatus.CONFLICT, {"code": "revision_conflict"})
            if str(error) == "member access required":
                return _response(HTTPStatus.FORBIDDEN, {"code": "member_required"})
            return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_candidates"})
        except PermissionError:
            return _response(HTTPStatus.FORBIDDEN, {"code": "member_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, result)
