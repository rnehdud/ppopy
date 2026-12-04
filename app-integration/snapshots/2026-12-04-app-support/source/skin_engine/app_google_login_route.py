"""Google account binding and bearer rotation for a protected session.

The HTTP handler is deliberately not deployed. The app must first obtain a
protection bearer through the versioned notice/age gate; provider verification
alone never mints a bearer or bypasses that gate.
"""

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


class AppGoogleLoginRoute:
    """Bind a verified Google identity; paired capture also returns signed local ownership."""

    def __init__(
        self,
        *,
        session_verifier: PostgresBearerSessionVerifier,
        google_identity: ProviderIdentityNormalizer,
        accounts: AccountSessionService,
        token_capture=None,
        sdk_owner_signer=None,
    ) -> None:
        self.session_verifier = session_verifier
        self.google_identity = google_identity
        self.accounts = accounts
        self._validate_pair(token_capture, sdk_owner_signer, google_identity)
        self.token_capture = token_capture
        self.sdk_owner_signer = sdk_owner_signer

    def _validate_pair(self, token_capture, sdk_owner_signer, google_identity):
        if token_capture is not None:
            from .app_google_login_token_local import GoogleLoginTokenCaptureLocal
            if type(token_capture) is not GoogleLoginTokenCaptureLocal or token_capture.normalizer is not google_identity:
                raise ValueError("same verified Google original-login capture required")
        if (token_capture is None) != (sdk_owner_signer is None):
            raise ValueError("original Google capture requires its paired native owner signer")
        if sdk_owner_signer is not None:
            from .app_google_sdk_owner_local import GoogleSDKOwnerSignerLocal
            if (type(sdk_owner_signer) is not GoogleSDKOwnerSignerLocal or token_capture is None
                    or sdk_owner_signer.client_id != token_capture.client_id):
                raise ValueError("paired Google grant capture and native owner signer required")

    def handle(self, event: object) -> dict[str, Any]:
        if self.token_capture is not None:
            try:
                with self.token_capture.request_scope():return self._handle(event)
            except Exception:return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code":"temporarily_unavailable"})
        return self._handle(event)

    def _handle(self, event: object) -> dict[str, Any]:
        route = load("app_login_plan")["google_login"]
        if route["runtime_enabled"] is not False:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http = context.get("http") if isinstance(context, dict) else None
        method = http.get("method") if isinstance(http, dict) else None
        if (method != route["method"] or event.get("rawPath") != route["path"]
                or event.get("rawQueryString", "")):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("isBase64Encoded") is True:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})

        headers = event.get("headers")
        if not isinstance(headers, dict):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        auth_values = [value for key, value in headers.items() if str(key).lower() == "authorization"]
        prefix = route["authorization_scheme"] + " "
        token = (auth_values[0][len(prefix):] if len(auth_values) == 1
                 and isinstance(auth_values[0], str) and auth_values[0].startswith(prefix) else "")
        if not _TOKEN.fullmatch(token):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        content_types = [value for key, value in headers.items() if str(key).lower() == "content-type"]
        if len(content_types) != 1 or content_types[0] != "application/json":
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_content_type"})

        body = event.get("body")
        if not isinstance(body, str) or not 1 <= len(body.encode("utf-8")) <= route["max_request_bytes"]:
            return _response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"code": "invalid_body"})
        try:
            payload = parse_auth_json(body)
        except ValueError:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_json"})
        fields = {"id_token"} | ({"authorization_code"} if self.token_capture is not None else set())
        if not isinstance(payload, dict) or set(payload) != fields:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})

        # Authenticate the age/notice-gated bearer before reaching Google's
        # signing-key endpoint or changing the account database.
        try:
            participant = require_server_participant_context(
                self.session_verifier.verify_for_member_login(token)
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            owner = self.sdk_owner_signer.verify_original(self.google_identity, payload["id_token"]) if self.sdk_owner_signer is not None else None
            identity = owner.identity if owner is not None else self.google_identity.verify(payload["id_token"])
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "invalid_google_credential"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        if identity.provider != "google":
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            captured = self.token_capture.capture(identity=identity, authorization_code=payload["authorization_code"],
                participant=participant, current_token=token) if self.token_capture is not None else None
            result = self.accounts.sign_in_and_rotate(
                identity, participant=participant, current_token=token,
                **({"google_token_capture": captured} if captured is not None else {}),
                **({"google_sdk_owner": owner} if owner is not None else {}),
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.FORBIDDEN, {"code": "account_binding_denied"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, {
            "session_token": result["session_token"],
            "expires_at": result["expires_at"],
            **({"native_cleanup_proof": result["native_cleanup_proof"]} if owner is not None else {}),
        })
