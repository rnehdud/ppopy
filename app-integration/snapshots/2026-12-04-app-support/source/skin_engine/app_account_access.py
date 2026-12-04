"""Approved access-policy projection, not an authentication/token verifier.

A future trusted server adapter may issue the opaque access context below only
after it has resolved an active account and its consent records. Request JSON
cannot obtain member access by setting account or consent booleans.
"""

from __future__ import annotations

from .app_account_postgres import PostgresAccountRepository
from .app_participant_context import (
    _canonical_participant_id,
    require_server_participant_context,
)
from .config_loader import load
from .app_signup_notices import history_signup_binding


_ISSUER = object()
_SENSITIVE_CONSENT_ISSUER = object()


class ServerSensitiveConsentContext:
    """Participant-bound authority issued after separate sensitive consent."""

    __slots__ = ("_participant_id",)

    def __init__(self, participant_id: str, *, _issuer: object = None):
        if _issuer is not _SENSITIVE_CONSENT_ISSUER:
            raise TypeError("sensitive consent context must be issued by a verifier")
        object.__setattr__(
            self, "_participant_id", _canonical_participant_id(participant_id),
        )

    def require_participant(self, participant_id: str) -> None:
        if self._participant_id != _canonical_participant_id(participant_id):
            raise ValueError("sensitive consent context does not match session")

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("sensitive consent context is immutable")


def _issue_server_sensitive_consent_context(
    *, participant: object,
) -> ServerSensitiveConsentContext:
    """Issue only after the separate sensitive-consent verifier succeeds."""
    session = require_server_participant_context(participant)
    return ServerSensitiveConsentContext(
        session.participant_id,
        _issuer=_SENSITIVE_CONSENT_ISSUER,
    )


def _require_server_sensitive_consent_context(
    value: object,
) -> ServerSensitiveConsentContext:
    if type(value) is not ServerSensitiveConsentContext:
        raise ValueError("server sensitive consent context required")
    return value


class AccountAccessService:
    """Issue member access from active account and consent capabilities.

    Baseline issuance cannot grant sensitive processing or history storage.
    Sensitive issuance requires a separate participant-bound verifier result.
    A retained context never carries history-storage authority; record storage
    must use :meth:`requirement` so current PostgreSQL consent is rechecked.
    """

    def __init__(self, accounts: PostgresAccountRepository):
        self.accounts = accounts

    def _require_current_member_notices(self, participant_id: str) -> None:
        privacy = load("beta_privacy")
        notices = privacy["notices"]
        self.accounts.require_member_notices_for_participant(
            participant_id=participant_id,
            expected_service_terms_version=notices["service_terms"]["version"],
            expected_general_privacy_version=(
                notices["general_personal_information"]["version"]
            ),
        )

    def _require_current_sensitive_consent(self, participant_id: str) -> None:
        privacy = load("beta_privacy")
        expected = privacy["notices"]["sensitive_information"]["version"]
        self.accounts.require_sensitive_notice_for_participant(
            participant_id=participant_id,
            expected_notice_version=expected,
        )
        binding=history_signup_binding(load("app_history_consent"),privacy,
            load("app_login_plan")["protection_session"]["required_notice_keys"])
        if (binding is not None and binding[0]=="sensitive_information"
                and not self.accounts.access_state_for_participant(participant_id=participant_id)["history_storage_consented"]):
            raise ValueError("active merged sensitive consent required")

    def verify_notice_acceptance(self, *, participant: object, sensitive_consent: object) -> None:
        """Session receipt only; issues no processing capability or storage grant."""
        session=require_server_participant_context(participant)
        consent=_require_server_sensitive_consent_context(sensitive_consent)
        consent.require_participant(session.participant_id)
        self._require_current_member_notices(session.participant_id)
        self.accounts.require_sensitive_notice_for_participant(participant_id=session.participant_id,
            expected_notice_version=load("beta_privacy")["notices"]["sensitive_information"]["version"])
        self.accounts.account_for_participant(participant_id=session.participant_id)

    def member_context(self, *, participant: object) -> "ServerAccountAccessContext":
        session = require_server_participant_context(participant)
        self._require_current_member_notices(session.participant_id)
        self.accounts.access_state_for_participant(
            participant_id=session.participant_id,
        )
        return _issue_server_account_access_context(participant=session)

    def sensitive_context(
        self,
        *,
        participant: object,
        sensitive_consent: object,
    ) -> "ServerAccountAccessContext":
        """Issue personalization access without durable history authority."""
        session = require_server_participant_context(participant)
        consent = _require_server_sensitive_consent_context(sensitive_consent)
        consent.require_participant(session.participant_id)
        self._require_current_member_notices(session.participant_id)
        self._require_current_sensitive_consent(session.participant_id)
        self.accounts.access_state_for_participant(
            participant_id=session.participant_id,
        )
        return _issue_server_account_access_context(
            participant=session,
            sensitive_consent_verified=True,
            history_storage_consented=False,
        )

    def requirement(
        self,
        action: str,
        *,
        participant: object | None = None,
        sensitive_consent: object | None = None,
    ) -> str:
        """Resolve an action against current account and history-consent state.

        Future request handlers should use this method instead of retaining an
        access context between requests.  In particular, record storage reads
        the current consent row on every authorization attempt, so a context
        issued before withdrawal cannot keep storage access open.
        """
        policy = load("app_login_plan")
        if action in policy["public_actions"]:
            return account_requirement(action)
        if action not in policy["member_actions"]:
            raise ValueError("unknown action")
        if participant is None:
            return "login_required"

        session = require_server_participant_context(participant)
        self._require_current_member_notices(session.participant_id)
        state = self.accounts.access_state_for_participant(
            participant_id=session.participant_id,
        )
        sensitive_verified = False
        if sensitive_consent is not None:
            consent = _require_server_sensitive_consent_context(sensitive_consent)
            consent.require_participant(session.participant_id)
            self._require_current_sensitive_consent(session.participant_id)
            sensitive_verified = True
        context = _issue_server_account_access_context(
            participant=session,
            sensitive_consent_verified=sensitive_verified,
            history_storage_consented=(
                sensitive_verified and state["history_storage_consented"]
            ),
        )
        return account_requirement(action, context=context, participant=session)


