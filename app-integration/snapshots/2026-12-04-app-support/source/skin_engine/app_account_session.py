"""Provider-neutral account session composition for a future disabled runtime.

Provider and OTP adapters must validate credentials server-side and pass only
the non-JSON identity context issued by :mod:`skin_engine.app_identity`. This
module has no HTTP route, credential parser, provider SDK, or activation flag.
The member-login path rotates an existing age/notice-gated bearer after binding.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Callable

from .app_account_postgres import PostgresAccountRepository
from .app_identity import require_server_identity_context
from .app_participant_context import require_server_participant_context
from .config_loader import load


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


def new_account_ref() -> str:
    """Create an unpredictable opaque reference without user identifiers."""
    return "sha256:" + secrets.token_hex(32)


class AccountSessionService:
    """Join a verified identity to an authenticated protection session."""

    def __init__(
        self,
        repository: PostgresAccountRepository,
        account_ref_factory: Callable[[], str] = new_account_ref,
    ):
        self.repository = repository
        self.account_ref_factory = account_ref_factory

    def sign_in(self, identity: object, *, participant: object) -> dict[str, object]:
        """Resolve an account and bind the current session atomically.

        The result is suitable for a minimal client acknowledgement: internal
        account and participant references remain server-side. Raw provider
        credentials or normalized request JSON cannot satisfy the service
        boundary by claiming that server verification already happened.
        """
        verified_identity = require_server_identity_context(identity)
        session = require_server_participant_context(participant)
        notices = load("beta_privacy")["notices"]
        result = self.repository.resolve_signup_and_bind_participant(
            verified_identity._normalized_assertion(),
            new_account_ref=self.account_ref_factory(),
            participant_id=session.participant_id,
            expected_service_terms_version=notices["service_terms"]["version"],
            expected_general_privacy_version=(
                notices["general_personal_information"]["version"]
            ),
        )
        return {
            "provider": verified_identity.provider,
            "account_created": result["account_created"],
            "session_linked": True,
        }

    def sign_in_and_rotate(
        self, identity: object, *, participant: object, current_token: str,
        apple_nonce: str | None = None,
        email_otp_digest_hex: str | None = None,
        apple_token_capture=None,
        google_token_capture=None,
        google_sdk_owner=None,
        kakao_target_capture=None,
        kakao_sdk_owner=None,
    ) -> dict[str, object]:
        """Replace the age/notice-gated bootstrap bearer after account binding."""
        verified_identity = require_server_identity_context(identity)
        session = require_server_participant_context(participant)
        if kakao_target_capture is not None:
            from .app_kakao_admin_target_local import CapturedKakaoAdminTarget
            if (type(kakao_target_capture) is not CapturedKakaoAdminTarget or verified_identity.provider!='kakao'
                    or kakao_target_capture.identity._normalized_assertion()!=verified_identity._normalized_assertion()
                    or any(v is not None for v in (apple_token_capture,google_token_capture,google_sdk_owner))):
                raise ValueError('same verified original Kakao target required')
        if kakao_sdk_owner is not None:
            from .app_kakao_sdk_owner_local import require_kakao_owner_pair
            require_kakao_owner_pair(kakao_sdk_owner,kakao_target_capture)
        if google_token_capture is not None:
            from .app_google_login_token_local import CapturedGoogleLoginToken
            if (type(google_token_capture) is not CapturedGoogleLoginToken
                    or verified_identity.provider != "google" or apple_token_capture is not None):
                raise ValueError("server-captured original Google token required")
        if google_sdk_owner is not None:
            from .app_google_sdk_owner_local import GoogleSDKOwnerGrantLocal
            if (type(google_sdk_owner) is not GoogleSDKOwnerGrantLocal or google_token_capture is None
                    or google_sdk_owner.identity._normalized_assertion() != verified_identity._normalized_assertion()):
                raise ValueError("same verified Google native owner required")
        if apple_token_capture is not None:
            from .app_apple_login_token_local import CapturedAppleLoginToken
            if type(apple_token_capture) is not CapturedAppleLoginToken or verified_identity.provider != "apple":
                raise ValueError("server-captured original Apple token required")
        if not isinstance(current_token, str) or not _TOKEN.fullmatch(current_token):
            raise ValueError("valid current protection bearer required")
        if verified_identity.provider == "apple":
            from .app_apple_nonce import PostgresAppleLoginNonce

            apple_nonce_digest_hex = PostgresAppleLoginNonce.digest_nonce(apple_nonce)
        elif apple_nonce is not None:
            raise ValueError("Apple nonce cannot be used with another provider")
        else:
            apple_nonce_digest_hex = None
        if verified_identity.provider == "email_otp":
            if email_otp_digest_hex is None:
                raise ValueError("verified email OTP digest required")
        elif email_otp_digest_hex is not None:
            raise ValueError("email OTP digest cannot be used with another provider")
        new_token = secrets.token_urlsafe(32)
        policy = load("beta_privacy")
        result = self.repository.resolve_signup_bind_and_rotate_participant(
            verified_identity._normalized_assertion(),
            new_account_ref=self.account_ref_factory(),
            participant_id=session.participant_id,
            old_token_digest_hex=hashlib.sha256(current_token.encode("utf-8")).hexdigest(),
            new_token_digest_hex=hashlib.sha256(new_token.encode("utf-8")).hexdigest(),
            expected_age_gate=policy["age_gate"]["allowed_value"],
            expected_service_terms_version=policy["notices"]["service_terms"]["version"],
            expected_general_privacy_version=(
                policy["notices"]["general_personal_information"]["version"]
            ),
            expected_sensitive_privacy_version=policy["notices"]["sensitive_information"]["version"],
            apple_nonce_digest_hex=apple_nonce_digest_hex,
            email_otp_digest_hex=email_otp_digest_hex,
            **({"apple_token_capture": apple_token_capture} if apple_token_capture is not None else {}),
            **({"google_token_capture": google_token_capture} if google_token_capture is not None else {}),
            **({"google_sdk_owner": google_sdk_owner} if google_sdk_owner is not None else {}),
            **({"kakao_target_capture": kakao_target_capture} if kakao_target_capture is not None else {}),
            **({"kakao_sdk_owner": kakao_sdk_owner} if kakao_sdk_owner is not None else {}),
        )
        return {
            "provider": verified_identity.provider,
            "account_created": result["account_created"],
            "session_linked": True,
            "session_token": new_token,
            "expires_at": result["expires_at"],
            **({"native_cleanup_proof": result["native_cleanup_proof"]} if google_sdk_owner is not None or kakao_sdk_owner is not None else {}),
        }

    def account_for_server_workflow(self, *, participant: object) -> str:
        """Resolve the internal account for a trusted server workflow only."""
        session = require_server_participant_context(participant)
        return self.repository.account_for_participant(
            participant_id=session.participant_id,
        )
