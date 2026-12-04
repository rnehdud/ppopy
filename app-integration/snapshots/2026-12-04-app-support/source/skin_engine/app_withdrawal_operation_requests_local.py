"""OFF signed local request composition with durable cross-request admission.

Fresh instances/connections may handle prepare, challenge and closure. No heap
latch is relied on across HTTP requests. Existing atomic account/audit/nonce
and provider journal authority remains required; status uses a separate reader.
The extra lookup_token field is a new OFF wire contract, not a registered route.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
import hashlib
import json
import re
from datetime import datetime, timezone

from .app_apple_withdrawal_nonce_local import PostgresAppleWithdrawalNonceLocal
from .app_kakao_identity import _ACCESS_TOKEN
from .app_kakao_withdrawal_http_local import kakao_http_policy,kakao_wire_policy
from .app_participant_context import issue_server_participant_context
from .app_provider_withdrawal_close_local import ProviderWithdrawalCloseLocal, KakaoWithdrawalCloseLocal
from .app_provider_withdrawal_http_local import ProviderWithdrawalHTTPInvocationLocal, withdrawal_http_policy,withdrawal_wire_policy
from .app_provider_withdrawal_session_binding_local import _pairs, _utc, _ms
from .app_withdrawal_operation_attempt_local import PostgresWithdrawalOperationAttemptLocal, operation_attempt_policy
from .app_withdrawal_status_http_local import status_http_policy,status_wire_policy
from .app_withdrawal_status_lookup_local import _operation, _lookup,lookup_fields


class WithdrawalOperationRequestsLocal:
    def __init__(self, attempts, *, flow_factory, reference_key, deployment_context, nonces=None, session_withdrawal=None):
        operation_attempt_policy(); withdrawal_http_policy(); kakao_http_policy()
        if (not reviewed_source_context(deployment_context) or type(attempts) is not PostgresWithdrawalOperationAttemptLocal
                or not callable(flow_factory) or type(reference_key) is not bytes or len(reference_key)<32
                or (nonces is not None and (type(nonces) is not PostgresAppleWithdrawalNonceLocal or nonces._key != reference_key))):
            raise ValueError("explicit isolated original operation adapters required")
        self._attempts, self._factory, self._key, self._nonces = attempts, flow_factory, reference_key, nonces
        require_component_context(deployment_context,attempts)
        if nonces is not None:
            require_repository_context(deployment_context,nonces.execute,nonces.begin,nonces.commit,nonces.rollback)
        self._context=deployment_context
        if session_withdrawal is not None:
            from .app_account_withdrawal import PostgresAppAccountWithdrawalRepository
            if (type(session_withdrawal) is not PostgresAppAccountWithdrawalRepository
                    or session_withdrawal.accounts is not attempts._binding._accounts):
                raise ValueError("same original account repository required")
        self._session_withdrawal=session_withdrawal

    def __repr__(self): return "<WithdrawalOperationRequestsLocal redacted>"

    def _signed(self, row, bearer, operation_ref, kind, fields, grant_expires_ms):
        # Reuse the binding's explicit proof profile and signature bounds. The
        # temporary helper has no admission role and is discarded each request.
        signer = object.__new__(ProviderWithdrawalHTTPInvocationLocal)
        signer._context=self._context
        signer._binding = self._attempts._binding
        signer._original = (hashlib.sha256(bearer.encode("ascii")).hexdigest(), operation_ref, ())
        issued = _ms(datetime.now(timezone.utc))
        expires = min(issued+withdrawal_http_policy()["maximum_proof_seconds"]*1000,
            grant_expires_ms,_ms(_utc(row["session_expires_at"])))
        if issued>=expires: raise RuntimeError("original lookup deadline expired before proof")
        response = signer._signed(row, operation_ref, kind, dict(fields,expires_ms=expires))
        if _ms(datetime.now(timezone.utc))>=expires: raise RuntimeError("original lookup deadline expired during proof")
        return response

    @staticmethod
    def _request(bearer, body):
        p = withdrawal_wire_policy()
        try:
            if (type(bearer) is not str or re.fullmatch(r"[A-Za-z0-9_-]{32,200}",bearer) is None
                    or type(body) is not bytes or not 1<=len(body)<=p["maximum_request_bytes"]): raise ValueError()
            raw = json.loads(body,object_pairs_hook=_pairs)
            if type(raw) is not dict or any(type(v) is not str for v in raw.values()): raise ValueError()
            _operation(raw.get("request_id")); method = raw.get("method")
            fields = {"method","request_id"}
            if method == "withdrawal_lookup_prepare":
                if len(body)>status_wire_policy()["maximum_request_bytes"]: raise ValueError()
            elif method in {"withdrawal_challenge","withdrawal_session_close"}:
                fields.add("lookup_token")
                if method == 'withdrawal_session_close':
                    from .app_session_withdrawal_close_local import policy
                    if len(body)>policy(require_admission=False)['maximum_request_bytes']:raise ValueError()
            elif method == "withdrawal_close":
                fields |= {"lookup_token","id_token","authorization_code"}
                if "nonce" in raw: fields.add("nonce")
                if (re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",raw["id_token"]) is None
                        or len(raw["id_token"].encode())>16384
                        or re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,1024}",raw["authorization_code"]) is None): raise ValueError()
                if "nonce" in raw and re.fullmatch(r"[A-Za-z0-9_-]{32,128}",raw["nonce"]) is None: raise ValueError()
            elif method == "withdrawal_kakao_close":
                fields |= {"lookup_token","access_token"}
                if len(body)>kakao_wire_policy()["maximum_request_bytes"] or _ACCESS_TOKEN.fullmatch(raw["access_token"]) is None: raise ValueError()
            else: raise ValueError()
            if set(raw) != fields: raise ValueError()
            if method != "withdrawal_lookup_prepare": lookup_fields(raw["lookup_token"],raw["request_id"])
            return raw
        except Exception:
            raise ValueError("bounded original operation and lookup capability only; no client authority claims") from None

    def dispatch(self, *, bearer, body):
        operation_attempt_policy(); raw = self._request(bearer,body)
        operation = raw["request_id"]; method = raw["method"]
        binding = self._attempts._binding; preparation = self._attempts._preparation
        try:
            if method == "withdrawal_lookup_prepare":
                grant = preparation.prepare(bearer=bearer,operation_ref=operation)
                row = binding._read(hashlib.sha256(bearer.encode("ascii")).hexdigest(),None)
                if _ms(_utc(row["now"]))>=grant._expires_ms: raise RuntimeError("original grant expired before proof")
                return self._signed(row,bearer,operation,"withdrawal_lookup_grant",
                    {"lookup_token":grant._token,"grant_expires_ms":grant._expires_ms},grant._expires_ms)
            args = dict(bearer=bearer,lookup_token=raw["lookup_token"],operation_ref=operation)
            if method == 'withdrawal_session_close':
                if self._session_withdrawal is None:raise RuntimeError('session-close composition unavailable')
                from .app_session_withdrawal_close_local import close_original_session
                row,grant,result=close_original_session(attempts=self._attempts,withdrawal=self._session_withdrawal,**args)
                return self._signed(row,bearer,operation,'withdrawal_receipt',
                    dict(account_closed=True,provider_acknowledged=False,whole_erasure=False),grant._expires_ms)
            if method == "withdrawal_challenge":
                if self._nonces is None: raise RuntimeError("trusted Apple nonce adapter required")
                row, grant = self._attempts.reserve_challenge(**args)
                challenge = self._nonces.issue(account_ref=row["account_ref"],
                    participant=issue_server_participant_context(row["participant_id"]), current_token=bearer)
                row, grant = self._attempts.record_challenge(**args,nonce_ref=self._nonces._digest("nonce",challenge["nonce"]))
                issued,expires = _utc(challenge["issued_at"]),_utc(challenge["expires_at"])
                if not issued<=datetime.now(timezone.utc)<expires<=_utc(row["session_expires_at"]):
                    raise RuntimeError("original nonce expired")
                # The parent grant's original deadline is never extended by
                # the later nonce issue; present its earlier effective expiry.
                challenge["expires_at"] = min(expires,datetime.fromtimestamp(grant._expires_ms/1000,timezone.utc)).isoformat().replace("+00:00","Z")
                return self._signed(row,bearer,operation,"withdrawal_challenge",challenge,grant._expires_ms)
            nonce = raw.get("nonce")
            if nonce is not None and self._nonces is None: raise RuntimeError("trusted Apple nonce adapter required")
            row, grant = self._attempts.reserve_close(**args,
                nonce_ref=self._nonces._digest("nonce",nonce) if nonce is not None else None,
                provider_contract="kakao" if method == "withdrawal_kakao_close" else "jwt")
            guard = preparation.close_guard(grant)
            flow = self._factory(row["provider"],nonce,guard)
            expected = KakaoWithdrawalCloseLocal if row["provider"] == "kakao" else ProviderWithdrawalCloseLocal
            if (type(flow) is not expected or flow._normalizer._provider != row["provider"]
                    or flow._key != self._key or flow._withdrawal.accounts.execute is not binding._accounts.execute
                    or (row["provider"] == "apple" and flow._nonces is not self._nonces)):
                raise RuntimeError("typed same-connection original closure composition required")
            credentials = {"access_token":raw["access_token"]} if row["provider"] == "kakao" else {
                "id_token":raw["id_token"],"authorization_code":raw["authorization_code"],"nonce":nonce}
            result = flow.run(participant=issue_server_participant_context(row["participant_id"]),
                current_token=bearer,status_lookup_guard=guard,**credentials)
            if result["account_closed"] is not True: raise RuntimeError("closure ACK unconfirmed")
            outcome = result.get("provider_result") or {}
            acknowledged = (outcome.get("state") == "acknowledged_recorded_local_only"
                and outcome.get("provider_acknowledged") is True and outcome.get("authority_confirmed_after_dispatch") is True
                and outcome.get("acknowledgement_persisted") is True)
            return self._signed(row,bearer,operation,"withdrawal_receipt",
                {"account_closed":True,"provider_acknowledged":acknowledged,"whole_erasure":False},grant._expires_ms)
        except Exception:
            raise RuntimeError("original withdrawal response unconfirmed; read only, do not resubmit") from None
