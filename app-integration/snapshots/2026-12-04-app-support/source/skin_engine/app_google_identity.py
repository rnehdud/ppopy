"""Verify a Google Sign-In ID token before account identity normalization.

The expected OAuth audience comes from trusted server configuration. This
module does not accept an audience from a client request, create a session, or
enable the disabled login route.
"""

from __future__ import annotations

from collections.abc import Mapping
import re

from .config_loader import load


_CLIENT_ID = re.compile(r"[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com\Z")


class GoogleIdTokenVerifier:
    """Return Google's stable subject only after cryptographic verification."""

    @classmethod
    def from_config(cls, *, request: object | None = None) -> "GoogleIdTokenVerifier":
        """Bind the verifier to the exact server-owned Web OAuth client ID."""
        audience = load("app_login_plan")["google_login"]["server_oauth_client_id"]
        return cls(audience=audience, request=request)

    def __init__(self, *, audience: str, request: object | None = None) -> None:
        if not isinstance(audience, str) or not _CLIENT_ID.fullmatch(audience):
            raise ValueError("trusted Google OAuth client ID required")
        self._audience = audience
        self._request = request

    def __call__(self, credential: object) -> str:
        if (
            not isinstance(credential, str)
            or not 16 <= len(credential) <= 8192
            or credential.count(".") != 2
            or any(not part for part in credential.split("."))
        ):
            raise PermissionError("invalid Google ID token")

        try:
            from google.auth import exceptions as google_exceptions
            from google.auth.transport import requests as google_requests
            from google.oauth2 import id_token
        except ImportError as exc:
            raise RuntimeError("Google token verifier dependency unavailable") from exc

        request = self._request if self._request is not None else google_requests.Request()
        try:
            claims = id_token.verify_oauth2_token(
                credential, request, self._audience, clock_skew_in_seconds=0,
            )
        except google_exceptions.TransportError as exc:
            raise RuntimeError("Google signing keys unavailable") from exc
        except (ValueError, google_exceptions.GoogleAuthError) as exc:
            raise PermissionError("invalid Google ID token") from exc

        # Keep these exact checks at the account boundary even when the library
        # already enforces issuer and audience. Email is not an account key.
        if not isinstance(claims, Mapping):
            raise PermissionError("invalid Google ID token")
        issuer = claims.get("iss")
        if not isinstance(issuer, str) or issuer not in {"accounts.google.com", "https://accounts.google.com"}:
            raise PermissionError("invalid Google ID token")
        if claims.get("aud") != self._audience:
            raise PermissionError("invalid Google ID token")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or len(subject.encode("utf-8")) > 512:
            raise PermissionError("invalid Google ID token")
        return subject
