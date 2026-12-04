from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF local composition: fresh identity -> atomic closure -> durable revoke.

All adapters, keys and typed server contexts are explicit. The closure guard
uses the original bearer digest and live provider binding under the existing
account/session transaction locks. Apple additionally needs its original
issued challenge. No native HTTP route, SDK login, live provider or purge is
activated. Unknown closure commit or provider ACK never permits replay.
"""
from datetime import datetime, timezone
import hashlib
import hmac
from threading import Lock
from types import MappingProxyType

from tools.p3_a05_retention import _returned_rows
from .app_account_withdrawal import PostgresAppAccountWithdrawalRepository
from .app_apple_withdrawal_nonce_local import PostgresAppleWithdrawalNonceLocal, _TOKEN, _NONCE
from .app_apple_withdrawal_revoke_local import AppleWithdrawalRevokeLocal, _OPAQUE
from .app_google_withdrawal_revoke_local import GoogleWithdrawalRevokeLocal
from .app_kakao_identity import KakaoAccessTokenVerifier, _ACCESS_TOKEN
from .app_kakao_withdrawal_unlink_local import KakaoWithdrawalUnlinkLocal, PostgresKakaoUnlinkJournalLocal
from .app_identity import require_server_identity_context
from .app_participant_context import require_server_participant_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_provider_revoke_journal_local import PostgresProviderRevokeJournalLocal
from .config_loader import load

_ISSUER = object()


def _policy():
    guard_withdrawal_request_review()
    p = load("app_provider_withdrawal_close_local")
    if (p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in ("runtime_registered", "public_enabled",
                "provider_live_calls_authorized", "automatic_retry", "whole_erasure_receipt",
                "native_transport_connected"))
            or p.get("credential_storage") != "invocation_memory_only_no_logs"
            or p.get("durable_dispatch_required") is not True
            or p.get("atomic_close_providers") != ["apple", "google", "kakao"]
            or p.get("kakao_credential") != "explicit_same_app_access_token_original_verification_deadline"
            or type(p.get("maximum_identity_age_seconds")) is not int
            or not 1 <= p["maximum_identity_age_seconds"] <= 30):
        raise RuntimeError("provider withdrawal closure local policy unavailable")
    return p


class VerifiedProviderWithdrawalCloseLocal:
    """Opaque one-transaction capability; holds HMAC/digest references only."""
    __slots__ = ("_participant", "_args", "_locked_account", "_transaction")

    def __init__(self, participant, args, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("server-verified closure authority required")
        object.__setattr__(self, "_participant", participant)
        object.__setattr__(self, "_args", MappingProxyType(args))
        object.__setattr__(self, "_locked_account", None)
        object.__setattr__(self, "_transaction", None)

    def __setattr__(self, name, value):
        raise AttributeError("closure authority is immutable")

    def __repr__(self):
        return "<VerifiedProviderWithdrawalCloseLocal redacted>"

    def _check(self, execute, account_ref, transaction_id, *, original_session):
        p = _policy()
        args = dict(self._args, account_ref=account_ref, age=p["maximum_identity_age_seconds"],
            original_session=original_session)
        rows = _returned_rows(execute("""SELECT service.lock_active_app_provider_withdrawal_identity(
            :account_ref,CAST(:participant_id AS uuid),:provider,:subject_ref,:token_digest,
            CAST(:verified_at AS timestamptz),:age,:session_ref,:nonce_ref,:original_session) AS locked""",
            args, transaction_id=transaction_id, formatted=True))
        if rows != [{"locked": True}]:
            raise RuntimeError("same active provider session unconfirmed; account not closed")

    def lock_before_close(self, execute, *, account_ref, transaction_id):
        if self._transaction is not None:
            raise RuntimeError("closure authority already used")
        # Reserve even on failure. A capability cannot be moved into another
        # transaction after rollback or an unknown commit acknowledgement.
        object.__setattr__(self, "_transaction", transaction_id)
        object.__setattr__(self, "_locked_account", account_ref)
        self._check(execute, account_ref, transaction_id, original_session=True)

    def recheck_before_commit(self, execute, *, account_ref, transaction_id):
        if self._transaction is None or self._transaction != transaction_id or self._locked_account != account_ref:
            raise RuntimeError("original closure transaction required")
        self._check(execute, account_ref, transaction_id, original_session=False)


def require_close_authority_local(value, participant):
    _policy()
    session = require_server_participant_context(participant)
    if type(value) is not VerifiedProviderWithdrawalCloseLocal or value._participant != session.participant_id:
        raise ValueError("same typed provider closure authority required")
    return value


def _issue_close_authority(identity, participant, current_token, reference_key, nonce):
    _policy()
    identity = require_server_identity_context(identity)
    session = require_server_participant_context(participant)
    if identity.provider not in {"apple", "google", "kakao"} or type(current_token) is not str or not _TOKEN.fullmatch(current_token):
        raise ValueError("original provider protection session required")
    if type(reference_key) is not bytes or len(reference_key) < 32:
        raise ValueError("trusted provider reference key required")
    if identity.provider == "apple":
        if type(nonce) is not str or not _NONCE.fullmatch(nonce):
            raise ValueError("original Apple withdrawal challenge required")
    elif nonce is not None:
        raise ValueError("non-Apple withdrawal does not accept an Apple challenge")
    digest = lambda kind, text: "sha256:" + hmac.new(reference_key,
        f"withdrawal-challenge\0apple\0{kind}\0{text}".encode("ascii"), hashlib.sha256).hexdigest()
    args = {"participant_id": session.participant_id, "provider": identity.provider,
        "subject_ref": identity._normalized_assertion()["provider_subject_ref"],
        "token_digest": hashlib.sha256(current_token.encode("ascii")).hexdigest(),
        "verified_at": identity.verified_at.isoformat(),
        "session_ref": digest("session", current_token) if nonce else None,
        "nonce_ref": digest("nonce", nonce) if nonce else None}
    return VerifiedProviderWithdrawalCloseLocal(session.participant_id, args, _issuer=_ISSUER)


class ProviderWithdrawalCloseLocal:
    """One explicit isolated attempt; closure ACK is separate from revoke ACK."""
    def __init__(self, *, withdrawal, normalizer, worker_factory, reference_key,
                 nonce_repository=None, clock=lambda: datetime.now(timezone.utc), subject_reference_key=None):
        _policy()
        from .app_withdrawal_reference_keys_local import subject_reference_key_local
        identity_key = subject_reference_key_local(reference_key, subject_reference_key)
        if (type(withdrawal) is not PostgresAppAccountWithdrawalRepository
                or type(normalizer) is not ProviderIdentityNormalizer
                or normalizer._provider not in {"apple", "google"}
                or not callable(worker_factory) or not callable(clock)
                or type(reference_key) is not bytes or len(reference_key) < 32
                or normalizer._reference_key != identity_key):
            raise ValueError("explicit trusted isolated closure composition required")
        if ((normalizer._provider == "apple" and type(nonce_repository) is not PostgresAppleWithdrawalNonceLocal)
                or (normalizer._provider == "google" and nonce_repository is not None)):
            raise ValueError("provider-specific nonce composition required")
        self._withdrawal, self._normalizer, self._worker_factory = withdrawal, normalizer, worker_factory
        self._key, self._nonces, self._clock = reference_key, nonce_repository, clock
        self._identity_reference_key = identity_key
        self._admission = Lock()

    def __repr__(self):
        return "<ProviderWithdrawalCloseLocal redacted>"

    @staticmethod
    def _result(closed, state, provider_result=None):
        return MappingProxyType({"account_closed": closed, "state": state,
            "provider_result": provider_result, "automatic_retry": False,
            "operationally_eligible": False, "whole_deletion_completed": False})

    def run(self, *, participant, current_token, id_token, authorization_code, nonce=None,
            status_lookup_guard=None):
        _policy()
        session = require_server_participant_context(participant)
        if (type(authorization_code) is not str or not _OPAQUE.fullmatch(authorization_code)
                or len(authorization_code) > 1024 or type(id_token) is not str
                or not 1 <= len(id_token.encode("utf-8")) <= 16384):
            raise ValueError("bounded native credentials required")
        if not self._admission.acquire(blocking=False):
            raise RuntimeError("withdrawal attempt held; no automatic retry")
        # The verifier is an explicit trusted adapter, never a JSON flag.
        try:
            identity = self._normalizer.verify(id_token)
            authority = _issue_close_authority(identity, session, current_token, self._key, nonce)
            account_ref = self._withdrawal.accounts.account_for_participant(participant_id=session.participant_id)
        except Exception:
            return self._result(False, "identity_or_session_unconfirmed_local")
        try:
            if status_lookup_guard is not None:
                from .app_withdrawal_status_lookup_local import WithdrawalStatusCloseGuardLocal
                if type(status_lookup_guard) is not WithdrawalStatusCloseGuardLocal:
                    raise ValueError("typed original lookup guard required")
                status_lookup_guard.bind_verified_credentials(authority, code=authorization_code,
                    nonce=nonce, reference_key=self._key)
            lookup_args = {"withdrawal_status_guard":status_lookup_guard} if status_lookup_guard is not None else {}
            closed = self._withdrawal.request_withdrawal(participant=session,
                provider_reauthentication=authority, **lookup_args)
            if closed.get("account_closed") is not True:
                raise RuntimeError("closure ACK unavailable")
        except Exception:
            # Transaction failures and lost commit ACK cannot be distinguished
            # here. Neither means it is safe to repeat closure or code exchange.
            return self._result(None, "closure_unconfirmed_local")
        try:
            now = self._clock()
            if (not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0
                    or not 0 <= (now - identity.verified_at).total_seconds() < _policy()["maximum_identity_age_seconds"]):
                raise RuntimeError("original identity age expired")
            claim = self._nonces.prepare(account_ref=account_ref, participant=session,
                original_token=current_token, nonce=nonce) if self._nonces else None
            worker = self._worker_factory(claim)
            expected = AppleWithdrawalRevokeLocal if identity.provider == "apple" else GoogleWithdrawalRevokeLocal
            if (type(worker) is not expected or type(worker._journal) is not PostgresProviderRevokeJournalLocal
                    or worker._reference_key != self._key
                    or worker._identity_reference_key != self._identity_reference_key
                    or worker._normalizer._reference_key != self._identity_reference_key
                    or (claim is not None and worker._challenge_claim is not claim)):
                raise RuntimeError("durable original provider composition required")
            # A slow factory must not renew the initial verification deadline.
            now = self._clock()
            if (not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0
                    or not 0 <= (now - identity.verified_at).total_seconds() < _policy()["maximum_identity_age_seconds"]):
                raise RuntimeError("original identity age expired")
            kwargs = {"account_ref": account_ref, "id_token": id_token, "original_identity": identity,
                "authorization_code" if identity.provider == "apple" else "server_auth_code": authorization_code}
            result = worker.run(**kwargs)
            return self._result(True, "closed_with_provider_outcome_local", result)
        except Exception:
            return self._result(True, "closed_provider_unconfirmed_local")


class KakaoWithdrawalCloseLocal:
    """Same-app token -> original atomic close -> durable single unlink.

    Kakao access tokens are not Apple/Google authorization codes or JWTs.
    This composition has no HTTP route or native transport. Both provider
    adapters are supplied explicitly; the initial identity deadline continues
    through post-close verification and journal admission.
    """
    def __init__(self, *, withdrawal, verify_request, expected_app_id,
                 worker_factory, reference_key, clock=lambda: datetime.now(timezone.utc), subject_reference_key=None):
        _policy()
        from .app_withdrawal_reference_keys_local import subject_reference_key_local
        self._identity_reference_key = subject_reference_key_local(reference_key, subject_reference_key)
        if (type(withdrawal) is not PostgresAppAccountWithdrawalRepository
                or not callable(verify_request) or not callable(worker_factory) or not callable(clock)):
            raise ValueError("explicit isolated Kakao closure adapters required")
        self._verifier = KakaoAccessTokenVerifier(expected_app_id=expected_app_id, request=verify_request)
        self._normalizer = ProviderIdentityNormalizer("kakao", verify_credential=self._verifier,
            reference_key=self._identity_reference_key, clock=clock)
        self._withdrawal, self._factory, self._key, self._clock = withdrawal, worker_factory, reference_key, clock
        self._admission = Lock()

    def __repr__(self):
        return "<KakaoWithdrawalCloseLocal redacted>"

    def _fresh(self, identity):
        now = self._clock()
        if (not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0
                or not 0 <= (now - identity.verified_at).total_seconds() < _policy()["maximum_identity_age_seconds"]):
            raise RuntimeError("original Kakao identity expired")

    def run(self, *, participant, current_token, access_token, status_lookup_guard=None):
        _policy()
        session = require_server_participant_context(participant)
        if type(access_token) is not str or not _ACCESS_TOKEN.fullmatch(access_token):
            raise ValueError("bounded native Kakao access token required")
        if not self._admission.acquire(blocking=False):
            raise RuntimeError("withdrawal attempt held; no automatic retry")
        result = ProviderWithdrawalCloseLocal._result
        try:
            identity = self._normalizer.verify(access_token)
            authority = _issue_close_authority(identity, session, current_token, self._key, None)
            account_ref = self._withdrawal.accounts.account_for_participant(participant_id=session.participant_id)
        except Exception:
            return result(False, "identity_or_session_unconfirmed_local")
        try:
            if status_lookup_guard is not None:
                from .app_withdrawal_status_lookup_local import WithdrawalStatusCloseGuardLocal
                if type(status_lookup_guard) is not WithdrawalStatusCloseGuardLocal:
                    raise ValueError("typed original Kakao lookup guard required")
                status_lookup_guard.bind_verified_credentials(authority, code=access_token, nonce=None, reference_key=self._key)
            lookup_args = {"withdrawal_status_guard":status_lookup_guard} if status_lookup_guard is not None else {}
            closed = self._withdrawal.request_withdrawal(participant=session, provider_reauthentication=authority, **lookup_args)
            if closed.get("account_closed") is not True:
                raise RuntimeError("closure ACK unavailable")
        except Exception:
            return result(None, "closure_unconfirmed_local")
        try:
            self._fresh(identity)
            worker = self._factory()
            if (type(worker) is not KakaoWithdrawalUnlinkLocal
                    or type(worker._journal) is not PostgresKakaoUnlinkJournalLocal
                    or worker._reference_key != self._key or worker._verifier._app_id != self._verifier._app_id
                    or worker._identity_reference_key != self._identity_reference_key
                    or worker._journal._original_lookup is not status_lookup_guard):
                raise RuntimeError("durable same-app Kakao composition required")
            self._fresh(identity)
            outcome = worker.run(account_ref=account_ref, access_token=access_token, original_identity=identity)
            return result(True, "closed_with_provider_outcome_local", outcome)
        except Exception:
            return result(True, "closed_provider_unconfirmed_local")
