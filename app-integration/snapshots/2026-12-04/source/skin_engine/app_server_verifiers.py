"""Server-side verifiers for an already established protected app session.

Provider credentials are outside this module.  It verifies only the opaque
service bearer created after login and the current separate sensitive notice.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any, Callable

from .app_account_access import _issue_server_sensitive_consent_context
from .app_account_postgres import PostgresAccountRepository, _rows
from .app_participant_context import (
    issue_server_participant_context,
    require_server_participant_context,
)
from .config_loader import load
from .app_signup_notices import required_signup_versions


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")


MEMBER_LOGIN_SQL = """SELECT participant_id::text AS participant_id
               FROM service.participant_session
               WHERE encode(token_digest,'hex')=:digest AND expires_at>clock_timestamp()
                 AND age_gate=:age_gate
                 AND accepted_notice_versions->>'service_terms'=:service_terms
                 AND accepted_notice_versions->>'general_personal_information'=:general_privacy
                 AND accepted_notice_versions->>'sensitive_information'=:sensitive_privacy"""

MEMBER_ACCESS_SQL = """SELECT participant_id::text AS participant_id
               FROM service.participant_session
               WHERE encode(token_digest,'hex')=:digest AND expires_at>clock_timestamp()
                 AND age_gate=:age_gate
                 AND accepted_notice_versions->>'service_terms'=:service_terms
                 AND accepted_notice_versions->>'general_personal_information'=:general_privacy"""


class PostgresBearerSessionVerifier:
    def __init__(self, execute: Callable[..., dict[str, Any]], *, member_session_resolver=None):
        if member_session_resolver is not None and not callable(member_session_resolver):
            raise TypeError('Trusted server member-session resolver required')
        self.execute=execute
        self._member_session_resolver=member_session_resolver

    def verify(self, token: str) -> object:
        if not isinstance(token,str) or not _TOKEN.fullmatch(token):
            raise ValueError("valid bearer token required")
        digest=hashlib.sha256(token.encode("utf-8")).hexdigest()
        rows=_rows(self.execute(
            """SELECT participant_id::text AS participant_id
               FROM service.participant_session
               WHERE encode(token_digest,'hex')=:digest AND expires_at>now()""",
            {"digest":digest},formatted=True,
        ))
        if len(rows)!=1:
            raise ValueError("active bearer session required")
        return issue_server_participant_context(str(rows[0]["participant_id"]))


    def verify_for_member_login(self, token: str) -> object:
        """Require current notices and live DB time, including inside a read lease."""
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("valid bearer token required")
        if self._member_session_resolver is not None:
            return require_server_participant_context(self._member_session_resolver(token))
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        policy = load("beta_privacy")
        required = required_signup_versions(policy, load("app_login_plan")["protection_session"]["required_notice_keys"])
        history_clause = " AND accepted_notice_versions->>'history_storage'=:history_storage" if "history_storage" in required else ""
        rows = _rows(self.execute(
            MEMBER_LOGIN_SQL + history_clause,
            {
                "digest": digest,
                "age_gate": policy["age_gate"]["allowed_value"],
                "service_terms": policy["notices"]["service_terms"]["version"],
                "general_privacy": policy["notices"]["general_personal_information"]["version"],
                "sensitive_privacy": policy["notices"]["sensitive_information"]["version"],
                **({"history_storage": required["history_storage"]} if "history_storage" in required else {}),
            }, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("active age-confirmed member session required")
        return issue_server_participant_context(str(rows[0]["participant_id"]))


    def verify_for_member_access(self, token: str) -> object:
        """Verify basic member access without granting sensitive processing.

        The caller must still resolve the current account binding. Sensitive
        routes retain their separate notice/capability verification.
        """
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("valid bearer token required")
        policy = load("beta_privacy")
        rows = _rows(self.execute(
            MEMBER_ACCESS_SQL,
            {
                "digest": hashlib.sha256(token.encode("utf-8")).hexdigest(),
                "age_gate": policy["age_gate"]["allowed_value"],
                "service_terms": policy["notices"]["service_terms"]["version"],
                "general_privacy": policy["notices"]["general_personal_information"]["version"],
            }, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("active age-confirmed basic member session required")
        return issue_server_participant_context(str(rows[0]["participant_id"]))


class PostgresBearerSessionRevoker:
    """Invalidate one bearer without deleting the participant or account record."""

    def __init__(self, execute: Callable[..., dict[str, Any]]):
        self.execute = execute

    def revoke(self, token: str) -> None:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("valid bearer token required")
        old_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        # The replacement secret is never returned or stored in plaintext.
        # A compare-and-swap prevents an old logout from revoking a rotated login.
        new_digest = hashlib.sha256(secrets.token_urlsafe(32).encode("utf-8")).hexdigest()
        result = self.execute(
            """UPDATE service.participant_session
               SET token_digest=decode(:new_digest,'hex')
               WHERE encode(token_digest,'hex')=:old_digest AND expires_at>now()""",
            {"old_digest": old_digest, "new_digest": new_digest},
        )
        if int(result.get("numberOfRecordsUpdated", -1)) != 1:
            raise ValueError("active bearer session required")


class PostgresSensitiveConsentVerifier:
    def __init__(self, accounts: PostgresAccountRepository):
        self.accounts=accounts

    def verify(self, participant: object) -> object:
        session=require_server_participant_context(participant)
        expected=load("beta_privacy")["notices"]["sensitive_information"]["version"]
        self.accounts.require_sensitive_notice_for_participant(
            participant_id=session.participant_id,
            expected_notice_version=expected,
        )
        return _issue_server_sensitive_consent_context(participant=session)
