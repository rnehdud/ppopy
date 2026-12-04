from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF signed original-operation lookup transport, with no runtime route.

Preparation precedes SDK capture/closure on the SAME invocation. Reads use only
the committed lookup capability; a fresh limited reader needs no retired bearer
or closure object. The capability never authorizes a write/provider replay.
"""
from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context,require_repository_context
import base64
from datetime import datetime, timezone
import hashlib
import json
import re
from threading import Lock
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from .config_loader import load
from .app_withdrawal_proof_profile_local import proof_scope
from .app_provider_withdrawal_http_local import ProviderWithdrawalHTTPInvocationLocal
from .app_provider_withdrawal_session_binding_local import _pairs, _ms
from .app_withdrawal_status_lookup_local import PostgresWithdrawalStatusLookupLocal, _lookup


def status_http_policy():
    guard_withdrawal_request_review()
    return status_wire_policy()


def status_wire_policy():
    expected={"version":"1.0.0","scope":"isolated_loopback_review",
        **{k:False for k in ("runtime_registered","native_plugin_registered",
            "operating_member_transport_authorized","provider_live_calls_authorized",
            "native_secure_persistence_connected","automatic_retry","whole_erasure_receipt")},
        "maximum_request_bytes":512,"maximum_response_bytes":8192,"maximum_payload_bytes":4096,
        "maximum_response_chunks":64,"maximum_header_bytes":4096,"maximum_header_fields":20,
        "timeout_seconds":2,"maximum_proof_seconds":30,"maximum_grant_seconds":300,
        "methods":"prepare_original_operation_or_read_committed_status_only",
        "url":"explicit_127.0.0.1_ephemeral_port_withdrawal_lookup_only",
        "signature":"pinned_P256_SHA256_raw64_original_operation_lookup_digest_and_expiry",
        "storage":"native_invocation_memory_only_no_JS_logs_cookie_cache_or_login_vault_write",
        "failure":"unknown_prepare_no_close_unknown_close_read_only_never_resubmit"}
    p=load('app_withdrawal_status_http_local')
    if p!=expected or any(type(p[k]) is not type(v) for k,v in expected.items()):
        raise RuntimeError('isolated status HTTP policy unavailable')
    return p


class WithdrawalStatusHTTPLocal:
    # Fixed trusted compositions; no provider selector is accepted on the wire.
    _invocation_type = ProviderWithdrawalHTTPInvocationLocal
    _reader_type = PostgresWithdrawalStatusLookupLocal
    _policy = staticmethod(status_http_policy)

    def __init__(self, *, signing_key, reader_factory, deployment_context, invocation=None, proof_profile=None):
        self._policy()
        if (not reviewed_source_context(deployment_context) or not callable(reader_factory)
                or not isinstance(signing_key,ec.EllipticCurvePrivateKey)
                or not isinstance(signing_key.curve,ec.SECP256R1)
                or (invocation is not None and (type(invocation) is not self._invocation_type
                    or invocation._binding._key is not signing_key or invocation._status_preparation is None))):
            raise ValueError('explicit isolated lookup signing and same original closure required')
        proof_scope(proof_profile,signing_key,"withdrawal_status")
        require_component_context(deployment_context,proof_profile)
        if invocation is not None:require_component_context(deployment_context,invocation)
        self._context=deployment_context
        if invocation is not None and invocation._binding._proof_profile is not proof_profile:
            raise ValueError("same original proof profile required")
        self._proof_profile=proof_profile
        self._key,self._readers,self._invocation=signing_key,reader_factory,invocation
        self._slot=Lock()

    def __repr__(self):return '<WithdrawalStatusHTTPLocal redacted>'

    def _signed(self, fields, grant_expires):
        p=self._policy();issued=_ms(datetime.now(timezone.utc))
        scope=proof_scope(self._proof_profile,self._key,'withdrawal_status')
        expires=min(issued+p['maximum_proof_seconds']*1000,grant_expires)
        if issued>=expires:raise RuntimeError('original lookup lifetime expired')
        payload={'version':'1.0.0','scope':scope,'kind':'withdrawal_status',
            'issued_ms':issued,'expires_ms':expires,**fields}
        payload['scope']=scope
        data=json.dumps(payload,sort_keys=True,separators=(',',':')).encode()
        if len(data)>p['maximum_payload_bytes']:raise RuntimeError('lookup proof bound exceeded')
        r,s=utils.decode_dss_signature(self._key.sign(data,ec.ECDSA(hashes.SHA256())))
        result=json.dumps({'version':'1.0.0','scope':scope,'payload':base64.b64encode(data).decode(),
            'signature':base64.b64encode(r.to_bytes(32,'big')+s.to_bytes(32,'big')).decode()},sort_keys=True,separators=(',',':')).encode()
        if len(result)>p['maximum_response_bytes'] or _ms(datetime.now(timezone.utc))>=expires:
            raise RuntimeError('lookup proof unavailable')
        return result

    def dispatch(self, *, bearer, body):
        p=self._policy()
        try:
            if type(body) is not bytes or not 1<=len(body)<=p['maximum_request_bytes']:raise ValueError()
            raw=json.loads(body,object_pairs_hook=_pairs)
            if type(raw) is not dict or any(type(v) is not str for v in raw.values()):raise ValueError()
            request=raw.get('request_id')
            if type(request) is not str or str(UUID(request))!=request:raise ValueError()
            method=raw.get('method')
            if method=='withdrawal_lookup_prepare':
                if set(raw)!={'method','request_id'} or type(bearer) is not str or re.fullmatch(r'[A-Za-z0-9_-]{32,200}',bearer) is None:raise ValueError()
            elif method=='withdrawal_status_read':
                if set(raw)!={'method','request_id','operation_ref'}:raise ValueError()
                args=_lookup(bearer,raw['operation_ref'])
            else:raise ValueError()
        except Exception:raise ValueError('bounded native purpose and UUID only') from None
        if not self._slot.acquire(blocking=False):raise RuntimeError('original lookup already running')
        try:
            if method=='withdrawal_lookup_prepare':
                i=self._invocation
                if i is None:raise RuntimeError('original preparation invocation unavailable')
                if not i._lock.acquire(blocking=False):raise RuntimeError('original closure invocation running')
                try:
                    if i._retired or i._prepare_used or i._challenge_used or i._close_used:raise RuntimeError('original preparation already attempted')
                    i._prepare_used=True
                    i._lookup(bearer,request)
                    grant=i._status_preparation.prepare(bearer=bearer,operation_ref=request)
                    row=i._lookup(bearer,request)
                    response=i._signed(row,request,'withdrawal_lookup_grant',
                        {'lookup_token':grant._token,'grant_expires_ms':grant._expires_ms})
                    i._status_grant=grant
                    return response
                except Exception:
                    i._retired=True;i._status_grant=None
                    raise RuntimeError('lookup preparation unconfirmed; no closure or resubmission') from None
                finally:i._lock.release()
            reader=self._readers()
            if type(reader) is not self._reader_type:raise RuntimeError('limited committed reader required')
            # The fresh reader enforces its DB role/expiry/unique original audit.
            outcome=reader.read(lookup_token=bearer,operation_ref=raw['operation_ref'])
            status=dict(outcome.status())
            # Bound response to the committed grant, not a client expiry claim.
            # Reader exposes this validated deadline only to trusted transport.
            grant_expires=outcome._expires_ms
            return self._signed({'request_id':request,'operation_ref':raw['operation_ref'],
                'lookup_ref':args['lookup_ref'],'grant_expires_ms':grant_expires,**status},grant_expires)
        except Exception:raise RuntimeError('original lookup response unconfirmed; no write or retry') from None
        finally:self._slot.release()
