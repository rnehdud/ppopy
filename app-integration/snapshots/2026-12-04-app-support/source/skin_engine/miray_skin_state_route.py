"""Fail-closed HTTP composition seam for sensitive skin-state writes.

The route is not attached to Lambda or API Gateway.  A future deployment must
inject a bearer-session verifier, a separate sensitive-consent verifier and an
encrypted repository; client JSON cannot issue any of those capabilities.
"""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from typing import Any, Callable

from . import config_loader
from .app_participant_context import require_server_participant_context
from .miray_skin_state import PostgresSkinStateRepository, home_task_for_skin_state, validate_skin_state


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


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


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


class MiraySkinStateRoute:
    def __init__(
        self,
        *,
        verify_session: Callable[[str], object],
        verify_sensitive_consent: Callable[[object], object],
        repository: PostgresSkinStateRepository,
    ):
        self.verify_session = verify_session
        self.verify_sensitive_consent = verify_sensitive_consent
        self.repository = repository

    def _route_available(self,config):
        return config["runtime_enabled"] is False and config["http"]["runtime_enabled"] is False

    def handle(self, event: object) -> dict[str, Any]:
        config = config_loader.load("miray_skin_state")
        http = config["http"]
        if not self._route_available(config):
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http_context = context.get("http") if isinstance(context, dict) else None
        method = http_context.get("method") if isinstance(http_context, dict) else None
        if method != http["method"] or event.get("rawPath") != http["path"] or event.get("rawQueryString", ""):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("isBase64Encoded", False) is not False:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_body"})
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
        body = event.get("body")
        try:
            body_size = len(body.encode("utf-8")) if isinstance(body, str) else 0
        except UnicodeEncodeError:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_body"})
        if not 1 <= body_size <= int(http["max_request_bytes"]):
            return _response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"code": "invalid_body"})
        try:
            payload = json.loads(body, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_json"})
        if not isinstance(payload, dict) or set(payload) != {"skin_state"}:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
        try:
            participant = require_server_participant_context(self.verify_session(token))
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            sensitive_consent = self.verify_sensitive_consent(participant)
        except (PermissionError, ValueError):
            return _response(HTTPStatus.FORBIDDEN, {"code": "consent_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            normalized = validate_skin_state(payload["skin_state"])
            task = home_task_for_skin_state(normalized)
            result = self.repository.save(
                normalized,
                participant=participant,
                sensitive_consent=sensitive_consent,
            )
        except PermissionError:
            return _response(HTTPStatus.FORBIDDEN, {"code": "consent_required"})
        except ValueError:
            return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "invalid_skin_state"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        if not isinstance(result, dict) or set(result) != {"saved"} or result["saved"] is not True:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        # A completed write cannot be undone by a late failed verification.
        # Withhold its success/hint instead of releasing a stale authorized ack.
        try:
            current_participant = require_server_participant_context(self.verify_session(token))
            if current_participant.participant_id != participant.participant_id:
                raise PermissionError("session binding changed")
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            self.verify_sensitive_consent(current_participant)
        except (PermissionError, ValueError):
            return _response(HTTPStatus.FORBIDDEN, {"code": "consent_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        # Only the neutral task selected from validated input crosses this boundary.
        # Never echo repository metadata or plaintext state in the response.
        return _response(HTTPStatus.OK, {"saved": True, "home_tasks": [task] if task else []})
