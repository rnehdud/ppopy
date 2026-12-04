"""Read-only member-session restoration seam for a disabled future route."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from http import HTTPStatus
from typing import Any, Callable

from .app_account_access import AccountAccessService, _require_server_sensitive_consent_context
from .app_participant_context import require_server_participant_context
from .config_loader import load
from .app_signup_notices import history_signup_binding
from .app_server_verifiers import PostgresBearerSessionRevoker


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


class AppSessionRestoreRoute:
    """Confirm an active account session without exposing internal references."""

    def __init__(
        self,
        *,
        verify_session: Callable[[str], object],
        access: AccountAccessService,
        verify_sensitive_consent: Callable[[object], object] | None = None,
    ) -> None:
        self.verify_session = verify_session
        self.access = access
        self.verify_sensitive_consent = verify_sensitive_consent

    def handle(self, event: object) -> dict[str, Any]:
        return checked_session_response(event, self._verify_authority)

    def _verify_authority(self, token, expected_member, require_contract):
        participant = require_server_participant_context(self.verify_session(token))
        requirement = self.access.requirement("catalog_browse", participant=participant)
        if requirement != "available":
            raise ValueError("member access required")
        account_ref = self.access.accounts.account_for_participant(participant_id=participant.participant_id)
        if self.verify_sensitive_consent is None:
            raise RuntimeError("sensitive consent verifier missing")
        consent = _require_server_sensitive_consent_context(self.verify_sensitive_consent(participant))
        consent.require_participant(participant.participant_id)
        require_contract()
        # Capabilities are ephemeral; recheck the backing notices/account.
        binding=history_signup_binding(load("app_history_consent"),load("beta_privacy"),
            load("app_login_plan")["protection_session"]["required_notice_keys"])
        check=self.access.verify_notice_acceptance if binding and binding[0]=="sensitive_information" else self.access.sensitive_context
        check(participant=participant, sensitive_consent=consent)
        current = require_server_participant_context(self.verify_session(token))
        if current.participant_id != participant.participant_id:
            raise ValueError("original session participant required")
        require_contract()
        consent = _require_server_sensitive_consent_context(self.verify_sensitive_consent(current))
        consent.require_participant(participant.participant_id)
        check(participant=current, sensitive_consent=consent)
        # Notice/account rechecks do not check token_digest. Confirm the
        # presented bearer again after those reads, before publishing.
        current = require_server_participant_context(self.verify_session(token))
        if current.participant_id != participant.participant_id:
            raise ValueError("original session participant required")
        if self.access.accounts.account_for_participant(participant_id=current.participant_id) != account_ref:
            raise ValueError("original session account binding required")
        require_contract()


class SessionDatabaseResuming(RuntimeError):
    """A read-only receipt could not start because the database is waking up."""


def checked_session_response(event, verify_authority):
    """Shared request validation and response; authority stays server-side."""
    route = deepcopy(load("app_login_plan")["session_restore"])

    def member_contract() -> dict[str, Any]:
        privacy = load("beta_privacy")
        keys=load("app_login_plan")["protection_session"]["required_notice_keys"]
        return {
            "age_gate": privacy["age_gate"]["allowed_value"],
            "notices": {key: privacy["notices"][key]["version"] for key in (
                "service_terms", "general_personal_information", "sensitive_information",
            )},
            "required_notice_keys": keys,
            "signup_history_binding": history_signup_binding(load("app_history_consent"),privacy,keys),
        }
    try:
        expected_member = member_contract()
    except Exception:
        return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
    contract = json.dumps(route, sort_keys=True, separators=(",", ":"), allow_nan=False)

    def require_contract() -> None:
        current = json.dumps(load("app_login_plan")["session_restore"],
            sort_keys=True, separators=(",", ":"), allow_nan=False)
        if current != contract or member_contract() != expected_member:
            raise RuntimeError("current exact session restore contract required")
    if route["runtime_enabled"] is not False:
        return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
    if not isinstance(event, dict):
        return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
    context = event.get("requestContext")
    http = context.get("http") if isinstance(context, dict) else None
    method = http.get("method") if isinstance(http, dict) else None
    if (method != route["method"] or event.get("rawPath") != route["path"]
            or event.get("rawQueryString", "") or event.get("queryStringParameters") not in (None, {})):
        return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
    if event.get("body") not in (None, "") or event.get("isBase64Encoded", False) is not False:
        return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
    headers = event.get("headers")
    if not isinstance(headers, dict):
        return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
    authorizations = [value for key, value in headers.items() if str(key).lower() == "authorization"]
    authorization = authorizations[0] if len(authorizations) == 1 else ""
    prefix = route["authorization_scheme"] + " "
    token = authorization[len(prefix):] if isinstance(authorization, str) and authorization.startswith(prefix) else ""
    if not _TOKEN.fullmatch(token):
        return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
    try:
        verify_authority(token, expected_member, require_contract)
    except SessionDatabaseResuming:
        return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "session_database_resuming"})
    except (PermissionError, ValueError):
        return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
    except Exception:
        return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
    return _response(HTTPStatus.OK, {
        "active": True,
        "sensitive_notice_version": expected_member["notices"]["sensitive_information"],
    })


class AppSessionLogoutRoute:
    """Revoke the presented bearer only; preserve account and participant data."""

    def __init__(self, *, revoker: PostgresBearerSessionRevoker) -> None:
        self.revoker = revoker

    def handle(self, event: object) -> dict[str, Any]:
        route = load("app_login_plan")["session_logout"]
        if route["runtime_enabled"] is not False:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http = context.get("http") if isinstance(context, dict) else None
        method = http.get("method") if isinstance(http, dict) else None
        if (method != route["method"] or event.get("rawPath") != route["path"]
                or event.get("rawQueryString", "") != ""
                or event.get("queryStringParameters") not in (None, {})):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("body") not in (None, "") or event.get("isBase64Encoded", False) is not False:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        headers = event.get("headers")
        if not isinstance(headers, dict):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        authorizations = [value for key, value in headers.items() if str(key).lower() == "authorization"]
        prefix = route["authorization_scheme"] + " "
        token = (authorizations[0][len(prefix):] if len(authorizations) == 1
                 and isinstance(authorizations[0], str) and authorizations[0].startswith(prefix) else "")
        if not _TOKEN.fullmatch(token):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        try:
            self.revoker.revoke(token)
        except (PermissionError, ValueError):
            return _response(HTTPStatus.UNAUTHORIZED, {"code": "session_required"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.OK, {"revoked": True})
