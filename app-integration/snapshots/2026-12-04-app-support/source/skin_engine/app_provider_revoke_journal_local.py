from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF, token-free Apple/Google admission and outcome journal in isolated PG.

Each code exchange and subsequent revoke is reserved and committed before
dispatch. Ambiguous commits or HTTP acknowledgements remain held; this module
does not provide a retry, credential store, live source authority or purge.
"""
import hashlib
import hmac
import secrets

from tools.p3_a05_retention import _returned_rows
from .app_identity import ServerIdentityContext, _ref
from .config_loader import load

_ISSUER = object()


def _policy():
    guard_withdrawal_request_review()
    p = load("app_provider_revoke_journal_local")
    if (p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in ("runtime_registered", "public_enabled",
                "provider_live_calls_authorized", "automatic_retry", "whole_erasure_receipt"))
            or p.get("journal_role") != "miray_app_provider_revoke_journal_service"
            or p.get("providers") != ["apple", "google"]
            or p.get("credential_storage") != "HMAC_references_only"
            or p.get("payload_fields_read") != []):
        raise RuntimeError("provider journal local policy unavailable")
    return p


class _ClosedRevokeAuthority:
    __slots__ = ("account_ref", "provider", "binding", "code_ref", "nonce_ref")

    def __init__(self, account_ref, provider, binding, code_ref, nonce_ref, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("verified closed provider authority required")
        for name, value in zip(self.__slots__, (account_ref, provider, binding, code_ref, nonce_ref)):
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("provider revoke authority is immutable")


def _issue_closed_revoke_authority(identity, *, account_ref, binding, code, nonce, reference_key):
    """Called only after the existing server token verifier and closed reader."""
    _policy()
    _ref(account_ref, "account_ref")
    if type(identity) is not ServerIdentityContext or type(reference_key) is not bytes or len(reference_key) < 32:
        raise ValueError("typed server identity and trusted reference key required")
    assertion = identity._normalized_assertion()
    provider = assertion["provider"]
    if (provider not in ("apple", "google") or type(binding) is not tuple or len(binding) != 3
            or assertion["provider_subject_ref"] != binding[0]
            or type(code) is not str or not code
            or (provider == "apple" and (type(nonce) is not str or not nonce))
            or (provider == "google" and nonce is not None)):
        raise ValueError("same closed provider identity required")
    digest = lambda kind, value: "sha256:" + hmac.new(reference_key,
        f"withdrawal-revoke\0{provider}\0{kind}\0{value}".encode(), hashlib.sha256).hexdigest()
    return _ClosedRevokeAuthority(account_ref, provider, binding, digest("code", code),
        digest("nonce", nonce) if nonce is not None else None, _issuer=_ISSUER)


class PostgresProviderRevokeJournalLocal:
    """Durable local CAS; new workers cannot reissue held provider requests."""

    def __init__(self, execute, begin, commit, rollback):
        _policy()
        if not all(callable(x) for x in (execute, begin, commit, rollback)):
            raise ValueError("explicit trusted isolated journal adapters required")
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback

    def _role(self, tx):
        rows = _returned_rows(self.execute("SELECT current_user AS journal_role", transaction_id=tx, formatted=True))
        if rows != [{"journal_role": _policy()["journal_role"]}]:
            raise RuntimeError("isolated journal role unconfirmed")

    @staticmethod
    def _args(authority, dispatch=None):
        if type(authority) is not _ClosedRevokeAuthority:
            raise ValueError("typed closed provider authority required")
        return {"account_ref": authority.account_ref, "provider": authority.provider,
            "subject_ref": authority.binding[0], "withdrawn_at": authority.binding[1],
            "event_hash": authority.binding[2], "code_ref": authority.code_ref,
            "nonce_ref": authority.nonce_ref, "dispatch_ref": dispatch}

    # Repeat the metadata predicate at both admissions. Payload and credential
    # tables are not readable by this role. Multiple audit/binding rows hold.
    _GUARD = """a.account_ref=:account_ref AND a.state='WITHDRAWN'
        AND a.withdrawn_at=CAST(:withdrawn_at AS timestamptz) AND a.created_at<=a.withdrawn_at
        AND b.provider=:provider AND b.provider_subject_ref=:subject_ref
        AND e.event_hash=:event_hash AND e.actor_role='participant'
        AND e.action='app_account_withdrawal_requested' AND e.zone='app_account_history' AND e.outcome='allowed'
        AND (SELECT count(*) FROM identity.app_auth_binding WHERE account_ref=a.account_ref)=1
        AND (SELECT count(*) FROM audit.access_event WHERE subject_ref=a.account_ref
            AND actor_role='participant' AND action='app_account_withdrawal_requested'
            AND zone='app_account_history' AND outcome='allowed')=1"""

    def reserve_exchange(self, authority):
        _policy()
        dispatch = "sha256:" + secrets.token_hex(32)
        args = self._args(authority, dispatch)
        tx = None
        try:
            tx = self.begin()
            self._role(tx)
            rows = _returned_rows(self.execute("""INSERT INTO service.app_provider_revoke_journal(
                account_ref,provider,withdrawal_event_hash,withdrawn_at,code_ref,nonce_ref,dispatch_ref,state)
                SELECT a.account_ref,b.provider,e.event_hash,a.withdrawn_at,:code_ref,:nonce_ref,:dispatch_ref,'CODE_EXCHANGE_RESERVED'
                FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
                JOIN audit.access_event e ON e.subject_ref=a.account_ref WHERE """ + self._GUARD + """
                ON CONFLICT DO NOTHING RETURNING dispatch_ref,state""", args, transaction_id=tx, formatted=True))
            if rows != [{"dispatch_ref": dispatch, "state": "CODE_EXCHANGE_RESERVED"}]:
                raise RuntimeError("code exchange held or authority changed")
            self.commit(tx)
            return dispatch
        except Exception:
            try:
                if tx is not None: self.rollback(tx)
            except Exception: pass
            raise RuntimeError("durable admission unconfirmed; code exchange not sent") from None

    def reserve_revoke(self, authority, dispatch_ref):
        _policy()
        _ref(dispatch_ref, "dispatch_ref")
        args = self._args(authority, dispatch_ref)
        tx = None
        try:
            tx = self.begin()
            self._role(tx)
            rows = _returned_rows(self.execute("""UPDATE service.app_provider_revoke_journal j
                SET state='REVOKE_RESERVED',observed_at=clock_timestamp()
                FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
                JOIN audit.access_event e ON e.subject_ref=a.account_ref
                WHERE j.account_ref=:account_ref AND j.provider=:provider
                  AND j.withdrawal_event_hash=:event_hash AND j.withdrawn_at=CAST(:withdrawn_at AS timestamptz)
                  AND j.dispatch_ref=:dispatch_ref AND j.code_ref=:code_ref
                  AND j.nonce_ref IS NOT DISTINCT FROM :nonce_ref AND j.state='CODE_EXCHANGE_RESERVED'
                  AND """ + self._GUARD + " RETURNING j.state", args, transaction_id=tx, formatted=True))
            if rows != [{"state": "REVOKE_RESERVED"}]:
                raise RuntimeError("revoke held or authority changed")
            self.commit(tx)
            return True
        except Exception:
            try:
                if tx is not None: self.rollback(tx)
            except Exception: pass
            # The state may already have committed. Never send on an unknown
            # commit or change REVOKE_RESERVED back to exchange admission.
            return False

    def record(self, authority, dispatch_ref, *, phase, acknowledged, authority_confirmed):
        _policy()
        _ref(dispatch_ref, "dispatch_ref")
        args = self._args(authority, dispatch_ref)
        if (phase not in ("exchange", "revoke") or type(acknowledged) is not bool
                or type(authority_confirmed) is not bool or (phase == "exchange" and acknowledged)):
            raise ValueError("exact local outcome required")
        args.update(state="ACKNOWLEDGED" if acknowledged and authority_confirmed else "UNCONFIRMED",
            reserved_state="CODE_EXCHANGE_RESERVED" if phase == "exchange" else "REVOKE_RESERVED")
        tx = None
        try:
            tx = self.begin()
            self._role(tx)
            rows = _returned_rows(self.execute("""UPDATE service.app_provider_revoke_journal
                SET state=:state,observed_at=clock_timestamp()
                WHERE account_ref=:account_ref AND provider=:provider AND withdrawal_event_hash=:event_hash
                  AND withdrawn_at=CAST(:withdrawn_at AS timestamptz) AND dispatch_ref=:dispatch_ref
                  AND code_ref=:code_ref AND nonce_ref IS NOT DISTINCT FROM :nonce_ref
                  AND state=:reserved_state RETURNING state""", args, transaction_id=tx, formatted=True))
            if rows != [{"state": args["state"]}]:
                raise RuntimeError("journal outcome unconfirmed")
            self.commit(tx)
            return True
        except Exception:
            try:
                if tx is not None: self.rollback(tx)
            except Exception: pass
            return False
