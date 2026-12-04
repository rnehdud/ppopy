from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF local Kakao unlink composition for an already withdrawn account.

All DB and HTTP adapters must be supplied explicitly. There is no route,
    default network client, token storage, retry or final deletion receipt. The
local reader requires the reviewed read-only role and an isolated TEST guard.
Operational source selection and journal deployment remain unconnected.
"""
from datetime import datetime, timezone
import json
import hashlib
import hmac
import secrets
from threading import Lock
from types import MappingProxyType

from tools.p3_a05_retention import _returned_rows
from .app_identity import _ref, require_server_identity_context
from .app_kakao_identity import KakaoAccessTokenVerifier, _ACCESS_TOKEN, _unique_object
from .app_provider_identity import ProviderIdentityNormalizer
from .app_withdrawal_restore import read_authoritative_withdrawal_evidence, _time
from .config_loader import load


def _policy():
    guard_withdrawal_request_review()
    p = load("app_kakao_withdrawal_unlink_local")
    if (p.get("scope") != "isolated_local_review"
            or any(p.get(k) is not False for k in (
                "runtime_registered", "public_enabled", "provider_live_calls_authorized",
                "automatic_retry", "whole_erasure_receipt"))
            or p.get("reader_role") != "miray_app_provider_withdrawal_reader"
            or p.get("provider") != "kakao"
            or p.get("unlink_url") != "https://kapi.kakao.com/v1/user/unlink"
            or p.get("credential_storage") != "none"
            or p.get("acknowledgement_storage") != "optional_isolated_journal"
            or p.get("journal_role") != "miray_app_kakao_unlink_journal_service"
            or p.get("payload_fields_read") != []
            or p.get("supported_credential") != "server_verified_same_app_access_token"
            or p.get("unsupported_providers") != ["apple", "google", "naver", "email_otp"]
            or any(type(p.get(k)) is not int or p[k] <= 0 for k in (
                "unlink_timeout_seconds", "maximum_response_bytes", "maximum_identity_age_seconds"))
            or p["unlink_timeout_seconds"] > 3
            or p["maximum_response_bytes"] > 4096
            or p["maximum_identity_age_seconds"] > 30):
        raise RuntimeError("Kakao withdrawal local policy unavailable")
    return p


_ATTEMPT_ISSUER = object()


class _KakaoUnlinkAuthority:
    __slots__ = ("account_ref", "binding", "credential_ref")

    def __init__(self, account_ref, binding, credential_ref, *, _issuer=None):
        if _issuer is not _ATTEMPT_ISSUER:
            raise TypeError("verified closed Kakao authority required")
        object.__setattr__(self, "account_ref", account_ref)
        object.__setattr__(self, "binding", binding)
        object.__setattr__(self, "credential_ref", _ref(credential_ref,"credential_ref"))

    def __setattr__(self, name, value):
        raise AttributeError("Kakao unlink authority is immutable")


class PostgresKakaoUnlinkJournalLocal:
    """Token-free durable admission in disposable PG, never a deletion receipt.

    Reserved/unknown dispatches remain held across process restarts. They are
    not reissued when a token is invalid or an acknowledgement was lost. The
    required table/role is a local review, absent from current TEST deployment.
    """

    def __init__(self, execute, begin, commit, rollback, *, original_lookup=None):
        _policy()
        if not all(callable(x) for x in (execute, begin, commit, rollback)):
            raise ValueError("trusted isolated journal adapter required")
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback
        if original_lookup is not None:
            from .app_withdrawal_status_lookup_local import WithdrawalStatusCloseGuardLocal
            if type(original_lookup) is not WithdrawalStatusCloseGuardLocal:
                raise ValueError("typed original Kakao lookup guard required")
        self._original_lookup = original_lookup

    def _role(self, tx):
        rows = _returned_rows(self.execute("SELECT current_user AS journal_role", transaction_id=tx, formatted=True))
        if rows != [{"journal_role": _policy()["journal_role"]}]:
            raise RuntimeError("isolated journal role unconfirmed")

    def reserve(self, authority):
        _policy()
        if type(authority) is not _KakaoUnlinkAuthority:
            raise ValueError("typed closed Kakao authority required")
        tx = self.begin()
        try:
            self._role(tx)
            dispatch = "sha256:" + secrets.token_hex(32)
            args = {"account_ref": authority.account_ref, "subject_ref": authority.binding[0],
                "withdrawn_at": authority.binding[1], "event_hash": authority.binding[2], "dispatch_ref": dispatch}
            # The metadata guard is repeated inside durable admission. No
            # credential or provider user ID enters SQL or the journal.
            rows = _returned_rows(self.execute("""INSERT INTO service.app_kakao_unlink_journal(
                account_ref,withdrawal_event_hash,withdrawn_at,dispatch_ref,state)
                SELECT a.account_ref,e.event_hash,a.withdrawn_at,:dispatch_ref,'DISPATCH_RESERVED'
                FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
                JOIN audit.access_event e ON e.subject_ref=a.account_ref
                WHERE a.account_ref=:account_ref AND a.state='WITHDRAWN'
                  AND a.withdrawn_at=CAST(:withdrawn_at AS timestamptz) AND a.created_at<=a.withdrawn_at
                  AND b.provider='kakao' AND b.provider_subject_ref=:subject_ref
                  AND e.event_hash=:event_hash AND e.actor_role='participant'
                  AND e.action='app_account_withdrawal_requested' AND e.zone='app_account_history' AND e.outcome='allowed'
                ON CONFLICT(account_ref,withdrawal_event_hash) DO NOTHING RETURNING dispatch_ref,state""",
                args, transaction_id=tx, formatted=True))
            if rows != [{"dispatch_ref": dispatch, "state": "DISPATCH_RESERVED"}]:
                raise RuntimeError("dispatch held or authority changed")
            if self._original_lookup is not None:
                guard = self._original_lookup
                if guard._authority is None or guard._authority._args["provider"] != "kakao":
                    raise RuntimeError("original verified Kakao closure required")
                linked = _returned_rows(self.execute("""INSERT INTO service.app_kakao_unlink_original_operation(
                    lookup_ref,account_ref,withdrawal_event_hash,dispatch_ref,credential_ref)
                    SELECT l.lookup_ref,j.account_ref,j.withdrawal_event_hash,j.dispatch_ref,:credential_ref
                    FROM service.app_withdrawal_status_lookup l JOIN service.app_kakao_unlink_journal j
                      ON j.account_ref=l.account_ref AND j.withdrawal_event_hash=l.withdrawal_event_hash
                      AND j.withdrawn_at=l.withdrawn_at
                    WHERE l.lookup_ref=:lookup_ref AND l.operation_ref=CAST(:operation_ref AS uuid)
                      AND l.account_ref=:account_ref AND l.provider='kakao' AND l.subject_ref=:subject_ref
                      AND l.withdrawal_event_hash=:event_hash AND l.nonce_ref IS NULL
                      AND l.code_ref=:credential_ref AND l.expires_at>clock_timestamp()
                      AND j.dispatch_ref=:dispatch_ref AND j.state='DISPATCH_RESERVED'
                    ON CONFLICT DO NOTHING RETURNING dispatch_ref""",
                    dict(args,credential_ref=authority.credential_ref,
                        lookup_ref=guard._args["lookup_ref"],operation_ref=guard._args["operation_ref"]),
                    transaction_id=tx,formatted=True))
                if linked != [{"dispatch_ref":dispatch}]:
                    raise RuntimeError("original Kakao dispatch lookup unconfirmed")
            self.commit(tx)
            return dispatch
        except Exception:
            try: self.rollback(tx)
            except Exception: pass
            raise RuntimeError("durable dispatch unconfirmed; unlink not sent") from None

    def record(self, authority, dispatch_ref, *, acknowledged, authority_confirmed):
        _policy()
        if (type(authority) is not _KakaoUnlinkAuthority or type(acknowledged) is not bool
                or type(authority_confirmed) is not bool):
            raise ValueError("typed authority and exact local outcome required")
        _ref(dispatch_ref, "dispatch_ref")
        tx = self.begin()
        try:
            self._role(tx)
            state = "ACKNOWLEDGED" if acknowledged and authority_confirmed else "UNCONFIRMED"
            rows = _returned_rows(self.execute("""UPDATE service.app_kakao_unlink_journal
                SET state=:state,observed_at=clock_timestamp()
                WHERE account_ref=:account_ref AND withdrawal_event_hash=:event_hash
                  AND withdrawn_at=CAST(:withdrawn_at AS timestamptz)
                  AND dispatch_ref=:dispatch_ref AND state='DISPATCH_RESERVED' RETURNING state""",
                {"account_ref": authority.account_ref, "event_hash": authority.binding[2],
                    "withdrawn_at": authority.binding[1], "dispatch_ref": dispatch_ref, "state": state},
                transaction_id=tx, formatted=True))
            if rows != [{"state": state}]:
                raise RuntimeError("dispatch outcome unconfirmed")
            self.commit(tx)
            return True
        except Exception:
            try: self.rollback(tx)
            except Exception: pass
            return False


class KakaoWithdrawalUnlinkLocal:
    """Verify the same credential, closed binding and audit before one unlink.

    One instance admits one invocation, including failures before dispatch. A
    timeout or missing ACK never authorizes replay. This is an in-process guard,
    not the durable dispatch journal needed before actual provider activation.
    Injected HTTP adapters must themselves make one request without redirects,
    retry, payload logging, cookies or credential-bearing exception reports.
    """

    def __init__(self, execute, begin, commit, rollback, *, verify_request,
                 unlink_request, reference_key, expected_app_id, clock=None, journal=None, subject_reference_key=None):
        _policy()
        from .app_withdrawal_reference_keys_local import subject_reference_key_local
        self._identity_reference_key = subject_reference_key_local(reference_key, subject_reference_key)
        if not all(callable(x) for x in (execute, begin, commit, rollback, verify_request, unlink_request)):
            raise ValueError("explicit trusted DB and single-attempt HTTP adapters required")
        # Validate the server reference key and exact trusted app configuration
        # before any credential, DB or provider call is admitted.
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._verifier = KakaoAccessTokenVerifier(expected_app_id=expected_app_id, request=verify_request)
        ProviderIdentityNormalizer("kakao", verify_credential=self._verifier,
            reference_key=self._identity_reference_key, clock=self._clock)
        self._reference_key = reference_key
        self._execute, self._begin, self._commit, self._rollback = execute, begin, commit, rollback
        self._unlink = unlink_request
        self._admission = Lock()
        if journal is not None and type(journal) is not PostgresKakaoUnlinkJournalLocal:
            raise ValueError("exact local PostgreSQL journal required")
        self._journal = journal

    def _binding(self, account_ref):
        tx = self._begin()
        try:
            self._execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY", transaction_id=tx)
            def read(sql, parameters=None, *, formatted=False):
                return self._execute(sql, parameters, transaction_id=tx, formatted=formatted)
            evidence = read_authoritative_withdrawal_evidence(read)
            rows = _returned_rows(read("""SELECT a.account_ref,a.created_at,a.state,a.withdrawn_at,
                b.provider,b.provider_subject_ref,current_user AS reader_role
                FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
                WHERE a.account_ref=:account_ref AND b.provider='kakao'""",
                {"account_ref": account_ref}, formatted=True))
            fields = {"account_ref", "created_at", "state", "withdrawn_at", "provider", "provider_subject_ref", "reader_role"}
            authority = [x for x in evidence._entries if x.account_ref == account_ref]
            if (len(authority) != 1 or len(rows) != 1 or set(rows[0]) != fields
                    or rows[0]["account_ref"] != account_ref or rows[0]["state"] != "WITHDRAWN"
                    or rows[0]["provider"] != "kakao" or rows[0]["reader_role"] != _policy()["reader_role"]
                    or _time(rows[0]["withdrawn_at"]) != _time(authority[0].withdrawn_at)
                    or _time(rows[0]["created_at"]) > _time(authority[0].withdrawn_at)):
                raise RuntimeError("closed provider binding unconfirmed")
            subject = _ref(rows[0]["provider_subject_ref"], "provider_subject_ref")
            result = (subject, authority[0].withdrawn_at, authority[0].event_hash)
            self._commit(tx)
            return result
        except Exception:
            self._rollback(tx)
            raise RuntimeError("closed provider binding unconfirmed") from None

    @staticmethod
    def _result(account_ref, binding, *, acknowledged, authority_confirmed, persisted=False, attempts=1):
        return MappingProxyType({
            "account_ref": account_ref, "provider": "kakao", "withdrawn_at": binding[1],
            "withdrawal_event_hash": binding[2], "dispatch_attempts": attempts,
            "provider_acknowledged": acknowledged, "authority_confirmed_after_dispatch": authority_confirmed,
            "state": (("acknowledged_recorded_local_only" if persisted else "acknowledged_local_only")
                if acknowledged and authority_confirmed else "unconfirmed"),
            "acknowledgement_persisted": persisted, "metadata_deleted": False, "whole_deletion_completed": False,
        })

    def run(self, *, account_ref, access_token, original_identity=None):
        _policy()
        _ref(account_ref, "account_ref")
        if type(access_token) is not str or not _ACCESS_TOKEN.fullmatch(access_token):
            raise ValueError("valid Kakao credential required")
        if not self._admission.acquire(blocking=False):
            raise RuntimeError("unlink already attempted; fresh durable recovery required")
        # Intentionally never release admission, even on missing/ambiguous ACK.
        binding = self._binding(account_ref)
        try:
            # Capture the verified raw ID only in this stack frame. Normalize it
            # with the same server HMAC contract as account login; never return it.
            subject = self._verifier(access_token)
            identity = ProviderIdentityNormalizer("kakao", verify_credential=lambda _: subject,
                reference_key=self._identity_reference_key, clock=self._clock).verify(access_token)
            if identity._normalized_assertion()["provider_subject_ref"] != binding[0]:
                raise RuntimeError("provider identity mismatch")
            verified_at = identity.verified_at
            if original_identity is not None:
                original = require_server_identity_context(original_identity)
                if (original.provider != "kakao"
                        or original._normalized_assertion()["provider_subject_ref"] != binding[0]
                        or original.verified_at > verified_at):
                    raise RuntimeError("original Kakao closure identity unconfirmed")
                verified_at = original.verified_at
            if self._binding(account_ref) != binding:
                raise RuntimeError("withdrawal binding changed")
            now = self._clock()
            if (not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0
                    or not 0 <= (now - verified_at).total_seconds() < _policy()["maximum_identity_age_seconds"]):
                raise RuntimeError("provider verification expired")
        except Exception:
            raise RuntimeError("same closed provider identity unconfirmed; unlink not sent") from None
        p = _policy()
        credential_ref = "sha256:"+hmac.new(self._reference_key,
            f"withdrawal-revoke\0kakao\0code\0{access_token}".encode(),hashlib.sha256).hexdigest()
        authority = _KakaoUnlinkAuthority(account_ref, binding, credential_ref, _issuer=_ATTEMPT_ISSUER)
        dispatch = self._journal.reserve(authority) if self._journal is not None else None
        if self._journal is not None:
            try:
                if self._binding(account_ref) != binding:
                    raise RuntimeError("withdrawal binding changed during durable admission")
                now = self._clock()
                if (not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset().total_seconds() != 0
                        or not 0 <= (now - verified_at).total_seconds() < p["maximum_identity_age_seconds"]):
                    raise RuntimeError("provider verification expired during durable admission")
            except Exception:
                persisted = self._journal.record(authority, dispatch, acknowledged=False, authority_confirmed=False)
                return self._result(account_ref, binding, acknowledged=False, authority_confirmed=False,
                    persisted=persisted, attempts=0)
        acknowledged = False
        try:
            response = self._unlink(p["unlink_url"], headers={"Authorization": f"Bearer {access_token}",
                "Content-Type": "application/x-www-form-urlencoded;charset=utf-8", "Accept": "application/json"},
                data=b"", timeout=p["unlink_timeout_seconds"], allow_redirects=False)
            if (type(response.status_code) is int and response.status_code == 200
                    and type(response.content) is bytes and len(response.content) <= p["maximum_response_bytes"]):
                body = json.loads(response.content, object_pairs_hook=_unique_object)
                acknowledged = (type(body) is dict and set(body) == {"id"}
                    and type(body["id"]) is int and body["id"] > 0 and str(body["id"]) == subject)
        except Exception:
            # No raw credential, exception, provider body or raw ID in receipt.
            acknowledged = False
        try:
            authority_confirmed = self._binding(account_ref) == binding
            now = self._clock()
            authority_confirmed = (authority_confirmed and isinstance(now, datetime) and now.tzinfo is not None
                and now.utcoffset().total_seconds() == 0
                and 0 <= (now - verified_at).total_seconds() < p["maximum_identity_age_seconds"])
        except Exception:
            authority_confirmed = False
        persisted = (self._journal.record(authority, dispatch, acknowledged=acknowledged,
            authority_confirmed=authority_confirmed) if self._journal is not None else False)
        return self._result(account_ref, binding, acknowledged=acknowledged,
            authority_confirmed=authority_confirmed, persisted=persisted)
