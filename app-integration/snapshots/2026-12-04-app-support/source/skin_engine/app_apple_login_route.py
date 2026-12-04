"""Disabled Apple challenge and login HTTP seams for a protected app session."""

from __future__ import annotations

from collections.abc import Callable
import json
import re
from http import HTTPStatus
from typing import Any

from .app_account_session import AccountSessionService
from .app_auth_json import parse_auth_json
from .app_apple_nonce import PostgresAppleLoginNonce
from .app_participant_context import require_server_participant_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_server_verifiers import PostgresBearerSessionVerifier
from .config_loader import load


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
        "body": json.dumps(payload, separators=(",", ":")),
        "isBase64Encoded": False,
    }


def _read_request(event: object, path: str) -> tuple[str, object] | dict[str, Any]:
    route = load("app_login_plan")["apple_login"]
    if route["runtime_enabled"] is not False:
        return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
    if not isinstance(event, dict):
        return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
    context = event.get("requestContext")
    http = context.get("http") if isinstance(context, dict) else None
    if (not isinstance(http, dict) or http.get("method") != route["method"]
            or event.get("rawPath") != path or event.get("rawQueryString", "")):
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
    if not _TOKEN.fullmatch(token):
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
    if not isinstance(payload, dict):
        return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
    return token, payload


class AppAppleChallengeRoute:
    """Issue a short-lived nonce only to an existing age/notice-gated bearer."""

    def __init__(self, *, session_verifier: PostgresBearerSessionVerifier,
                 challenges: PostgresAppleLoginNonce):
        self.session_verifier = session_verifier
        self.challenges = challenges

    def handle(self, event: object) -> dict[str, Any]:
        parsed = _read_request(event, load("app_login_plan")["apple_login"]["challenge_path"])
        if isinstance(parsed, dict):
            return parsed
        token, payload = parsed
        if payload:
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
            result = self.challenges.issue(participant=participant, current_token=token)
        except ValueError:
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.CREATED, result)


class AppAppleLoginRoute:
    """Validate a session-bound challenge before verifying the Apple ID token."""

    def __init__(
        self, *, session_verifier: PostgresBearerSessionVerifier,
        challenges: PostgresAppleLoginNonce,
        apple_identity_factory: Callable[[str], ProviderIdentityNormalizer],
        accounts: AccountSessionService,
        token_capture=None,
    ):
        self.session_verifier = session_verifier
        self.challenges = challenges
        self.apple_identity_factory = apple_identity_factory
        self.accounts = accounts
        self._validate_capture(token_capture)
        self.token_capture = token_capture

    def _validate_capture(self,token_capture):
        if token_capture is not None:
            from .app_apple_login_token_local import AppleLoginTokenCaptureLocal
            if type(token_capture) is not AppleLoginTokenCaptureLocal:
                raise ValueError('typed original TEST Apple capture required')

    def handle(self, event: object) -> dict[str, Any]:
        if self.token_capture is not None:
            with self.token_capture.request_scope():return self._handle(event)
        return self._handle(event)

    def _handle(self, event: object) -> dict[str, Any]:
        parsed = _read_request(event, load("app_login_plan")["apple_login"]["path"])
        if isinstance(parsed, dict):
            return parsed
        token, payload = parsed
        fields = {"id_token", "nonce"} | ({"authorization_code"} if self.token_capture is not None else set())
        if set(payload) != fields:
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
            expected_nonce = self.challenges.require(
                participant=participant, current_token=token, nonce=payload["nonce"],
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "invalid_apple_challenge"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            identity = self.apple_identity_factory(expected_nonce).verify(payload["id_token"])
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "invalid_apple_credential"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        if identity.provider != "apple":
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            captured = self.token_capture.capture(identity=identity, authorization_code=payload["authorization_code"],
                nonce=expected_nonce, participant=participant, current_token=token) if self.token_capture is not None else None
            result = self.accounts.sign_in_and_rotate(
                identity, participant=participant, current_token=token, apple_nonce=expected_nonce,
                **({"apple_token_capture": captured} if captured is not None else {}),
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.FORBIDDEN, {"code": "account_binding_denied"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, {
            "session_token": result["session_token"],
            "expires_at": result["expires_at"],
        })