class ServerAccountAccessContext:
    """Ephemeral member and consent authority issued from server state."""

    __slots__ = (
        "_participant_id",
        "_sensitive_consent_verified",
        "_history_storage_consented",
    )

    def __init__(
        self,
        *,
        participant_id: str,
        sensitive_consent_verified: bool,
        history_storage_consented: bool,
        _issuer: object = None,
    ):
        if _issuer is not _ISSUER:
            raise TypeError("server account access context must be issued by an adapter")
        if type(sensitive_consent_verified) is not bool or type(history_storage_consented) is not bool:
            raise ValueError("verified consent state must be boolean")
        object.__setattr__(
            self, "_participant_id", _canonical_participant_id(participant_id),
        )
        object.__setattr__(
            self, "_sensitive_consent_verified", sensitive_consent_verified,
        )
        object.__setattr__(
            self, "_history_storage_consented", history_storage_consented,
        )

    @property
    def sensitive_consent_verified(self) -> bool:
        return self._sensitive_consent_verified

    @property
    def history_storage_consented(self) -> bool:
        return self._history_storage_consented

    def require_participant(self, participant_id: str) -> None:
        if self._participant_id != _canonical_participant_id(participant_id):
            raise ValueError("account access context does not match session")

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("server account access context is immutable")


def _issue_server_account_access_context(
    *,
    participant: object,
    sensitive_consent_verified: bool = False,
    history_storage_consented: bool = False,
) -> ServerAccountAccessContext:
    """Issue after an authenticated server lookup of current consent state."""
    session = require_server_participant_context(participant)
    return ServerAccountAccessContext(
        participant_id=session.participant_id,
        sensitive_consent_verified=sensitive_consent_verified,
        history_storage_consented=history_storage_consented,
        _issuer=_ISSUER,
    )


def _require_server_account_access_context(value: object) -> ServerAccountAccessContext:
    if type(value) is not ServerAccountAccessContext:
        raise ValueError("server account access context required")
    return value


def account_requirement(
    action: str,
    *,
    context: object | None = None,
    participant: object | None = None,
) -> str:
    policy = load("app_login_plan")
    if action in policy["public_actions"]:
        return "available"
    if action not in policy["member_actions"]:
        raise ValueError("unknown action")
    if context is None:
        return "login_required"
    verified = _require_server_account_access_context(context)
    session = require_server_participant_context(participant)
    verified.require_participant(session.participant_id)
    if action in policy["sensitive_actions"] and not verified.sensitive_consent_verified:
        return "sensitive_consent_required"
    if action == "record_storage" and not verified.history_storage_consented:
        return "history_storage_consent_required"
    return "available"
