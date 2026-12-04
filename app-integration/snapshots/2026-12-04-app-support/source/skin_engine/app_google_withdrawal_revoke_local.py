from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF Google serverAuthCode exchange/revoke, no runtime or HTTP defaults.

No client userID or verification boolean authorizes revocation. Both initial and
exchange ID tokens must verify cryptographically for the trusted server client
and match the closed account. A code's access token is never retained. Google
project-wide scope and durable/native/secret handoffs require separate review.
"""
from datetime import datetime, timezone
import json
from threading import Lock
from types import MappingProxyType
from urllib.parse import urlencode

from .app_apple_identity import _unique_object
from .app_apple_withdrawal_revoke_local import _OPAQUE
from .app_google_identity import GoogleIdTokenVerifier
from .app_identity import _ref, require_server_identity_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_provider_withdrawal_binding_local import read_closed_provider_binding_local
from .app_provider_revoke_journal_local import PostgresProviderRevokeJournalLocal, _issue_closed_revoke_authority
from .config_loader import load


def _policy():
    guard_withdrawal_request_review()
    p = load("app_google_withdrawal_revoke_local")
    if (p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in (
                "runtime_registered", "public_enabled", "provider_live_calls_authorized",
                "automatic_retry", "whole_erasure_receipt", "durable_admission_connected",
                "native_authorization_code_connected"))
            or p.get("reader_role") != "miray_app_provider_withdrawal_reader"
            or p.get("exchange_url") != "https://oauth2.googleapis.com/token"
            or p.get("revoke_url") != "https://oauth2.googleapis.com/revoke"
            or p.get("redirect_uri") != ""
            or p.get("credential_storage") != "none" or p.get("payload_fields_read") != []
            or p.get("acknowledgement_storage") != "optional_isolated_journal"
            or p.get("revocation_scope") != "all_oauth_scopes_in_existing_google_project"
            or p.get("allowed_exchange_scopes") != ["openid", "email", "profile",
                "https://www.googleapis.com/auth/userinfo.email", "https://www.googleapis.com/auth/userinfo.profile"]
            or any(type(p.get(k)) is not int or p[k] <= 0 for k in (
                "http_timeout_seconds", "maximum_response_bytes", "maximum_identity_age_seconds"))
            or p["http_timeout_seconds"] > 3 or p["maximum_response_bytes"] > 16384
            or p["maximum_identity_age_seconds"] > 30):
        raise RuntimeError("Google revocation local policy unavailable")
    return p


class GoogleWithdrawalRevokeLocal:
    """One isolated attempt only, never an operational deletion receipt.

    Revoke uses the validated code's access token, because a subsequent token
    exchange may omit refresh_token. Missing/unknown ACK never permits replay.
    Request adapters must make one request without redirects, retries, cookies
    or credential-bearing logs. Certificate fetching is explicitly supplied.
    """

    def __init__(self, execute, begin, commit, rollback, *, request, reference_key,
                 client_id, client_secret, certificate_request, clock=None, journal=None, subject_reference_key=None):
        _policy()
        from .app_withdrawal_reference_keys_local import subject_reference_key_local
        self._identity_reference_key = subject_reference_key_local(reference_key, subject_reference_key)
        if not all(callable(x) for x in (execute, begin, commit, rollback, request, certificate_request)):
            raise ValueError("explicit trusted DB, certificate and single-attempt HTTP adapters required")
        if type(client_secret) is not str or not _OPAQUE.fullmatch(client_secret):
            raise ValueError("explicit trusted Google client secret required")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._normalizer = ProviderIdentityNormalizer("google",
            verify_credential=GoogleIdTokenVerifier(audience=client_id, request=certificate_request),
            reference_key=self._identity_reference_key, clock=self._clock)
        self._execute, self._begin, self._commit, self._rollback = execute, begin, commit, rollback
        self._request, self._client_id, self._client_secret = request, client_id, client_secret
        if journal is not None and type(journal) is not PostgresProviderRevokeJournalLocal:
            raise ValueError("typed isolated provider journal required")
        self._journal, self._reference_key = journal, reference_key
        self._admission = Lock()

    def _binding(self, account_ref):
        return read_closed_provider_binding_local(self._execute, self._begin, self._commit,
            self._rollback, account_ref=account_ref, provider="google")

    def _fresh(self, verified_at, account_ref, binding):
        current = self._binding(account_ref)
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0:
            raise RuntimeError("trusted UTC clock required")
        if (not 0 <= (now - verified_at).total_seconds() <= _policy()["maximum_identity_age_seconds"]
                or current != binding):
            raise RuntimeError("verified withdrawal binding changed or expired")

    def _post(self, url, form):
        return self._request(url, headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            data=urlencode(form).encode("ascii"), timeout=_policy()["http_timeout_seconds"], allow_redirects=False)

    @staticmethod
    def _result(account_ref, binding, *, exchange_attempts, revoke_attempts, acknowledged=False, confirmed=False,
                journal_connected=False, persisted=False):
        return MappingProxyType({"account_ref": account_ref, "provider": "google", "withdrawn_at": binding[1],
            "withdrawal_event_hash": binding[2], "exchange_attempts": exchange_attempts,
            "revoke_attempts": revoke_attempts, "provider_acknowledged": acknowledged,
            "authority_confirmed_after_dispatch": confirmed,
            "state": ("acknowledged_recorded_local_only" if persisted else "acknowledged_local_only")
                if acknowledged and confirmed else "unconfirmed",
            "revocation_scope": _policy()["revocation_scope"],
            "durable_admission_connected": journal_connected, "acknowledgement_persisted": persisted,
            "operationally_eligible": False, "metadata_deleted": False, "whole_deletion_completed": False})

    def run(self, *, account_ref, id_token, server_auth_code, original_identity=None):
        _policy()
        _ref(account_ref, "account_ref")
        if type(server_auth_code) is not str or not _OPAQUE.fullmatch(server_auth_code) or len(server_auth_code) > 1024:
            raise ValueError("valid Google server authorization code required")
        if not self._admission.acquire(blocking=False):
            raise RuntimeError("revocation already attempted; durable recovery required")
        binding = self._binding(account_ref)
        try:
            identity = self._normalizer.verify(id_token)
            if identity._normalized_assertion()["provider_subject_ref"] != binding[0]:
                raise RuntimeError("different Google account")
            verified_at = identity.verified_at
            if original_identity is not None:
                original = require_server_identity_context(original_identity)
                if (original.provider != "google"
                        or original._normalized_assertion()["provider_subject_ref"] != binding[0]
                        or original.verified_at > verified_at):
                    raise RuntimeError("original Google closure identity unconfirmed")
                verified_at = original.verified_at
            self._fresh(verified_at, account_ref, binding)
        except Exception:
            raise RuntimeError("same withdrawn Google identity unconfirmed; exchange not sent") from None
        result = lambda **kw: self._result(account_ref, binding, journal_connected=self._journal is not None, **kw)
        authority = _issue_closed_revoke_authority(identity, account_ref=account_ref, binding=binding,
            code=server_auth_code, nonce=None, reference_key=self._reference_key)
        dispatch = self._journal.reserve_exchange(authority) if self._journal is not None else None
        try:
            self._fresh(verified_at, account_ref, binding)
        except Exception:
            persisted = self._journal.record(authority, dispatch, phase="exchange", acknowledged=False,
                authority_confirmed=False) if self._journal is not None else False
            return result(exchange_attempts=0, revoke_attempts=0, persisted=persisted)
        try:
            response = self._post(_policy()["exchange_url"], {"client_id": self._client_id,
                "client_secret": self._client_secret, "code": server_auth_code,
                "grant_type": "authorization_code", "redirect_uri": _policy()["redirect_uri"]})
            if (type(response.status_code) is not int or response.status_code != 200
                    or type(response.content) is not bytes or len(response.content) > _policy()["maximum_response_bytes"]):
                raise RuntimeError("token response unconfirmed")
            body = json.loads(response.content, object_pairs_hook=_unique_object)
            required = {"access_token", "id_token", "token_type", "expires_in", "scope"}
            if (type(body) is not dict or not required.issubset(body) or not set(body).issubset(required | {"refresh_token"})
                    or body["token_type"] != "Bearer" or type(body["expires_in"]) is not int or body["expires_in"] <= 0
                    or type(body["access_token"]) is not str or not _OPAQUE.fullmatch(body["access_token"])
                    or type(body["scope"]) is not str or not body["scope"].split()
                    or not set(body["scope"].split()).issubset(_policy()["allowed_exchange_scopes"])
                    or "openid" not in body["scope"].split()):
                raise RuntimeError("token response unconfirmed")
            exchanged = self._normalizer.verify(body["id_token"])
            if exchanged._normalized_assertion()["provider_subject_ref"] != binding[0]:
                raise RuntimeError("code belongs to another Google account")
            self._fresh(verified_at, account_ref, binding)
        except Exception:
            persisted = self._journal.record(authority, dispatch, phase="exchange", acknowledged=False,
                authority_confirmed=False) if self._journal is not None else False
            return result(exchange_attempts=1, revoke_attempts=0, persisted=persisted)
        if self._journal is not None and not self._journal.reserve_revoke(authority, dispatch):
            return result(exchange_attempts=1, revoke_attempts=0)
        try:
            self._fresh(verified_at, account_ref, binding)
        except Exception:
            persisted = self._journal.record(authority, dispatch, phase="revoke", acknowledged=False,
                authority_confirmed=False) if self._journal is not None else False
            return result(exchange_attempts=1, revoke_attempts=0, persisted=persisted)
        acknowledged = False
        try:
            response = self._post(_policy()["revoke_url"], {"token": body["access_token"]})
            if (type(response.status_code) is int and response.status_code == 200
                    and type(response.content) is bytes and len(response.content) <= _policy()["maximum_response_bytes"]):
                acknowledged = response.content == b"" or json.loads(response.content, object_pairs_hook=_unique_object) == {}
        except Exception:
            pass
        try:
            confirmed = self._binding(account_ref) == binding
        except Exception:
            confirmed = False
        persisted = self._journal.record(authority, dispatch, phase="revoke", acknowledged=acknowledged,
            authority_confirmed=confirmed) if self._journal is not None else False
        return result(exchange_attempts=1, revoke_attempts=1, acknowledged=acknowledged,
            confirmed=confirmed, persisted=persisted)
