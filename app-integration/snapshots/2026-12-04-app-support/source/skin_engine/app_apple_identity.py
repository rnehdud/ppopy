"""Verify an Apple ID token against a server-owned, one-time session nonce.

This is an offline credential-verification boundary. It does not issue a nonce,
consume one, exchange an authorization code, create an account or enable login.
The future login route must obtain ``expected_nonce`` from a trusted, unconsumed
server-side protection-session record and consume it atomically on success.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import base64
import binascii
import json
import re
import time
from typing import Any

import requests

from .config_loader import load


_APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"
_CLIENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{2,199}\Z")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+\Z")
_NONCE = re.compile(r"[A-Za-z0-9_-]{16,256}\Z")


def _decode_base64url(value: str, *, max_bytes: int) -> bytes:
    if not isinstance(value, str) or not _BASE64URL.fullmatch(value) or len(value) > max_bytes * 2:
        raise ValueError("malformed base64url")
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except binascii.Error as exc:
        raise ValueError("malformed base64url") from exc
    if not decoded or len(decoded) > max_bytes:
        raise ValueError("malformed base64url")
    return decoded


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON claim")
        result[key] = value
    return result


def _decode_json_segment(value: str, *, max_bytes: int) -> dict[str, Any]:
    decoded = json.loads(_decode_base64url(value, max_bytes=max_bytes), object_pairs_hook=_unique_object)
    if not isinstance(decoded, dict):
        raise ValueError("JWT object required")
    return decoded


def _fetch_apple_keys() -> Mapping[str, Any]:
    try:
        response = requests.get(_APPLE_KEYS_URL, timeout=3, allow_redirects=False)
        if response.status_code != 200 or len(response.content) > 65536:
            raise RuntimeError("Apple signing keys unavailable")
        result = json.loads(response.content, object_pairs_hook=_unique_object)
    except (requests.RequestException, json.JSONDecodeError, UnicodeError, ValueError) as exc:
        raise RuntimeError("Apple signing keys unavailable") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Apple signing keys unavailable")
    return result


class AppleIdTokenVerifier:
    """Return only Apple's stable subject after signature and nonce checks."""

    @classmethod
    def from_config(
        cls,
        *,
        expected_nonce: str,
        jwks_loader: Callable[[], Mapping[str, Any]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> "AppleIdTokenVerifier":
        audience = load("app_login_plan")["apple_login"]["server_client_id"]
        return cls(audience=audience, expected_nonce=expected_nonce, jwks_loader=jwks_loader, clock=clock)

    def __init__(
        self,
        *,
        audience: str,
        expected_nonce: str,
        jwks_loader: Callable[[], Mapping[str, Any]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(audience, str) or not _CLIENT_ID.fullmatch(audience):
            raise ValueError("trusted Apple app client ID required")
        if not isinstance(expected_nonce, str) or not _NONCE.fullmatch(expected_nonce):
            raise ValueError("trusted session nonce required")
        if jwks_loader is not None and not callable(jwks_loader):
            raise ValueError("Apple key loader must be callable")
        self._audience = audience
        self._expected_nonce = expected_nonce
        self._jwks_loader = jwks_loader or _fetch_apple_keys
        self._clock = clock

    def __call__(self, credential: object) -> str:
        if not isinstance(credential, str) or len(credential) > 8192 or credential.count(".") != 2:
            raise PermissionError("invalid Apple ID token")
        try:
            header_part, claims_part, signature_part = credential.split(".")
            header = _decode_json_segment(header_part, max_bytes=1024)
            claims = _decode_json_segment(claims_part, max_bytes=4096)
            signature = _decode_base64url(signature_part, max_bytes=1024)
        except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
            raise PermissionError("invalid Apple ID token") from exc

        kid = header.get("kid")
        if (header.get("alg") != "RS256" or not isinstance(kid, str)
                or not 1 <= len(kid) <= 128 or not re.fullmatch(r"[A-Za-z0-9_-]+", kid)
                or header.get("crit") is not None):
            raise PermissionError("invalid Apple ID token")

        try:
            key_set = self._jwks_loader()
        except Exception as exc:
            raise RuntimeError("Apple signing keys unavailable") from exc
        keys = key_set.get("keys") if isinstance(key_set, Mapping) else None
        if not isinstance(keys, list) or len(keys) > 20:
            raise RuntimeError("Apple signing keys unavailable")
        selected = [key for key in keys if isinstance(key, Mapping) and key.get("kid") == kid]
        if len(selected) != 1:
            raise PermissionError("invalid Apple ID token")
        key = selected[0]
        if key.get("kty") != "RSA" or key.get("alg") != "RS256" or key.get("use") != "sig":
            raise PermissionError("invalid Apple ID token")
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import padding, rsa

            modulus = int.from_bytes(_decode_base64url(key["n"], max_bytes=1024), "big")
            exponent = int.from_bytes(_decode_base64url(key["e"], max_bytes=8), "big")
            if not 2048 <= modulus.bit_length() <= 8192 or not 3 <= exponent <= 2**32 or exponent % 2 != 1:
                raise ValueError("invalid Apple RSA key")
            public_key = rsa.RSAPublicNumbers(exponent, modulus).public_key()
            public_key.verify(signature, f"{header_part}.{claims_part}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
        except (InvalidSignature, ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise PermissionError("invalid Apple ID token") from exc

        now = self._clock()
        issued_at, expires_at = claims.get("iat"), claims.get("exp")
        subject = claims.get("sub")
        if (claims.get("iss") != "https://appleid.apple.com"
                or claims.get("aud") != self._audience
                or claims.get("nonce") != self._expected_nonce
                or type(issued_at) is not int or type(expires_at) is not int
                or issued_at > now + 60 or expires_at <= now or expires_at <= issued_at
                or not isinstance(subject, str) or not subject
                or len(subject.encode("utf-8")) > 512):
            raise PermissionError("invalid Apple ID token")
        return subject
