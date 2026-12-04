from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF isolated Apple code exchange/revocation; no runtime or network defaults.

An explicitly supplied server nonce, signing key and HTTP adapter are required.
Credentials live only for this invocation and never enter SQL or receipts. An
optional isolated durable journal admits both requests before dispatch; live
activation still requires source authority, nonce issuance and native handoff.
"""
import base64
from datetime import datetime, timezone
import json
import re
from threading import Lock
from types import MappingProxyType
from urllib.parse import urlencode

from .app_apple_identity import AppleIdTokenVerifier, _unique_object
from .app_identity import _ref, require_server_identity_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_provider_withdrawal_binding_local import read_closed_provider_binding_local
from .app_provider_revoke_journal_local import PostgresProviderRevokeJournalLocal, _issue_closed_revoke_authority
from .app_apple_withdrawal_nonce_local import AppleWithdrawalChallengeClaimLocal
from .config_loader import load

_OPAQUE = re.compile(r"[A-Za-z0-9._~+/=-]{16,4096}\Z")
_APPLE_ID = re.compile(r"[A-Z0-9]{10}\Z")


def _policy():
    guard_withdrawal_request_review()
    p = load("app_apple_withdrawal_revoke_local")
    if (p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in (
                "runtime_registered", "public_enabled", "provider_live_calls_authorized",
                "automatic_retry", "whole_erasure_receipt", "durable_admission_connected",
                "native_authorization_code_connected"))
            or p.get("reader_role") != "miray_app_provider_withdrawal_reader"
            or p.get("exchange_url") != "https://appleid.apple.com/auth/token"
            or p.get("revoke_url") != "https://appleid.apple.com/auth/revoke"
            or p.get("credential_storage") != "none" or p.get("payload_fields_read") != []
            or p.get("acknowledgement_storage") != "optional_isolated_journal"
            or any(type(p.get(k)) is not int or p[k] <= 0 for k in (
                "http_timeout_seconds", "maximum_response_bytes", "maximum_identity_age_seconds",
                "client_secret_lifetime_seconds"))
            or p["http_timeout_seconds"] > 3 or p["maximum_response_bytes"] > 16384
            or p["maximum_identity_age_seconds"] > 30 or p["client_secret_lifetime_seconds"] > 300):
        raise RuntimeError("Apple revocation local policy unavailable")
    return p


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class AppleWithdrawalRevokeLocal:
    """Prove a withdrawn binding, verify both ID tokens, revoke once.

    The trusted adapter must issue one HTTPS request with no redirects, replay,
    cookies or credential/exception/body logging. No adapter is provided here.
    A failed code exchange may have consumed the code, so it is never retried.
    An absent/malformed revocation ACK never means full erasure completed.
    """

    def __init__(self, execute, begin, commit, rollback, *, request, reference_key,
                 client_id, team_id, key_id, signing_key, expected_nonce, jwks_loader, clock=None, journal=None,
                 challenge_claim=None, subject_reference_key=None):
        _policy()
        from .app_withdrawal_reference_keys_local import subject_reference_key_local
        self._identity_reference_key = subject_reference_key_local(reference_key, subject_reference_key)
        if not all(callable(x) for x in (execute, begin, commit, rollback, request, jwks_loader)):
            raise ValueError("explicit trusted DB, key loader and single-attempt HTTP adapters required")
        if (type(team_id) is not str or not _APPLE_ID.fullmatch(team_id)
                or type(key_id) is not str or not _APPLE_ID.fullmatch(key_id)):
            raise ValueError("trusted Apple team and key IDs required")
        from cryptography.hazmat.primitives.asymmetric import ec
        if not isinstance(signing_key, ec.EllipticCurvePrivateKey) or not isinstance(signing_key.curve, ec.SECP256R1):
            raise ValueError("explicit trusted Apple P-256 signing key required")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._verifier = AppleIdTokenVerifier(audience=client_id, expected_nonce=expected_nonce,
            jwks_loader=jwks_loader, clock=lambda: self._now().timestamp())
        self._normalizer = ProviderIdentityNormalizer("apple", verify_credential=self._verifier,
            reference_key=self._identity_reference_key, clock=self._clock)
        self._execute, self._begin, self._commit, self._rollback = execute, begin, commit, rollback
        self._request = request
        self._client_id, self._team_id, self._key_id = client_id, team_id, key_id
        self._signing_key = signing_key
        if journal is not None and type(journal) is not PostgresProviderRevokeJournalLocal:
            raise ValueError("typed isolated provider journal required")
        if challenge_claim is not None and (type(challenge_claim) is not AppleWithdrawalChallengeClaimLocal
                or challenge_claim.expected_nonce != expected_nonce or journal is None):
            raise ValueError("typed matching withdrawal challenge and durable journal required")
        self._challenge_claim = challenge_claim
        self._journal, self._reference_key, self._expected_nonce = journal, reference_key, expected_nonce
        self._admission = Lock()

    def _now(self):
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0:
            raise RuntimeError("trusted UTC clock required")
        return now

    def _binding(self, account_ref):
        return read_closed_provider_binding_local(self._execute, self._begin, self._commit,
            self._rollback, account_ref=account_ref, provider="apple")

    def _client_secret(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        now = int(self._now().timestamp())
        header = {"alg": "ES256", "kid": self._key_id}
        claims = {"iss": self._team_id, "iat": now, "exp": now + _policy()["client_secret_lifetime_seconds"],
            "aud": "https://appleid.apple.com", "sub": self._client_id}
        message = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in (header, claims))
        r, s = utils.decode_dss_signature(self._signing_key.sign(message.encode(), ec.ECDSA(hashes.SHA256())))
        return message + "." + _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))

    def _post(self, url, form):
        return self._request(url, headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            data=urlencode(form).encode("ascii"), timeout=_policy()["http_timeout_seconds"], allow_redirects=False)

    def _fresh(self, verified_at, account_ref, binding):
        current = self._binding(account_ref)
        age = (self._now() - verified_at).total_seconds()
        if not 0 <= age <= _policy()["maximum_identity_age_seconds"] or current != binding:
            raise RuntimeError("verified withdrawal binding changed or expired")

    @staticmethod
    def _result(account_ref, binding, *, exchange_attempts, revoke_attempts, acknowledged=False, confirmed=False,
                journal_connected=False, persisted=False):
        return MappingProxyType({"account_ref": account_ref, "provider": "apple", "withdrawn_at": binding[1],
            "withdrawal_event_hash": binding[2], "exchange_attempts": exchange_attempts,
            "revoke_attempts": revoke_attempts, "provider_acknowledged": acknowledged,
            "authority_confirmed_after_dispatch": confirmed,
            "state": ("acknowledged_recorded_local_only" if persisted else "acknowledged_local_only")
                if acknowledged and confirmed else "unconfirmed",
            "durable_admission_connected": journal_connected, "acknowledgement_persisted": persisted,
            "operationally_eligible": False, "metadata_deleted": False, "whole_deletion_completed": False})

    def run(self, *, account_ref, id_token, authorization_code, original_identity=None):
        _policy()
        _ref(account_ref, "account_ref")
        if type(authorization_code) is not str or not _OPAQUE.fullmatch(authorization_code) or len(authorization_code) > 1024:
            raise ValueError("valid Apple authorization code required")
        if not self._admission.acquire(blocking=False):
            raise RuntimeError("revocation already attempted; durable recovery required")
        # Never release: even a failed exchange may already have consumed code.
        binding = self._binding(account_ref)
        try:
            identity = self._normalizer.verify(id_token)
            if identity._normalized_assertion()["provider_subject_ref"] != binding[0]:
                raise RuntimeError("different Apple account")
            verified_at = identity.verified_at
            if original_identity is not None:
                original = require_server_identity_context(original_identity)
                if (original.provider != "apple"
                        or original._normalized_assertion()["provider_subject_ref"] != binding[0]
                        or original.verified_at > verified_at):
                    raise RuntimeError("original Apple closure identity unconfirmed")
                verified_at = original.verified_at
            self._fresh(verified_at, account_ref, binding)
            secret = self._client_secret()
            self._fresh(verified_at, account_ref, binding)
        except Exception:
            raise RuntimeError("same withdrawn Apple identity unconfirmed; exchange not sent") from None
        result = lambda **kw: self._result(account_ref, binding, journal_connected=self._journal is not None, **kw)
        authority = _issue_closed_revoke_authority(identity, account_ref=account_ref, binding=binding,
            code=authorization_code, nonce=self._expected_nonce, reference_key=self._reference_key)
        if self._challenge_claim is not None:
            self._challenge_claim.consume(identity=identity, account_ref=account_ref, binding=binding)
        dispatch = self._journal.reserve_exchange(authority) if self._journal is not None else None
        try:
            self._fresh(verified_at, account_ref, binding)
        except Exception:
            persisted = self._journal.record(authority, dispatch, phase="exchange", acknowledged=False,
                authority_confirmed=False) if self._journal is not None else False
            return result(exchange_attempts=0, revoke_attempts=0, persisted=persisted)
        try:
            response = self._post(_policy()["exchange_url"], {"client_id": self._client_id,
                "client_secret": secret, "code": authorization_code, "grant_type": "authorization_code"})
            if (type(response.status_code) is not int or response.status_code != 200
                    or type(response.content) is not bytes or len(response.content) > _policy()["maximum_response_bytes"]):
                raise RuntimeError("token response unconfirmed")
            body = json.loads(response.content, object_pairs_hook=_unique_object)
            if (type(body) is not dict or set(body) != {"access_token", "refresh_token", "id_token", "token_type", "expires_in"}
                    # Apple's TokenResponse documents lowercase "bearer";
                    # OAuth token types are case-insensitive (RFC 6749 §7.1).
                    or type(body["token_type"]) is not str or body["token_type"].lower() != "bearer"
                    or type(body["expires_in"]) is not int or body["expires_in"] <= 0
                    or any(type(body[k]) is not str or not _OPAQUE.fullmatch(body[k]) for k in ("access_token", "refresh_token"))):
                raise RuntimeError("token response unconfirmed")
            # The code's actual token response must independently verify against
            # the same nonce, signature, audience and existing HMAC account key.
            exchanged = self._normalizer.verify(body["id_token"])
            if exchanged._normalized_assertion()["provider_subject_ref"] != binding[0]:
                raise RuntimeError("code belongs to another Apple account")
            # Bound the whole operation to the original verification, not a
            # renewed clock from the exchange. Never extend authorization age.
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
            response = self._post(_policy()["revoke_url"], {"client_id": self._client_id,
                "client_secret": secret, "token": body["refresh_token"], "token_type_hint": "refresh_token"})
            # Apple documents an empty body, including already-invalid tokens.
            # This ACK is not proof of fresh revocation or whole data deletion.
            acknowledged = (type(response.status_code) is int and response.status_code == 200
                and type(response.content) is bytes and response.content == b"")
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
