"""Verify Naver access tokens with the registered application's profile API.

The client secret is injected at runtime, never loaded from source configuration.
Only the per-application stable user ID leaves this verifier.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import re
from typing import Any

import requests

from .config_loader import load


_PROFILE_URL = "https://openapi.naver.com/v1/nid/me"
_ACCESS_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{20,2048}\Z")
_SUBJECT = re.compile(r"[A-Za-z0-9_-]{1,256}\Z")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate Naver response field")
        result[key] = value
    return result


class NaverAccessTokenVerifier:
    """Accept a Naver token only with our own client ID and injected secret."""

    @classmethod
    def from_config(
        cls, *, client_secret: str, request: Callable[..., Any] = requests.get,
    ) -> "NaverAccessTokenVerifier":
        client_id = load("app_login_plan")["naver_login"]["server_client_id"]
        return cls(client_id=client_id, client_secret=client_secret, request=request)

    def __init__(
        self, *, client_id: str, client_secret: str,
        request: Callable[..., Any] = requests.get,
    ):
        if not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", client_id):
            raise ValueError("trusted Naver client ID required")
        if (not isinstance(client_secret, str) or not 8 <= len(client_secret) <= 512
                or not client_secret.isascii() or any(ch.isspace() for ch in client_secret)):
            raise ValueError("runtime Naver client secret required")
        if not callable(request):
            raise ValueError("Naver profile request required")
        self._client_id = client_id
        self._client_secret = client_secret
        self._request = request

    def __call__(self, credential: object) -> str:
        if not isinstance(credential, str) or not _ACCESS_TOKEN.fullmatch(credential):
            raise PermissionError("invalid Naver access token")
        try:
            response = self._request(
                _PROFILE_URL,
                headers={
                    "Authorization": f"Bearer {credential}",
                    "X-Naver-Client-Id": self._client_id,
                    "X-Naver-Client-Secret": self._client_secret,
                    "Accept": "application/json",
                },
                timeout=3, allow_redirects=False,
            )
        except Exception:
            raise RuntimeError("Naver token validation unavailable") from None
        if len(response.content) > 65536:
            raise RuntimeError("Naver token validation unavailable")
        if response.status_code == 401:
            raise PermissionError("invalid Naver access token")
        if response.status_code != 200:
            raise RuntimeError("Naver token validation unavailable")
        try:
            profile = json.loads(response.content, object_pairs_hook=_unique_object)
        except (json.JSONDecodeError, ValueError, UnicodeError) as exc:
            raise RuntimeError("Naver token validation unavailable") from exc
        if (not isinstance(profile, dict) or profile.get("resultcode") != "00"
                or profile.get("message") != "success"
                or not isinstance(profile.get("response"), dict)):
            raise PermissionError("invalid Naver access token")
        subject = profile["response"].get("id")
        if not isinstance(subject, str) or not _SUBJECT.fullmatch(subject):
            raise PermissionError("invalid Naver access token")
        return subject
