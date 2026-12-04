"""Transactional PostgreSQL account binding for a future TEST runtime.

Only normalized, server-verified identity assertions are accepted.  This
module does not validate provider tokens, expose an HTTP route, activate a
database role, or enable public login.
"""

from __future__ import annotations

import re
from typing import Any, Callable
from uuid import UUID

from .app_identity import _ref, validate_server_identity
from .config_loader import load
from .app_signup_notices import history_signup_binding


_DIGEST_HEX = re.compile(r"[0-9a-f]{64}\Z")


def _rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    import json

    raw = result.get("formattedRecords")
    return json.loads(raw) if raw else []


def _participant_id(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("participant_id must be a canonical UUID")
    try:
        canonical = str(UUID(value))
    except (ValueError, AttributeError) as exc:
        raise ValueError("participant_id must be a canonical UUID") from exc
    if value != canonical:
        raise ValueError("participant_id must be a canonical UUID")
    return canonical


def current_member_account_sql(include_sensitive_notice=False):
    projection = (", p.accepted_notice_versions->>'sensitive_information' AS sensitive_information"
                  if include_sensitive_notice else "")
    return ("""SELECT a.account_ref, p.accepted_notice_versions->>'service_terms' AS service_terms,
                      p.accepted_notice_versions->>'general_personal_information' AS general_personal_information"""
            + projection + """
               FROM service.app_account_participant m
               JOIN service.participant_session p USING(participant_id)
               JOIN identity.app_account a USING(account_ref)
               WHERE m.participant_id=CAST(:participant_id AS uuid)
                 AND p.expires_at>clock_timestamp() AND a.state='ACTIVE'""")


class PostgresAccountRepository:
    """Persist opaque account and provider bindings with database serialization."""

    def __init__(self, execute: Callable[..., dict[str, Any]], begin: Callable[[], str],
                 commit: Callable[[str], None], rollback: Callable[[str], None]):
        self.execute = execute
        self.begin = begin
        self.commit = commit
        self.rollback = rollback

    def _lock(self, transaction_id: str, key: str) -> None:
        self.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
            {"lock_key": key}, transaction_id=transaction_id,
        )

    def _resolve_signup_in_transaction(
        self, identity: dict[str, Any], *, new_account_ref: str, transaction_id: str,
    ) -> dict[str, Any]:
        binding_key = f"identity:{identity['provider']}:{identity['provider_subject_ref']}"
        self._lock(transaction_id, binding_key)
        existing = _rows(self.execute(
            """SELECT b.account_ref,a.state
               FROM identity.app_auth_binding b
               JOIN identity.app_account a USING(account_ref)
               WHERE b.provider=:provider AND b.provider_subject_ref=:provider_subject_ref""",
            {"provider": identity["provider"],
             "provider_subject_ref": identity["provider_subject_ref"]},
            transaction_id=transaction_id, formatted=True,
        ))
        if existing:
            if len(existing) != 1 or existing[0]["state"] != "ACTIVE":
                raise ValueError("account is not active")
            return {"account_ref": existing[0]["account_ref"], "created": False}

        if _rows(self.execute(
            "SELECT state FROM identity.app_account WHERE account_ref=:account_ref",
            {"account_ref": new_account_ref}, transaction_id=transaction_id, formatted=True,
        )):
            raise ValueError("explicit reauthentication required to link another provider")
        self.execute(
            "INSERT INTO identity.app_account(account_ref) VALUES(:account_ref)",
            {"account_ref": new_account_ref}, transaction_id=transaction_id,
        )
        self.execute(
            """INSERT INTO identity.app_auth_binding(provider,provider_subject_ref,account_ref)
               VALUES(:provider,:provider_subject_ref,:account_ref)""",
            {"provider": identity["provider"],
             "provider_subject_ref": identity["provider_subject_ref"],
             "account_ref": new_account_ref},
            transaction_id=transaction_id,
        )
        return {"account_ref": new_account_ref, "created": True}

    def resolve_signup(self, assertion: object, *, new_account_ref: str) -> dict[str, Any]:
        identity = validate_server_identity(assertion)
        _ref(new_account_ref, "new_account_ref")
        transaction_id = self.begin()
        try:
            result = self._resolve_signup_in_transaction(
                identity, new_account_ref=new_account_ref, transaction_id=transaction_id,
            )
            self.commit(transaction_id)
            return result
        except Exception:
            self.rollback(transaction_id)
            raise

    def link_provider(self, assertion: object, *, account_ref: str,
                      account_reauthenticated: bool) -> dict[str, Any]:
        identity = validate_server_identity(assertion)
        _ref(account_ref, "account_ref")
        if account_reauthenticated is not True:
            raise ValueError("account reauthentication required")
        transaction_id = self.begin()
        try:
            self._lock(
                transaction_id,
                f"identity:{identity['provider']}:{identity['provider_subject_ref']}",
            )
            account = _rows(self.execute(
                "SELECT state FROM identity.app_account WHERE account_ref=:account_ref FOR UPDATE",
                {"account_ref": account_ref}, transaction_id=transaction_id, formatted=True,
            ))
            if len(account) != 1 or account[0]["state"] != "ACTIVE":
                raise ValueError("active account required")
            existing = _rows(self.execute(
                """SELECT account_ref FROM identity.app_auth_binding
                   WHERE provider=:provider AND provider_subject_ref=:provider_subject_ref""",
                {"provider": identity["provider"],
                 "provider_subject_ref": identity["provider_subject_ref"]},
                transaction_id=transaction_id, formatted=True,
            ))
            if existing and existing[0]["account_ref"] != account_ref:
                raise ValueError("identity already bound to another account")
            if not existing:
                self.execute(
                    """INSERT INTO identity.app_auth_binding(provider,provider_subject_ref,account_ref)
                       VALUES(:provider,:provider_subject_ref,:account_ref)""",
                    {"provider": identity["provider"],
                     "provider_subject_ref": identity["provider_subject_ref"],
                     "account_ref": account_ref}, transaction_id=transaction_id,
                )
            self.commit(transaction_id)
            return {"account_ref": account_ref, "linked": not existing}
        except Exception:
            self.rollback(transaction_id)
            raise

    def bind_subscription(self, *, account_ref: str, subscription_ref: str) -> dict[str, Any]:
        """Bind an already persisted verified subscription stream to one account."""
        _ref(account_ref, "account_ref")
        _ref(subscription_ref, "subscription_ref")
        transaction_id = self.begin()
        try:
            self._lock(transaction_id, f"subscription:{subscription_ref}")
            account = _rows(self.execute(
                "SELECT state FROM identity.app_account WHERE account_ref=:account_ref FOR UPDATE",
                {"account_ref": account_ref}, transaction_id=transaction_id, formatted=True,
            ))
            if len(account) != 1 or account[0]["state"] != "ACTIVE":
                raise ValueError("active account required")
            if not _rows(self.execute(
                "SELECT 1 AS present FROM service.app_subscription_head WHERE subscription_ref=:subscription_ref",
                {"subscription_ref": subscription_ref}, transaction_id=transaction_id, formatted=True,
            )):
                raise ValueError("verified subscription stream required")
            existing = _rows(self.execute(
                "SELECT account_ref FROM service.app_subscription_account WHERE subscription_ref=:subscription_ref",
                {"subscription_ref": subscription_ref}, transaction_id=transaction_id, formatted=True,
            ))
            if existing and existing[0]["account_ref"] != account_ref:
                raise ValueError("subscription already bound to another account")
            if not existing:
                self.execute(
                    """INSERT INTO service.app_subscription_account(subscription_ref,account_ref)
                       VALUES(:subscription_ref,:account_ref)""",
                    {"subscription_ref": subscription_ref, "account_ref": account_ref},
                    transaction_id=transaction_id,
                )
            self.commit(transaction_id)
            return {"account_ref": account_ref, "bound": not existing}
        except Exception:
            self.rollback(transaction_id)
            raise

    def _bind_participant_in_transaction(
        self,
        *,
        account_ref: str,
        participant_id: str,
        transaction_id: str,
        expected_service_terms_version: str | None = None,
        expected_general_privacy_version: str | None = None,
    ) -> dict[str, Any]:
        self._lock(transaction_id, f"participant:{participant_id}")
        account = _rows(self.execute(
            "SELECT state FROM identity.app_account WHERE account_ref=:account_ref FOR UPDATE",
            {"account_ref": account_ref}, transaction_id=transaction_id, formatted=True,
        ))
        if len(account) != 1 or account[0]["state"] != "ACTIVE":
            raise ValueError("active account required")
        expected_notices = (
            expected_service_terms_version,
            expected_general_privacy_version,
        )
        if any(value is not None for value in expected_notices) and any(
            not isinstance(value, str) or not value.strip()
            for value in expected_notices
        ):
            raise ValueError("expected member notice versions required")
        require_notices = all(value is not None for value in expected_notices)
        session = _rows(self.execute(
            """SELECT accepted_notice_versions->>'service_terms' AS service_terms,
                      accepted_notice_versions->>'general_personal_information'
                          AS general_personal_information
               FROM service.participant_session
               WHERE participant_id=CAST(:participant_id AS uuid) AND expires_at>now()""",
            {"participant_id": participant_id},
            transaction_id=transaction_id, formatted=True,
        ))
        if len(session) != 1:
            raise ValueError("active server-resolved participant session required")
        if require_notices and (
            session[0].get("service_terms") != expected_service_terms_version
            or session[0].get("general_personal_information")
            != expected_general_privacy_version
        ):
            raise ValueError("current versioned member notices required")
        existing = _rows(self.execute(
            """SELECT account_ref FROM service.app_account_participant
               WHERE participant_id=CAST(:participant_id AS uuid)""",
            {"participant_id": participant_id},
            transaction_id=transaction_id, formatted=True,
        ))
        if existing and existing[0]["account_ref"] != account_ref:
            raise ValueError("participant session already bound to another account")
        if not existing:
            self.execute(
                """INSERT INTO service.app_account_participant(account_ref,participant_id)
                   VALUES(:account_ref,CAST(:participant_id AS uuid))""",
                {"account_ref": account_ref, "participant_id": participant_id},
                transaction_id=transaction_id,
            )
        return {"account_ref": account_ref, "participant_id": participant_id,
                "linked": not existing}

    def bind_participant(self, *, account_ref: str, participant_id: str) -> dict[str, Any]:
        """Bind an active server-resolved protection session to one account.

        The caller must first authenticate the bearer session and pass only its
        canonical participant UUID. Raw session tokens and client account claims
        are outside this repository contract.
        """
        _ref(account_ref, "account_ref")
        participant_id = _participant_id(participant_id)
        transaction_id = self.begin()
        try:
            result = self._bind_participant_in_transaction(
                account_ref=account_ref,
                participant_id=participant_id,
                transaction_id=transaction_id,
            )
            self.commit(transaction_id)
            return result
        except Exception:
            self.rollback(transaction_id)
            raise

    def resolve_signup_and_bind_participant(
        self,
        assertion: object,
        *,
        new_account_ref: str,
        participant_id: str,
        expected_service_terms_version: str,
        expected_general_privacy_version: str,
    ) -> dict[str, Any]:
        """Resolve identity and bind its active participant in one transaction.

        This is the future sign-in composition point. A failed or conflicting
        participant bind rolls back a newly created account and auth binding.
        """
        identity = validate_server_identity(assertion)
        _ref(new_account_ref, "new_account_ref")
        participant_id = _participant_id(participant_id)
        transaction_id = self.begin()
        try:
            account = self._resolve_signup_in_transaction(
                identity, new_account_ref=new_account_ref, transaction_id=transaction_id,
            )
            participant = self._bind_participant_in_transaction(
                account_ref=account["account_ref"],
                participant_id=participant_id,
                transaction_id=transaction_id,
                expected_service_terms_version=expected_service_terms_version,
                expected_general_privacy_version=expected_general_privacy_version,
            )
            self.commit(transaction_id)
            return {
                "account_ref": account["account_ref"],
                "account_created": account["created"],
                "participant_id": participant_id,
                "participant_linked": participant["linked"],
            }
        except Exception:
            self.rollback(transaction_id)
            raise

    def resolve_signup_bind_and_rotate_participant(
        self,
        assertion: object,
        *,
        new_account_ref: str,
        participant_id: str,
        old_token_digest_hex: str,
        new_token_digest_hex: str,
        expected_age_gate: str,
        expected_service_terms_version: str,
        expected_general_privacy_version: str,
        expected_sensitive_privacy_version: str,
        apple_nonce_digest_hex: str | None = None,
        email_otp_digest_hex: str | None = None,
        apple_token_capture=None,
        google_token_capture=None,
        google_sdk_owner=None,
        kakao_target_capture=None,
        kakao_sdk_owner=None,
    ) -> dict[str, Any]:
        """Bind identity and replace the bootstrap bearer in one transaction.

        The compare-and-swap update prevents a stale or already rotated bearer
        from creating an account. Only token digests cross this DB boundary.
        The original session expiry is retained; login does not extend it.
        """
        identity = validate_server_identity(assertion)
        if kakao_target_capture is not None:
            from .app_kakao_admin_target_local import CapturedKakaoAdminTarget
            if (type(kakao_target_capture) is not CapturedKakaoAdminTarget or identity['provider']!='kakao'
                    or kakao_target_capture.identity._normalized_assertion()!=identity
                    or any(v is not None for v in (apple_token_capture,google_token_capture,google_sdk_owner))):
                raise ValueError('same server-captured original Kakao target required')
        if kakao_sdk_owner is not None:
            from .app_kakao_sdk_owner_local import require_kakao_owner_pair
            require_kakao_owner_pair(kakao_sdk_owner,kakao_target_capture)
        if google_token_capture is not None:
            from .app_google_login_token_local import CapturedGoogleLoginToken
            if (type(google_token_capture) is not CapturedGoogleLoginToken
                    or identity["provider"] != "google" or apple_token_capture is not None):
                raise ValueError("server-captured original Google token required")
        if google_sdk_owner is not None:
            from .app_google_sdk_owner_local import GoogleSDKOwnerGrantLocal
            if (type(google_sdk_owner) is not GoogleSDKOwnerGrantLocal or google_token_capture is None
                    or google_sdk_owner.identity._normalized_assertion() != identity):
                raise ValueError("same verified Google native owner required")
        if apple_token_capture is not None:
            from .app_apple_login_token_local import CapturedAppleLoginToken
            if type(apple_token_capture) is not CapturedAppleLoginToken or identity["provider"] != "apple":
                raise ValueError("server-captured original Apple token required")
        _ref(new_account_ref, "new_account_ref")
        participant_id = _participant_id(participant_id)
        if (not isinstance(old_token_digest_hex, str)
                or not _DIGEST_HEX.fullmatch(old_token_digest_hex)
                or not isinstance(new_token_digest_hex, str)
                or not _DIGEST_HEX.fullmatch(new_token_digest_hex)
                or old_token_digest_hex == new_token_digest_hex):
            raise ValueError("distinct SHA-256 session digests required")
        if any(not isinstance(value, str) or not value.strip() for value in (
            expected_age_gate, expected_service_terms_version, expected_general_privacy_version,
            expected_sensitive_privacy_version,
        )):
            raise ValueError("current age and member notice versions required")
        if identity["provider"] == "apple":
            if not isinstance(apple_nonce_digest_hex, str) or not _DIGEST_HEX.fullmatch(apple_nonce_digest_hex):
                raise ValueError("server-checked Apple nonce digest required")
        elif apple_nonce_digest_hex is not None:
            raise ValueError("Apple nonce cannot be used with another provider")
        if identity["provider"] == "email_otp":
            if not isinstance(email_otp_digest_hex, str) or not _DIGEST_HEX.fullmatch(email_otp_digest_hex):
                raise ValueError("server-checked email OTP digest required")
        elif email_otp_digest_hex is not None:
            raise ValueError("email OTP digest cannot be used with another provider")

        transaction_id = self.begin()
        try:
            if apple_nonce_digest_hex is not None:
                challenge = _rows(self.execute(
                    """DELETE FROM service.app_apple_login_nonce n
                       USING service.participant_session p
                       WHERE n.participant_id=CAST(:participant_id AS uuid)
                         AND p.participant_id=n.participant_id
                         AND encode(n.nonce_digest,'hex')=:nonce_digest
                         AND encode(n.session_token_digest,'hex')=:old_digest
                         AND p.token_digest=n.session_token_digest
                         AND n.expires_at>now() AND p.expires_at>now()
                       RETURNING n.participant_id::text AS participant_id""",
                    {"participant_id": participant_id,
                     "nonce_digest": apple_nonce_digest_hex,
                     "old_digest": old_token_digest_hex},
                    transaction_id=transaction_id, formatted=True,
                ))
                if len(challenge) != 1:
                    raise ValueError("current Apple login challenge required")
            if email_otp_digest_hex is not None:
                challenge = _rows(self.execute(
                    """DELETE FROM service.app_email_login_challenge c
                       USING service.participant_session p
                       WHERE c.participant_id=CAST(:participant_id AS uuid)
                         AND p.participant_id=c.participant_id
                         AND encode(c.code_digest,'hex')=:code_digest
                         AND encode(c.session_token_digest,'hex')=:old_digest
                         AND p.token_digest=c.session_token_digest
                         AND c.send_state='SENT' AND c.attempts<:max_attempts
                         AND c.expires_at>now() AND p.expires_at>now()
                       RETURNING c.participant_id::text AS participant_id""",
                    {"participant_id": participant_id,
                     "code_digest": email_otp_digest_hex,
                     "old_digest": old_token_digest_hex,
                     "max_attempts": load("app_login_plan")["email_login"]["max_verify_attempts"]},
                    transaction_id=transaction_id, formatted=True,
                ))
                if len(challenge) != 1:
                    raise ValueError("current email OTP challenge required")
            account = self._resolve_signup_in_transaction(
                identity, new_account_ref=new_account_ref, transaction_id=transaction_id,
            )
            self._bind_participant_in_transaction(
                account_ref=account["account_ref"],
                participant_id=participant_id,
                transaction_id=transaction_id,
                expected_service_terms_version=expected_service_terms_version,
                expected_general_privacy_version=expected_general_privacy_version,
            )
            rows = _rows(self.execute(
                """UPDATE service.participant_session
                   SET token_digest=decode(:new_digest,'hex')
                   WHERE participant_id=CAST(:participant_id AS uuid)
                     AND encode(token_digest,'hex')=:old_digest
                     AND expires_at>now() AND age_gate=:age_gate
                     AND accepted_notice_versions->>'service_terms'=:service_terms
                     AND accepted_notice_versions->>'general_personal_information'=:general_privacy
                     AND accepted_notice_versions->>'sensitive_information'=:sensitive_privacy
                   RETURNING to_char(expires_at AT TIME ZONE 'UTC',
                       'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at""",
                {
                    "participant_id": participant_id,
                    "old_digest": old_token_digest_hex,
                    "new_digest": new_token_digest_hex,
                    "age_gate": expected_age_gate,
                    "service_terms": expected_service_terms_version,
                    "general_privacy": expected_general_privacy_version,
                    "sensitive_privacy": expected_sensitive_privacy_version,
                }, transaction_id=transaction_id, formatted=True,
            ))
            if len(rows) != 1 or not isinstance(rows[0].get("expires_at"), str):
                raise ValueError("active protection session changed during login")
            self._bind_member_history_in_transaction(account_ref=account["account_ref"],
                participant_id=participant_id,transaction_id=transaction_id,
                new_token_digest_hex=new_token_digest_hex)
            if apple_token_capture is not None:
                apple_token_capture.persist(self.execute, transaction_id=transaction_id,
                    account_ref=account["account_ref"], identity=identity, participant_id=participant_id,
                    old_token_digest_hex=old_token_digest_hex, apple_nonce_digest_hex=apple_nonce_digest_hex)
            if google_token_capture is not None:
                google_token_capture.persist(self.execute, transaction_id=transaction_id,
                    account_ref=account["account_ref"], identity=identity, participant_id=participant_id,
                    old_token_digest_hex=old_token_digest_hex)
            if kakao_target_capture is not None:
                kakao_target_capture.persist(self.execute, transaction_id=transaction_id,
                    account_ref=account["account_ref"], identity=identity, participant_id=participant_id,
                    old_token_digest_hex=old_token_digest_hex)
            native_proof = google_sdk_owner.prepare(identity=identity, session_digest_hex=new_token_digest_hex,
                expires_at=rows[0]["expires_at"]) if google_sdk_owner is not None else None
            if kakao_sdk_owner is not None:
                native_proof=kakao_sdk_owner.prepare(kakao_target_capture,identity=identity,
                    session_digest_hex=new_token_digest_hex,expires_at=rows[0]['expires_at'])
        except Exception:
            self.rollback(transaction_id)
            raise
        # An uncertain COMMIT must not be followed by rollback or a second login.
        self.commit(transaction_id)
        return {"account_created": account["created"], "expires_at": rows[0]["expires_at"],
                **({"native_cleanup_proof": native_proof} if google_sdk_owner is not None or kakao_sdk_owner is not None else {})}

    def _bind_member_history_in_transaction(self,**kwargs):
        """Legacy/TEST login alone grants no history storage authority.

        Public composition supplies a distinct repository that consumes the
        original mandatory merged signup receipt in this exact transaction.
        This hook runs before captured provider material is bound and before
        native owner proof freshness checks; all writes share the same commit.
        """
        return None

    def account_for_participant(self, *, participant_id: str) -> str:
        """Resolve an account only while both the account and session are active."""
        participant_id = _participant_id(participant_id)
        rows = _rows(self.execute(
            """SELECT a.account_ref
               FROM service.app_account_participant m
               JOIN service.participant_session p USING(participant_id)
               JOIN identity.app_account a USING(account_ref)
               WHERE m.participant_id=CAST(:participant_id AS uuid)
                 AND p.expires_at>now() AND a.state='ACTIVE'""",
            {"participant_id": participant_id}, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("active account-bound participant session required")
        return str(rows[0]["account_ref"])

    def current_member_account(self, participant_id: str, *, include_sensitive_notice: bool = False) -> str:
        """Fresh receipt; does not grant sensitive processing or history permission."""
        rows = _rows(self.execute(
            current_member_account_sql(include_sensitive_notice),
            {"participant_id": _participant_id(participant_id)}, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("active account-bound participant session required")
        notices = load("beta_privacy")["notices"]
        keys = ("service_terms", "general_personal_information")
        if include_sensitive_notice:
            keys += ("sensitive_information",)
        for key in keys:
            version = notices[key]["version"]
            if not isinstance(version, str) or not version.strip() or rows[0].get(key) != version:
                raise ValueError("current versioned member notices required")
        return _ref(rows[0].get("account_ref"), "account_ref")

    def access_state_for_participant(self, *, participant_id: str) -> dict[str, bool]:
        """Read current account and optional-history eligibility in one statement."""
        participant_id = _participant_id(participant_id)
        binding = history_signup_binding(load("app_history_consent"), load("beta_privacy"), load("app_login_plan")["protection_session"]["required_notice_keys"])
        history_version = binding[1] if binding else None
        if history_version is not None and load("app_history_consent")["notice"]["version"] != history_version:
            raise ValueError("signup and history notice versions must match")
        acceptance_clause = (" AND p.accepted_notice_versions->>'sensitive_information'=:history_notice"
                             if binding and binding[0]=="sensitive_information" else
                             " AND p.accepted_notice_versions->>'history_storage'=:history_notice")
        history_clause = (" AND c.notice_version=:history_notice" + acceptance_clause) if history_version else ""
        rows = _rows(self.execute(
            """SELECT EXISTS(
                       SELECT 1 FROM service.app_history_consent c
                       WHERE c.account_ref=a.account_ref
                         AND c.status='ACTIVE' AND c.granted_at<=now()
                         AND c.policy=:history_policy""" + history_clause + """
                   ) AS history_storage_consented
               FROM service.app_account_participant m
               JOIN service.participant_session p USING(participant_id)
               JOIN identity.app_account a USING(account_ref)
               WHERE m.participant_id=CAST(:participant_id AS uuid)
                 AND p.expires_at>now() AND a.state='ACTIVE'""",
            {"participant_id": participant_id,
             "history_policy": load("app_sensitive_retention")["launch_policy"],
             **({"history_notice": history_version} if history_version else {})}, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("active account-bound participant session required")
        value = rows[0].get("history_storage_consented")
        if type(value) is not bool:
            raise RuntimeError("account access state integrity failure")
        return {"history_storage_consented": value}

    def require_member_notices_for_participant(
        self,
        *,
        participant_id: str,
        expected_service_terms_version: str,
        expected_general_privacy_version: str,
    ) -> None:
        """Require the active session's exact mandatory member notices."""
        participant_id = _participant_id(participant_id)
        expected = (
            expected_service_terms_version,
            expected_general_privacy_version,
        )
        if any(not isinstance(value, str) or not value.strip() for value in expected):
            raise ValueError("expected member notice versions required")
        rows = _rows(self.execute(
            """SELECT p.accepted_notice_versions->>'service_terms' AS service_terms,
                      p.accepted_notice_versions->>'general_personal_information'
                          AS general_personal_information
               FROM service.app_account_participant m
               JOIN service.participant_session p USING(participant_id)
               JOIN identity.app_account a USING(account_ref)
               WHERE m.participant_id=CAST(:participant_id AS uuid)
                 AND p.expires_at>now() AND a.state='ACTIVE'""",
            {"participant_id": participant_id}, formatted=True,
        ))
        if (
            len(rows) != 1
            or rows[0].get("service_terms") != expected_service_terms_version
            or rows[0].get("general_personal_information")
            != expected_general_privacy_version
        ):
            raise ValueError("current versioned member notices required")

    def require_sensitive_notice_for_participant(
        self,
        *,
        participant_id: str,
        expected_notice_version: str,
    ) -> None:
        """Require exact sensitive consent with live time even in a read lease."""
        participant_id = _participant_id(participant_id)
        if (
            not isinstance(expected_notice_version, str)
            or not expected_notice_version.strip()
        ):
            raise ValueError("expected sensitive notice version required")
        rows = _rows(self.execute(
            """SELECT p.accepted_notice_versions->>'sensitive_information' AS notice_version
               FROM service.app_account_participant m
               JOIN service.participant_session p USING(participant_id)
               JOIN identity.app_account a USING(account_ref)
               WHERE m.participant_id=CAST(:participant_id AS uuid)
                 AND p.expires_at>clock_timestamp() AND a.state='ACTIVE'""",
            {"participant_id": participant_id}, formatted=True,
        ))
        if (
            len(rows) != 1
            or rows[0].get("notice_version") != expected_notice_version
        ):
            raise ValueError("current versioned sensitive consent required")

    def require_identity_for_account(
        self,
        assertion: object,
        *,
        account_ref: str,
    ) -> None:
        """Confirm an internally normalized identity is bound to one active account."""
        identity = validate_server_identity(assertion)
        _ref(account_ref, "account_ref")
        rows = _rows(self.execute(
            """SELECT 1 AS present
               FROM identity.app_auth_binding b
               JOIN identity.app_account a USING(account_ref)
               WHERE b.provider=:provider
                 AND b.provider_subject_ref=:provider_subject_ref
                 AND b.account_ref=:account_ref
                 AND a.state='ACTIVE'""",
            {
                "provider": identity["provider"],
                "provider_subject_ref": identity["provider_subject_ref"],
                "account_ref": account_ref,
            },
            formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("verified identity is not bound to authenticated account")
