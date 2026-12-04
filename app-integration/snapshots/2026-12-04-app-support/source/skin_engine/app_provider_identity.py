"""Provider-neutral post-verification identity normalization.

The injected callback owns Apple/Google/Naver/Kakao token validation or email
OTP validation.  This module runs only after that callback succeeds, converts
the verified provider subject to a server-keyed HMAC reference and issues the
non-JSON identity capability consumed by ``AccountSessionService``.

It does not implement provider networking, accept client verification flags,
create sessions, expose an HTTP route or enable login.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import hashlib
import hmac
from typing import Any

from .app_identity import ServerIdentityContext, _issue_server_identity_context
from .config_loader import load


class ProviderIdentityNormalizer:
    """Normalize a subject returned by one trusted credential verifier."""

    def __init__(
        self,
        provider: str,
        *,
        verify_credential: Callable[[object], str],
        reference_key: bytes,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        contract = load("app_login_plan")["identity_assertion_contract"]
        if provider not in contract["verification_source"]:
            raise ValueError("unsupported identity provider")
        if not callable(verify_credential):
            raise ValueError("credential verifier is required")
        if not isinstance(reference_key, bytes) or len(reference_key) < 32:
            raise ValueError("provider subject reference key must be at least 32 bytes")
        self._provider = provider
        self._verify_credential = verify_credential
        self._reference_key = reference_key
        self._clock = clock

    def verify(self, credential: object) -> ServerIdentityContext:
        """Verify externally, then issue an opaque server identity capability."""
        subject = self._verify_credential(credential)
        return self._normalize_verified_subject(subject)

    def _normalize_verified_subject(self, subject: str) -> ServerIdentityContext:
        """Internal seam for verified adapters; never an HTTP/request entry."""
        if not isinstance(subject, str) or not subject or len(subject.encode("utf-8")) > 512:
            raise ValueError("provider verifier returned an invalid subject")
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() != timezone.utc.utcoffset(now):
            raise ValueError("server UTC clock required")
        contract: dict[str, Any] = load("app_login_plan")["identity_assertion_contract"]
        digest = hmac.new(
            self._reference_key,
            f"{self._provider}\0{subject}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return _issue_server_identity_context({
            "contract_version": contract["version"],
            "provider": self._provider,
            "environment": contract["environment"],
            "provider_subject_ref": "sha256:" + digest,
            "verification_source": contract["verification_source"][self._provider],
            "server_verified": True,
            "verified_at": now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        })
