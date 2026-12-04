from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF local Apple withdrawal challenge, separate from login and consent.

Issue against the active account's current bearer. After closure rotates that
bearer, only its original HMAC-bound session and nonce can prepare a claim.
The Apple worker consumes the claim after cryptographic identity verification,
and confirms the commit before any code exchange. Ambiguous claims stay held.
No route, native handoff, secret adapter, provider call or purge is activated.
"""
import hashlib
import hmac
import re
import secrets

from tools.p3_a05_retention import _returned_rows
from .app_identity import ServerIdentityContext, _ref
from .app_participant_context import require_server_participant_context
from .config_loader import load

_ISSUER = object()
_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")
_NONCE = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")


def _policy():
    guard_withdrawal_request_review()
    p = load("app_apple_withdrawal_nonce_local")
    if (p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in ("runtime_registered", "public_enabled",
                "provider_live_calls_authorized", "automatic_retry", "whole_erasure_receipt"))
            or p.get("nonce_role") != "miray_app_apple_withdrawal_nonce_service"
            or type(p.get("maximum_challenge_seconds")) is not int
            or not 1 <= p["maximum_challenge_seconds"] <= 300
            or p.get("credential_storage") != "HMAC_references_only"
            or p.get("payload_fields_read") != []):
        raise RuntimeError("Apple withdrawal nonce local policy unavailable")
    return p


class AppleWithdrawalChallengeClaimLocal:
    """Server-issued, immutable claim; never accepted from a client JSON flag."""
    __slots__ = ("_repository", "_args", "_nonce")

    def __init__(self, repository, args, nonce, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("server withdrawal challenge required")
        from types import MappingProxyType
        object.__setattr__(self, "_repository", repository)
        object.__setattr__(self, "_args", MappingProxyType(dict(args)))
        object.__setattr__(self, "_nonce", nonce)

    def __setattr__(self, name, value):
        raise AttributeError("withdrawal challenge is immutable")

    @property
    def expected_nonce(self):
        return self._nonce

    def consume(self, *, identity, account_ref, binding):
        _policy()
        if type(identity) is not ServerIdentityContext:
            raise ValueError("typed verified Apple identity required")
        assertion = identity._normalized_assertion()
        if (assertion["provider"] != "apple" or account_ref != self._args["account_ref"]
                or type(binding) is not tuple or len(binding) != 3
                or assertion["provider_subject_ref"] != binding[0]
                or binding[0] != self._args["subject_ref"]):
            raise ValueError("same withdrawn Apple challenge identity required")
        return self._repository._consume(dict(self._args, withdrawn_at=binding[1], event_hash=binding[2]))


class PostgresAppleWithdrawalNonceLocal:
    def __init__(self, execute, begin, commit, rollback, *, reference_key):
        _policy()
        if not all(callable(x) for x in (execute, begin, commit, rollback)):
            raise ValueError("explicit trusted isolated nonce adapters required")
        if type(reference_key) is not bytes or len(reference_key) < 32:
            raise ValueError("trusted nonce reference key required")
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback
        self._key = reference_key

    def _role(self, tx):
        rows = _returned_rows(self.execute("SELECT current_user AS nonce_role", transaction_id=tx, formatted=True))
        if rows != [{"nonce_role": _policy()["nonce_role"]}]:
            raise RuntimeError("isolated nonce role unconfirmed")

    def _digest(self, kind, value):
        return "sha256:" + hmac.new(self._key,
            f"withdrawal-challenge\0apple\0{kind}\0{value}".encode("ascii"), hashlib.sha256).hexdigest()

    def _session(self, participant, current_token):
        session = require_server_participant_context(participant)
        if type(current_token) is not str or not _TOKEN.fullmatch(current_token):
            raise ValueError("original protection bearer required")
        return {"participant_id": session.participant_id, "session_ref": self._digest("session", current_token)}

    def _rollback(self, tx):
        try:
            if tx is not None: self.rollback(tx)
        except Exception: pass

    def issue(self, *, account_ref, participant, current_token):
        """Issue before closure; no new notice or sensitive consent is required."""
        p = _policy()
        _ref(account_ref, "account_ref")
        args = self._session(participant, current_token)
        nonce = secrets.token_urlsafe(32)
        args.update(account_ref=account_ref, nonce_ref=self._digest("nonce", nonce),
            token_digest=hashlib.sha256(current_token.encode("ascii")).hexdigest(),
            lifetime=p["maximum_challenge_seconds"])
        tx = None
        try:
            tx = self.begin()
            self._role(tx)
            # The reviewed helper holds account, link and session share locks.
            # It exposes no UPDATE right to the caller, and blocks closure until
            # challenge commit. Recheck the bearer/clock after waiting for locks.
            rows = _returned_rows(self.execute("""SELECT service.lock_active_app_history_participant(
                :account_ref,CAST(:participant_id AS uuid)) AS locked""", args, transaction_id=tx, formatted=True))
            if rows != [{"locked": True}]: raise RuntimeError("active bound account required")
            rows = _returned_rows(self.execute("""INSERT INTO service.app_apple_withdrawal_nonce(
                account_ref,participant_id,provider_subject_ref,session_ref,nonce_ref,issued_at,expires_at)
                SELECT a.account_ref,p.participant_id,b.provider_subject_ref,:session_ref,:nonce_ref,
                    t.stamp,LEAST(p.expires_at,t.stamp+:lifetime*interval '1 second')
                FROM identity.app_account a JOIN service.app_account_participant m USING(account_ref)
                JOIN service.participant_session p USING(participant_id)
                JOIN identity.app_auth_binding b USING(account_ref)
                CROSS JOIN (SELECT clock_timestamp() AS stamp) t
                WHERE a.account_ref=:account_ref AND a.state='ACTIVE'
                    AND p.participant_id=CAST(:participant_id AS uuid)
                    AND encode(p.token_digest,'hex')=:token_digest AND p.expires_at>t.stamp+interval '1 second'
                    AND b.provider='apple'
                    AND (SELECT count(*) FROM identity.app_auth_binding WHERE account_ref=a.account_ref)=1
                ON CONFLICT(account_ref) DO UPDATE SET participant_id=EXCLUDED.participant_id,
                    provider_subject_ref=EXCLUDED.provider_subject_ref,session_ref=EXCLUDED.session_ref,
                    nonce_ref=EXCLUDED.nonce_ref,issued_at=EXCLUDED.issued_at,expires_at=EXCLUDED.expires_at
                WHERE service.app_apple_withdrawal_nonce.claimed_at IS NULL
                RETURNING to_char(issued_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS issued_at,
                    to_char(expires_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at""",
                args, transaction_id=tx, formatted=True))
            if len(rows) != 1 or set(rows[0]) != {"issued_at", "expires_at"} or any(type(v) is not str for v in rows[0].values()):
                raise RuntimeError("challenge unavailable")
            self.commit(tx)
            return {"nonce": nonce, "issued_at": rows[0]["issued_at"], "expires_at": rows[0]["expires_at"]}
        except Exception:
            self._rollback(tx)
            raise RuntimeError("withdrawal challenge issuance unconfirmed") from None

    _MATCH = """n.account_ref=:account_ref AND n.participant_id=CAST(:participant_id AS uuid)
        AND n.session_ref=:session_ref AND n.nonce_ref=:nonce_ref AND n.claimed_at IS NULL
        AND n.expires_at>clock_timestamp() AND n.issued_at<=a.withdrawn_at
        AND a.state='WITHDRAWN' AND a.created_at<=n.issued_at
        AND b.provider='apple' AND b.provider_subject_ref=n.provider_subject_ref
        AND m.account_ref=n.account_ref AND m.participant_id=n.participant_id
        AND (SELECT count(*) FROM identity.app_auth_binding WHERE account_ref=a.account_ref)=1
        AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=a.account_ref
            AND actor_role='participant' AND action='app_account_withdrawal_requested'
            AND zone='app_account_history' AND outcome='allowed')=1"""

    def prepare(self, *, account_ref, participant, original_token, nonce):
        """Trusted server flow retains the pre-closure context; no bearer login."""
        _policy()
        _ref(account_ref, "account_ref")
        args = self._session(participant, original_token)
        if type(nonce) is not str or not _NONCE.fullmatch(nonce):
            raise ValueError("valid withdrawal nonce required")
        args.update(account_ref=account_ref, nonce_ref=self._digest("nonce", nonce))
        tx = None
        try:
            tx = self.begin()
            self._role(tx)
            rows = _returned_rows(self.execute("""SELECT b.provider_subject_ref AS subject_ref
                FROM service.app_apple_withdrawal_nonce n JOIN identity.app_account a USING(account_ref)
                JOIN identity.app_auth_binding b USING(account_ref)
                JOIN service.app_account_participant m ON m.participant_id=n.participant_id
                WHERE """ + self._MATCH, args, transaction_id=tx, formatted=True))
            if len(rows) != 1 or set(rows[0]) != {"subject_ref"}: raise RuntimeError("challenge unavailable")
            _ref(rows[0]["subject_ref"], "subject_ref")
            self.commit(tx)
            return AppleWithdrawalChallengeClaimLocal(self, dict(args, subject_ref=rows[0]["subject_ref"]), nonce, _issuer=_ISSUER)
        except Exception:
            self._rollback(tx)
            raise RuntimeError("same withdrawn session challenge unconfirmed") from None

    def _consume(self, args):
        """Called after Apple signature/nonce/subject verification, before HTTP."""
        _policy()
        tx = None
        try:
            tx = self.begin()
            self._role(tx)
            rows = _returned_rows(self.execute("""UPDATE service.app_apple_withdrawal_nonce n
                SET claimed_at=clock_timestamp(),withdrawal_event_hash=:event_hash
                FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
                JOIN service.app_account_participant m USING(account_ref)
                JOIN audit.access_event e ON e.subject_ref=a.account_ref
                WHERE n.account_ref=a.account_ref AND """ + self._MATCH + """
                  AND b.provider_subject_ref=:subject_ref AND a.withdrawn_at=CAST(:withdrawn_at AS timestamptz)
                  AND e.event_hash=:event_hash AND e.actor_role='participant'
                  AND e.action='app_account_withdrawal_requested' AND e.zone='app_account_history' AND e.outcome='allowed'
                RETURNING n.withdrawal_event_hash""", args, transaction_id=tx, formatted=True))
            if rows != [{"withdrawal_event_hash": args["event_hash"]}]: raise RuntimeError("challenge held")
            self.commit(tx)
            return True
        except Exception:
            self._rollback(tx)
            raise RuntimeError("withdrawal challenge claim unconfirmed; exchange not sent") from None
