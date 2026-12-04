"""Disabled Naver access-token login seam for an existing protection session."""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from typing import Any

from .app_account_session import AccountSessionService
from .app_auth_json import parse_auth_json
from .app_participant_context import require_server_participant_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_server_verifiers import PostgresBearerSessionVerifier
from .config_loader import load


_BEARER = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


def _response(status: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": int(status),
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
        "body": json.dumps(payload, separators=(",", ":")),
        "isBase64Encoded": False,
    }


class AppNaverLoginRoute:
    """Verify the current member bearer before Naver profile or account write."""

    def __init__(
        self, *, session_verifier: PostgresBearerSessionVerifier,
        naver_identity: ProviderIdentityNormalizer,
        accounts: AccountSessionService,
    ):
        self.session_verifier = session_verifier
        self.naver_identity = naver_identity
        self.accounts = accounts

    def handle(self, event: object) -> dict[str, Any]:
        route = load("app_login_plan")["naver_login"]
        if route["runtime_enabled"] is not False:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http = context.get("http") if isinstance(context, dict) else None
        if (not isinstance(http, dict) or http.get("method") != route["method"]
                or event.get("rawPath") != route["path"] or event.get("rawQueryString", "")):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("isBase64Encoded") is True:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        headers = event.get("headers")
        if not isinstance(headers, dict):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        authorization = [value for key, value in headers.items() if str(key).lower() == "authorization"]
        prefix = route["authorization_scheme"] + " "
        token = (authorization[0][len(prefix):] if len(authorization) == 1
                 and isinstance(authorization[0], str) and authorization[0].startswith(prefix) else "")
        if not _BEARER.fullmatch(token):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        content_types = [value for key, value in headers.items() if str(key).lower() == "content-type"]
        if content_types != ["application/json"]:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_content_type"})
        body = event.get("body")
        if not isinstance(body, str) or not 1 <= len(body.encode("utf-8")) <= route["max_request_bytes"]:
            return _response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"code": "invalid_body"})
        try:
            payload = parse_auth_json(body)
        except ValueError:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_json"})
        if not isinstance(payload, dict) or set(payload) != {"access_token"}:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
        try:
            participant = require_server_participant_context(
                self.session_verifier.verify_for_member_login(token)
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            identity = self.naver_identity.verify(payload["access_token"])
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "invalid_naver_credential"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        if identity.provider != "naver":
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            result = self.accounts.sign_in_and_rotate(
                identity, participant=participant, current_token=token,
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.FORBIDDEN, {"code": "account_binding_denied"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, {
            "session_token": result["session_token"],
            "expires_at": result["expires_at"],
        })
