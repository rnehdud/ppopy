"""Unregistered request-separated withdrawal routes for isolated tests only.

Factories remain injected and create fresh adapters. Existing DB-backed grant,
nonce, closure and journal checks own authority. This composition deliberately
does not turn synthetic signatures into operating source/restore attestation.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
import base64
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from weakref import WeakSet

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from .app_kakao_withdrawal_http_local import KakaoWithdrawalStatusHTTPLocal
from .app_provider_withdrawal_session_binding_local import _pairs, _ms
from .app_withdrawal_operation_requests_local import WithdrawalOperationRequestsLocal
from .app_withdrawal_status_http_local import WithdrawalStatusHTTPLocal
from .app_withdrawal_status_lookup_local import _lookup, _operation,lookup_fields
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_failure
from .app_withdrawal_proof_profile_local import proof_scope

_ROUTES = {
    "withdrawal_binding": ("/app/withdrawal/binding", "isolated_local_review", "withdrawal_binding"),
    "withdrawal_lookup_prepare": ("/app/withdrawal/lookup", "isolated_loopback_review", "withdrawal_lookup_grant"),
    "withdrawal_challenge": ("/app/withdrawal/operation", "isolated_loopback_review", "withdrawal_challenge"),
    "withdrawal_close": ("/app/withdrawal/operation", "isolated_loopback_review", "withdrawal_receipt"),
    "withdrawal_session_close": ("/app/withdrawal/operation", "isolated_loopback_review", "withdrawal_receipt"),
    "withdrawal_kakao_close": ("/app/withdrawal/operation", "isolated_loopback_review", "withdrawal_receipt"),
    "withdrawal_status_read": ("/app/withdrawal/lookup", "isolated_loopback_review", "withdrawal_status"),
}
_EXPECTED = {
    "version": "1.0.0", "scope": "isolated_request_route_assembly_review",
    **{key: False for key in (
        "runtime_registered", "native_plugin_registered", "operating_member_transport_authorized",
        "provider_live_calls_authorized", "operating_key_registered", "source_restore_route_authority_prepared",
        "automatic_retry", "whole_erasure_receipt")},
    "maximum_header_bytes": 4096, "maximum_header_fields": 20, "maximum_response_bytes": 8192,
    "factory_lifetime": "fresh_request_objects_no_route_heap_authority",
    "signing": "one_explicit_synthetic_P256_public_key_pin_no_environment_secret",
    "status": "separate_reader_no_login_bearer_or_write_invocation",
    "activation": "cumulative_DB_API_key_source_restore_and_native_review_required",
}


def route_assembly_policy():
    policy = load("app_withdrawal_route_assembly_local")
    if policy != _EXPECTED or any(type(policy[key]) is not type(value) for key, value in _EXPECTED.items()):
        raise RuntimeError("isolated route assembly policy unavailable")
    return policy


@dataclass(frozen=True, repr=False)
class WithdrawalRouteResponseLocal:
    status: int
    body: bytes
    headers: tuple = (("Content-Type", "application/json"), ("Cache-Control", "no-store"))

    def __repr__(self):
        return "<WithdrawalRouteResponseLocal redacted>"


class WithdrawalRouteAssemblyLocal:
    def __init__(self, *, operation_factory, status_factory, public_key_x963, expected_key_sha256,
                 deployment_context, request_origin_binding=None, proof_profile=None):
        route_assembly_policy()
        if (not reviewed_source_context(deployment_context) or not callable(operation_factory)
                or not callable(status_factory) or type(public_key_x963) is not bytes
                or type(expected_key_sha256) is not str
                or not re.fullmatch("[0-9a-f]{64}", expected_key_sha256)
                or hashlib.sha256(public_key_x963).hexdigest() != expected_key_sha256):
            raise ValueError("explicit isolated factories and synthetic public key pin required")
        self._public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public_key_x963)
        self._key_bytes = public_key_x963
        if request_origin_binding is not None:
            from .app_withdrawal_request_db_origin_local import WithdrawalRequestOriginBindingLocal
            if (type(request_origin_binding) is not WithdrawalRequestOriginBindingLocal
                    or request_origin_binding._source_pin != expected_key_sha256):
                raise ValueError("separate explicit original source key and DB binding required")
        proof_scope(proof_profile,self._public,"withdrawal_binding")
        require_component_context(deployment_context,proof_profile,request_origin_binding)
        self._context=deployment_context
        if proof_profile is not None and (request_origin_binding is None
                or request_origin_binding._restore_pin != proof_profile._pins[2]):
            raise ValueError("candidate proof requires original source and distinct restore binding")
        self._proof_profile = proof_profile
        self._request_origin_binding = request_origin_binding
        self._operations, self._statuses = operation_factory, status_factory
        self._seen, self._lock = WeakSet(), Lock()

    def __repr__(self):
        return "<WithdrawalRouteAssemblyLocal redacted>"

    def _request(self, http_method, path, headers, body):
        policy = route_assembly_policy()
        if (http_method != "POST" or type(path) is not str or type(headers) is not tuple
                or not 1 <= len(headers) <= policy["maximum_header_fields"]
                or type(body) is not bytes or not 1 <= len(body) <= 20480):
            raise ValueError()
        normalized, length = {}, 0
        for pair in headers:
            if type(pair) is not tuple or len(pair) != 2 or any(type(value) is not str for value in pair):
                raise ValueError()
            name, value = pair
            if (not re.fullmatch(r"[A-Za-z0-9-]+", name) or any(ord(char) < 32 or ord(char) > 126 for char in value)
                    or name.lower() in normalized):
                raise ValueError()
            normalized[name.lower()] = value
            length += len(name) + len(value) + 4
        if length > policy["maximum_header_bytes"] or normalized.get("content-type") != "application/json":
            raise ValueError()
        # Cookie/forwarded identity/credential headers never select an owner.
        if set(normalized) - {"authorization", "content-type", "content-length", "host", "accept",
                              "user-agent", "accept-language", "accept-encoding", "connection"}:
            raise ValueError()
        if "content-length" in normalized and normalized["content-length"] != str(len(body)):
            raise ValueError()
        authorization = normalized.get("authorization", "")
        if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{32,200}", authorization):
            raise ValueError()
        bearer = authorization[7:]
        raw = json.loads(body.decode("utf-8"), object_pairs_hook=_pairs)
        if type(raw) is not dict or any(type(value) is not str for value in raw.values()):
            raise ValueError()
        method = raw.get("method")
        if method not in _ROUTES or path != _ROUTES[method][0]:
            raise ValueError()
        _operation(raw.get("request_id"))
        if method in {"withdrawal_binding", "withdrawal_status_read"}:
            fields = {"method", "request_id"}
            if method == "withdrawal_status_read":
                fields.add("operation_ref")
                lookup_fields(bearer, raw.get("operation_ref"))
            if len(body) > 512 or set(raw) != fields:
                raise ValueError()
        else:
            WithdrawalOperationRequestsLocal._request(bearer, body)
        return bearer, raw

    def _fresh(self, factory, types):
        instance = factory()
        if type(instance) not in types:
            raise RuntimeError()
        require_component_context(self._context,instance)
        with self._lock:
            if instance in self._seen:
                raise RuntimeError()
            self._seen.add(instance)
        binding = instance._attempts._binding if type(instance) is WithdrawalOperationRequestsLocal else instance
        if binding._proof_profile is not self._proof_profile: raise RuntimeError()
        key = binding._key
        actual = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        if actual != self._key_bytes:
            raise RuntimeError()
        if self._request_origin_binding is not None:
            self._request_origin_binding.guard(instance)
        return instance

    def _proof(self, response, raw):
        policy = route_assembly_policy()
        if type(response) is not bytes or not 1 <= len(response) <= policy["maximum_response_bytes"]:
            raise RuntimeError()
        outer = json.loads(response, object_pairs_hook=_pairs)
        _, kind = _ROUTES[raw["method"]][1:]
        scope = proof_scope(self._proof_profile,self._public,kind)
        if (type(outer) is not dict or set(outer) != {"version", "scope", "payload", "signature"}
                or outer["version"] != "1.0.0" or outer["scope"] != scope):
            raise RuntimeError()
        payload = base64.b64decode(outer["payload"], validate=True)
        signature = base64.b64decode(outer["signature"], validate=True)
        if (not 1 <= len(payload) <= 4096 or len(signature) != 64
                or base64.b64encode(payload).decode() != outer["payload"]
                or base64.b64encode(signature).decode() != outer["signature"]):
            raise RuntimeError()
        r, s = int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
        self._public.verify(utils.encode_dss_signature(r, s), payload, ec.ECDSA(hashes.SHA256()))
        fields = json.loads(payload, object_pairs_hook=_pairs)
        now = _ms(datetime.now(timezone.utc))
        if (type(fields) is not dict or fields.get("scope") != scope or fields.get("version") != "1.0.0"
                or fields.get("kind") != kind or fields.get("request_id") != raw["request_id"]
                or any(type(fields.get(key)) is not int for key in ("issued_ms", "expires_ms"))
                or not fields["issued_ms"] <= now < fields["expires_ms"]
                or fields["expires_ms"] - fields["issued_ms"] > (300000 if kind == "withdrawal_binding" else 30000)):
            raise RuntimeError()
        return response

    def dispatch(self, *, http_method, path, headers, body):
        try:
            bearer, raw = self._request(http_method, path, headers, body)
        except Exception:
            return WithdrawalRouteResponseLocal(400, b'{"code":"WITHDRAWAL_REQUEST_INVALID"}')
        try:
            if self._context!='synthetic_test':self._context.require_request_admission()
            if raw["method"] == "withdrawal_status_read":
                instance = self._fresh(self._statuses, {WithdrawalStatusHTTPLocal, KakaoWithdrawalStatusHTTPLocal})
                if instance._invocation is not None:
                    raise RuntimeError()
            else:
                instance = self._fresh(self._operations, {WithdrawalOperationRequestsLocal})
                if raw["method"] == "withdrawal_binding":
                    instance = instance._attempts._binding
            response = instance.dispatch(bearer=bearer, body=body)
            return WithdrawalRouteResponseLocal(200, self._proof(response, raw))
        except Exception:
            # Never stringify adapter errors, response payloads or credentials.
            diagnostic_failure()
            # A failed write is ambiguous: only explicit original status read
            # may follow, never automatic resubmission or provider retry.
            return WithdrawalRouteResponseLocal(503, b'{"code":"WITHDRAWAL_RESPONSE_UNCONFIRMED"}')
