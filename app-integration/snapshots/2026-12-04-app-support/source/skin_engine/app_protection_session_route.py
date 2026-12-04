"""Disabled app-only HTTP seam for age/notice-gated protection sessions."""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from typing import Any
from urllib.parse import urlsplit

from .app_protection_session import PostgresAppProtectionSessionIssuer
from .app_protection_issue_limit import PostgresAppProtectionIssueGate
from .app_auth_json import parse_auth_json
from .config_loader import load
from .app_signup_notices import required_signup_versions


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


def _published_notices_ready(disclosure: dict[str, Any], policy: dict[str, Any]) -> bool:
    try:
        required = required_signup_versions(policy, load("app_login_plan")["protection_session"]["required_notice_keys"])
    except (ValueError, KeyError, TypeError):
        return False
    if disclosure.get("publication_status") != "FINAL":
        return False
    origin = disclosure.get("first_party_origin")
    if not isinstance(origin, str):
        return False
    parsed_origin = urlsplit(origin)
    if (parsed_origin.scheme != "https" or not parsed_origin.netloc or parsed_origin.path
            or parsed_origin.query or parsed_origin.fragment or parsed_origin.username or parsed_origin.password):
        return False
    urls = disclosure.get("public_urls")
    versions = disclosure.get("required_notice_versions")
    if not isinstance(urls, dict) or not isinstance(versions, dict):
        return False
    for key, version in required.items():
        url_key = "service_terms" if key == "service_terms" else "privacy_policy"
        if versions.get(key) != version:
            return False
        value = urls.get(url_key)
        if not isinstance(value, str):
            return False
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or f"{parsed.scheme}://{parsed.netloc}" != origin
                or parsed.path in ("", "/") or parsed.query or parsed.fragment
                or parsed.username or parsed.password):
            return False
    return True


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


class AppProtectionSessionRoute:
    def __init__(self, *, issuer: PostgresAppProtectionSessionIssuer,
                 rate_gate: PostgresAppProtectionIssueGate | None = None) -> None:
        self.issuer = issuer
        self.rate_gate = rate_gate

    def handle(self, event: object) -> dict[str, Any]:
        route = load("app_login_plan")["protection_session"]
        if route["runtime_enabled"] is not False:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "route_not_deployed"})
        if not isinstance(event, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        context = event.get("requestContext")
        http = context.get("http") if isinstance(context, dict) else None
        method = http.get("method") if isinstance(http, dict) else None
        if method != route["method"] or event.get("rawPath") != route["path"] or event.get("rawQueryString", ""):
            return _response(HTTPStatus.NOT_FOUND, {"code": "not_found"})
        if event.get("isBase64Encoded") is True:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_request"})
        headers = event.get("headers")
        if not isinstance(headers, dict):
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_content_type"})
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
        if not isinstance(payload, dict) or set(payload) != {"schema_version", "age_gate", "accepted_notices"}:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "invalid_contract"})
        if payload["schema_version"] != route["schema_version"]:
            return _response(HTTPStatus.BAD_REQUEST, {"code": "unsupported_schema"})
        policy = load("beta_privacy")
        if not _published_notices_ready(load("app_public_disclosure"), policy):
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "notices_unavailable"})
        if payload["age_gate"] != policy["age_gate"]["allowed_value"]:
            code = HTTPStatus.FORBIDDEN if payload["age_gate"] == policy["age_gate"]["blocked_value"] else HTTPStatus.UNPROCESSABLE_ENTITY
            return _response(code, {"code": "age_confirmation_required"})
        expected = required_signup_versions(policy, route["required_notice_keys"])
        if payload["accepted_notices"] != expected:
            return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "required_consent_missing"})
        source_ip = http.get("sourceIp") if isinstance(http, dict) else None
        if not isinstance(source_ip, str) or self.rate_gate is None:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "issue_limit_unavailable"})
        try:
            if not self.rate_gate.allow(source_ip):
                return _response(HTTPStatus.TOO_MANY_REQUESTS, {"code": "issue_limit_exceeded"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "issue_limit_unavailable"})
        try:
            result = self.issuer.issue(age_gate=payload["age_gate"], accepted_notices=expected)
            if (not isinstance(result, dict)
                    or not isinstance(result.get("session_token"), str)
                    or not _TOKEN.fullmatch(result["session_token"])
                    or not isinstance(result.get("expires_at"), str)
                    or not result["expires_at"].endswith("Z")):
                raise RuntimeError("invalid protection session receipt")
        except ValueError:
            return _response(HTTPStatus.UNPROCESSABLE_ENTITY, {"code": "required_consent_missing"})
        except Exception:
            return _response(HTTPStatus.SERVICE_UNAVAILABLE, {"code": "temporarily_unavailable"})
        return _response(HTTPStatus.CREATED, {
            "session_token": result["session_token"],
            "expires_at": result["expires_at"],
        })
