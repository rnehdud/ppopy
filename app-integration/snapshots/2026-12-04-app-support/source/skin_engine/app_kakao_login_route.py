"""Disabled Kakao access-token login seam for an existing protection session."""

from __future__ import annotations

import json
import hmac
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


class AppKakaoLoginRoute:
    """Check the current age/notice bearer before Kakao token-info or account write."""

    def __init__(
        self, *, session_verifier: PostgresBearerSessionVerifier,
        kakao_identity: ProviderIdentityNormalizer,
        accounts: AccountSessionService,
        token_capture=None,
        sdk_owner_signer=None,
    ):
        self.session_verifier = session_verifier
        self.kakao_identity = kakao_identity
        self.accounts = accounts
        self._validate_pair(token_capture,sdk_owner_signer,kakao_identity,accounts)
        self.token_capture,self.sdk_owner_signer=token_capture,sdk_owner_signer

    def _validate_pair(self,token_capture,sdk_owner_signer,kakao_identity,accounts):
        if (token_capture is None)!=(sdk_owner_signer is None):
            raise ValueError('paired original Kakao capture and SDK signer required')
        if token_capture is not None:
            from .app_kakao_admin_target_local import KakaoAdminTargetCaptureLocal
            from .app_kakao_sdk_owner_local import KakaoSDKOwnerSignerLocal
            if (type(token_capture) is not KakaoAdminTargetCaptureLocal
                    or type(sdk_owner_signer) is not KakaoSDKOwnerSignerLocal
                    or type(kakao_identity) is not ProviderIdentityNormalizer
                    or kakao_identity._provider!='kakao'
                    or token_capture.verifier is not kakao_identity._verify_credential
                    or token_capture._context is not sdk_owner_signer._context
                    or (token_capture._context is not None and accounts.repository.execute!=token_capture._source_db.execute)
                    or not hmac.compare_digest(token_capture.reference_key,kakao_identity._reference_key)):
                raise ValueError('same original Kakao verifier and reference key required')

    def _owner_requested(self,payload):return 'native_owner_proof_version' in payload

    def _owner_contract_version(self):return load('app_kakao_sdk_owner_local')['session_vault_contract_version']

    def _account_owner(self):return self.sdk_owner_signer

    def handle(self, event: object) -> dict[str, Any]:
        if self.token_capture is not None:
            try:
                with self.token_capture.request_scope():return self._handle(event)
            except Exception:return _response(HTTPStatus.SERVICE_UNAVAILABLE,{'code':'temporarily_unavailable'})
        return self._handle(event)

    def _handle(self,event:object)->dict[str,Any]:
        route = load("app_login_plan")["kakao_login"]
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
        if not isinstance(payload, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
        owner_requested=self._owner_requested(payload)
        fields={'access_token'}|({'native_owner_proof_version'} if owner_requested else set())
        if (set(payload)!=fields or (owner_requested and (self.token_capture is None
                or payload.get('native_owner_proof_version')!=self._owner_contract_version()))):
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
            captured=(self.token_capture.capture(access_token=payload['access_token'],participant=participant,
                current_token=token) if self.token_capture is not None else None)
            identity = captured.identity if captured is not None else self.kakao_identity.verify(payload["access_token"])
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "invalid_kakao_credential"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        if identity.provider != "kakao":
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        try:
            result = self.accounts.sign_in_and_rotate(
                identity, participant=participant, current_token=token,
                **({'kakao_target_capture':captured} if captured is not None else {}),
                **({'kakao_sdk_owner':self._account_owner()} if owner_requested else {}),
            )
        except (PermissionError, ValueError):
            return _response(HTTPStatus.FORBIDDEN, {"code": "account_binding_denied"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, {
            "session_token": result["session_token"],
            "expires_at": result["expires_at"],
            **({'native_cleanup_proof':result['native_cleanup_proof']} if owner_requested else {}),
        })
