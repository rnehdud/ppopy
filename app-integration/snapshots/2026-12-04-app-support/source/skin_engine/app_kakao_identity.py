"""Verify an opaque Kakao access token against Kakao's fixed token-info API.

OpenID Connect is disabled for this app. The server requires Kakao's app ID
and a positive remaining token lifetime, then returns only the service user ID.
No profile, email, or user-provided app identifier is read or persisted here.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import re
from typing import Any

import requests

from .config_loader import load


_TOKEN_INFO_URL = "https://kapi.kakao.com/v1/user/access_token_info"
_ACCESS_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{20,2048}\Z")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate Kakao response field")
        result[key] = value
    return result


class KakaoAccessTokenVerifier:
    """Return only the stable Kakao user ID for a token from our exact app."""

    @classmethod
    def from_config(
        cls, *, request: Callable[..., Any] = requests.get,
    ) -> "KakaoAccessTokenVerifier":
        app_id = load("app_login_plan")["kakao_login"]["expected_app_id"]
        return cls(expected_app_id=app_id, request=request)

    def __init__(self, *, expected_app_id: int, request: Callable[..., Any] = requests.get):
        if type(expected_app_id) is not int or expected_app_id <= 0:
            raise ValueError("trusted Kakao app ID required")
        if not callable(request):
            raise ValueError("Kakao token-info request required")
        self._app_id = expected_app_id
        self._request = request

    def __call__(self, credential: object) -> str:
        if not isinstance(credential, str) or not _ACCESS_TOKEN.fullmatch(credential):
            raise PermissionError("invalid Kakao access token")
        try:
            response = self._request(
                _TOKEN_INFO_URL,
                headers={"Authorization": f"Bearer {credential}", "Accept": "application/json"},
                timeout=3, allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise RuntimeError("Kakao token validation unavailable") from exc
        except Exception as exc:
            raise RuntimeError("Kakao token validation unavailable") from exc
        if len(response.content) > 65536:
            raise RuntimeError("Kakao token validation unavailable")
        if response.status_code in (401, 403):
            raise PermissionError("invalid Kakao access token")
        try:
            info = json.loads(response.content, object_pairs_hook=_unique_object)
        except (json.JSONDecodeError, ValueError, UnicodeError) as exc:
            raise RuntimeError("Kakao token validation unavailable") from exc
        if response.status_code == 400 and isinstance(info, dict) and info.get("code") in (-2, -401):
            raise PermissionError("invalid Kakao access token")
        if response.status_code != 200:
            # Kakao documents -1 as a transient platform failure. Neither a
            # platform error nor an unfamiliar response authenticates anyone.
            raise RuntimeError("Kakao token validation unavailable")
        if not isinstance(info, dict):
            raise PermissionError("invalid Kakao access token")
        app_id, subject, expires_in = (info.get("app_id"), info.get("id"), info.get("expires_in"))
        if (type(app_id) is not int or app_id != self._app_id
                or type(subject) is not int or subject <= 0
                or type(expires_in) is not int or expires_in <= 0):
            raise PermissionError("invalid Kakao access token")
        return str(subject)
