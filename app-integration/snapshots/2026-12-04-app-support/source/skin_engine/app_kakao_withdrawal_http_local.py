"""OFF original Kakao close/readback wire; no registered route or SDK calls.

The trusted composition fixes Kakao, the same original account connection and
reference key. A native access token is never treated as a JWT/auth code. A
committed lookup capability precedes closure; unknown ACK permits reads only.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
import json
import re
from threading import Lock
from uuid import UUID

from .app_kakao_identity import _ACCESS_TOKEN
from .app_kakao_withdrawal_lookup_local import PostgresKakaoWithdrawalStatusLookupLocal
from .app_participant_context import issue_server_participant_context
from .app_provider_withdrawal_close_local import KakaoWithdrawalCloseLocal
from .app_provider_withdrawal_http_local import ProviderWithdrawalHTTPInvocationLocal, withdrawal_http_policy,withdrawal_wire_policy
from .app_provider_withdrawal_session_binding_local import PostgresWithdrawalBindingLocal, _pairs
from .app_withdrawal_status_http_local import WithdrawalStatusHTTPLocal, status_http_policy
from .app_withdrawal_status_lookup_local import PostgresWithdrawalLookupPreparationLocal
from .config_loader import load


def kakao_http_policy():
    withdrawal_http_policy()
    return kakao_wire_policy()


def kakao_wire_policy():
    expected = dict(withdrawal_wire_policy(), methods="withdrawal_kakao_close_only",
        maximum_request_bytes=4096, maximum_access_token_bytes=2048,
        provider_contract="original_server_kakao_binding_same_app_access_token_no_JWT_or_auth_code")
    policy = load("app_kakao_withdrawal_http_local")
    if policy != expected or any(type(policy[k]) is not type(v) for k, v in expected.items()):
        raise RuntimeError("isolated Kakao wire policy unavailable")
    return policy


class KakaoWithdrawalHTTPInvocationLocal(ProviderWithdrawalHTTPInvocationLocal):
    def __init__(self, *, binding, flow_factory, reference_key, status_preparation, deployment_context):
        kakao_http_policy()
        if (not reviewed_source_context(deployment_context) or type(binding) is not PostgresWithdrawalBindingLocal
                or not callable(flow_factory) or type(reference_key) is not bytes or len(reference_key) < 32
                or type(status_preparation) is not PostgresWithdrawalLookupPreparationLocal
                or status_preparation._binding is not binding):
            raise ValueError("explicit original Kakao binding, key and lookup preparation required")
        self._binding, self._factory, self._reference_key = binding, flow_factory, reference_key
        require_component_context(deployment_context,binding,status_preparation)
        self._context=deployment_context
        self._status_preparation = status_preparation
        self._status_grant = None
        self._lock = Lock()
        self._original = None
        self._prepare_used = self._challenge_used = self._close_used = self._retired = False

    def __repr__(self):
        return "<KakaoWithdrawalHTTPInvocationLocal redacted>"

    def _lookup(self, bearer, request_id):
        kakao_http_policy()
        row = super()._lookup(bearer, request_id)
        if row["provider"] != "kakao":
            raise RuntimeError("original Kakao binding required")
        return row

    def _signed(self, row, request_id, kind, fields):
        kakao_http_policy()
        return super()._signed(row, request_id, kind, fields)

    def dispatch(self, *, bearer, body):
        policy = kakao_http_policy()
        try:
            if (type(bearer) is not str or re.fullmatch(r"[A-Za-z0-9_-]{32,200}", bearer) is None
                    or type(body) is not bytes or not 1 <= len(body) <= policy["maximum_request_bytes"]):
                raise ValueError()
            raw = json.loads(body, object_pairs_hook=_pairs)
            if (type(raw) is not dict or set(raw) != {"method", "request_id", "access_token"}
                    or any(type(v) is not str for v in raw.values())
                    or raw["method"] != "withdrawal_kakao_close"
                    or str(UUID(raw["request_id"])) != raw["request_id"]
                    or len(raw["access_token"].encode()) > policy["maximum_access_token_bytes"]
                    or _ACCESS_TOKEN.fullmatch(raw["access_token"]) is None):
                raise ValueError()
        except Exception:
            raise ValueError("bounded native Kakao purpose, UUID and access token only") from None
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("original Kakao invocation running; no retry")
        try:
            if self._retired or self._close_used or self._status_grant is None:
                raise RuntimeError("committed original preparation required")
            row = self._lookup(bearer, raw["request_id"])
            self._close_used = True
            guard = self._status_preparation.close_guard(self._status_grant)
            flow = self._factory(guard)
            if (type(flow) is not KakaoWithdrawalCloseLocal or flow._normalizer._provider != "kakao"
                    or flow._key != self._reference_key
                    or flow._withdrawal.accounts.execute is not self._binding._accounts.execute):
                raise RuntimeError("typed same-connection original Kakao closure required")
            result = flow.run(participant=issue_server_participant_context(row["participant_id"]),
                current_token=bearer, access_token=raw["access_token"], status_lookup_guard=guard)
            if result["account_closed"] is not True:
                raise RuntimeError("closure ACK unconfirmed")
            outcome = result.get("provider_result") or {}
            acknowledged = (outcome.get("state") == "acknowledged_recorded_local_only"
                and outcome.get("provider_acknowledged") is True
                and outcome.get("authority_confirmed_after_dispatch") is True
                and outcome.get("acknowledgement_persisted") is True)
            self._retired = True
            return self._signed(row, raw["request_id"], "withdrawal_receipt",
                {"account_closed": True, "provider_acknowledged": acknowledged, "whole_erasure": False})
        except Exception:
            self._retired = True
            raise RuntimeError("Kakao withdrawal response unconfirmed; do not resubmit") from None
        finally:
            self._lock.release()


def _kakao_status_policy():
    kakao_http_policy()
    return status_http_policy()


class KakaoWithdrawalStatusHTTPLocal(WithdrawalStatusHTTPLocal):
    """Same signed protocol, fixed original Kakao preparation/limited reader."""
    _invocation_type = KakaoWithdrawalHTTPInvocationLocal
    _reader_type = PostgresKakaoWithdrawalStatusLookupLocal
    _policy = staticmethod(_kakao_status_policy)

    def __repr__(self):
        return "<KakaoWithdrawalStatusHTTPLocal redacted>"
