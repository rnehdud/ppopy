from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""OFF invocation-only signed nonce/closure wire; no registered/live route.

One original bearer and native operation are latched in server memory. The
existing cryptographic identity, atomic-close guard, nonce and durable journal
still own authority. Client flags/accounts/providers cannot authorize closure.
Unknown ACK never permits retry; a receipt is not a whole-erasure receipt.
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

from .app_apple_withdrawal_nonce_local import PostgresAppleWithdrawalNonceLocal
from .app_participant_context import issue_server_participant_context
from .app_provider_withdrawal_close_local import ProviderWithdrawalCloseLocal
from .app_provider_withdrawal_session_binding_local import PostgresWithdrawalBindingLocal, _pairs, _utc, _ms
from .config_loader import load
from .app_withdrawal_proof_profile_local import proof_scope


def withdrawal_http_policy():
    guard_withdrawal_request_review()
    return withdrawal_wire_policy()


def withdrawal_wire_policy():
    p=load('app_provider_withdrawal_http_local')
    expected={'version':'1.0.0','scope':'isolated_loopback_review','runtime_registered':False,'native_plugin_registered':False,
        'operating_member_transport_authorized':False,'provider_live_calls_authorized':False,'actual_OS_member_attestation':False,
        'automatic_retry':False,'whole_erasure_receipt':False,'maximum_request_bytes':20480,'maximum_response_bytes':8192,
        'maximum_payload_bytes':4096,'maximum_response_chunks':64,'maximum_header_bytes':4096,'maximum_header_fields':20,
        'timeout_seconds':2,'maximum_proof_seconds':30,'methods':'withdrawal_challenge_or_withdrawal_close_only',
        'url':'explicit_127.0.0.1_ephemeral_port_withdrawal_operation_only',
        'signature':'pinned_P256_SHA256_raw64_original_bearer_request_account_provider',
        'credential_storage':'invocation_memory_only_no_JS_logs_cookie_cache_or_vault_write',
        'failure':'retire_original_operation_unknown_ACK_never_resubmit',
        'result':'account_closure_and_provider_ACK_separate_whole_erasure_false'}
    # Shape and exact bounds stay versioned. No environment switch can enable it.
    if (json.dumps(p,sort_keys=True)!=json.dumps(expected,sort_keys=True) or p.get('version')!='1.0.0' or p.get('scope')!='isolated_loopback_review'
        or any(p.get(k) is not False for k in ['runtime_registered','native_plugin_registered',
            'operating_member_transport_authorized','provider_live_calls_authorized','actual_OS_member_attestation',
            'automatic_retry','whole_erasure_receipt'])
        or [p.get(k) for k in ['maximum_request_bytes','maximum_response_bytes','maximum_payload_bytes','timeout_seconds','maximum_proof_seconds']] != [20480,8192,4096,2,30]):
        raise RuntimeError('isolated withdrawal wire policy unavailable')
    return p


class ProviderWithdrawalHTTPInvocationLocal:
    def __init__(self, *, binding, nonces, flow_factory, deployment_context, status_preparation=None):
        withdrawal_http_policy()
        if (not reviewed_source_context(deployment_context) or type(binding) is not PostgresWithdrawalBindingLocal
            or type(nonces) is not PostgresAppleWithdrawalNonceLocal or not callable(flow_factory)):
            raise ValueError('explicit isolated original binding nonce and closure adapters required')
        self._binding,self._nonces,self._factory=binding,nonces,flow_factory
        require_component_context(deployment_context,binding)
        require_repository_context(deployment_context,nonces.execute,nonces.begin,nonces.commit,nonces.rollback)
        self._context=deployment_context
        self._lock=Lock();self._original=None;self._challenge_used=False;self._close_used=False;self._retired=False
        self._nonce_digest=None
        if status_preparation is not None:
            from .app_withdrawal_status_lookup_local import PostgresWithdrawalLookupPreparationLocal
            if type(status_preparation) is not PostgresWithdrawalLookupPreparationLocal or status_preparation._binding is not binding:
                raise ValueError('same original lookup preparation required')
        self._status_preparation=status_preparation;self._status_grant=None;self._prepare_used=False

    def __repr__(self):return '<ProviderWithdrawalHTTPInvocationLocal redacted>'

    def _lookup(self, bearer, request_id):
        row=self._binding._read(hashlib.sha256(bearer.encode('ascii')).hexdigest(),None)
        identity=tuple(row[k] for k in ['account_ref','provider','provider_subject_ref','participant_id','session_expires_at'])
        original=(hashlib.sha256(bearer.encode('ascii')).hexdigest(),request_id,identity)
        if self._original is None:self._original=original
        elif self._original!=original:raise RuntimeError('original withdrawal invocation changed')
        return row

    def _signed(self, row, request_id, kind, fields):
        p=withdrawal_http_policy();now=datetime.now(timezone.utc);expiry=_utc(row['session_expires_at'])
        scope=proof_scope(self._binding._proof_profile,self._binding._key,kind)
        issued=_ms(now);expires=min(issued+p['maximum_proof_seconds']*1000,_ms(expiry))
        if issued>=expires:raise RuntimeError('original proof expired')
        payload={'version':'1.0.0','scope':scope,'kind':kind,'request_id':request_id,
            'account_ref':row['account_ref'],'provider':row['provider'],'session_ref':'sha256:'+self._original[0],
            'session_expires_at':row['session_expires_at'],'issued_ms':issued,'expires_ms':expires,**fields}
        payload['scope']=scope
        body=json.dumps(payload,sort_keys=True,separators=(',',':')).encode()
        if len(body)>p['maximum_payload_bytes']:raise RuntimeError('proof bound exceeded')
        signature=self._binding._key.sign(body,ec.ECDSA(hashes.SHA256()))
        r,s=utils.decode_dss_signature(signature)
        result=json.dumps({'version':'1.0.0','scope':scope,'payload':base64.b64encode(body).decode(),
            'signature':base64.b64encode(r.to_bytes(32,'big')+s.to_bytes(32,'big')).decode()},sort_keys=True,separators=(',',':')).encode()
        if len(result)>p['maximum_response_bytes'] or _ms(datetime.now(timezone.utc))>=expires:raise RuntimeError('proof unavailable')
        return result

    def dispatch(self, *, bearer, body):
        p=withdrawal_http_policy()
        if (type(bearer) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{32,200}',bearer)
            or type(body) is not bytes or not 1<=len(body)<=p['maximum_request_bytes']):raise ValueError('bounded original native request required')
        try:
            raw=json.loads(body,object_pairs_hook=_pairs)
            if type(raw) is not dict or any(type(v) is not str for v in raw.values()):raise ValueError()
            method=raw.get('method');request_id=raw.get('request_id')
            if type(request_id) is not str or str(UUID(request_id))!=request_id:raise ValueError()
            fields={'method','request_id'}
            if method=='withdrawal_close':fields|={'id_token','authorization_code'};fields|={'nonce'} if 'nonce' in raw else set()
            elif method!='withdrawal_challenge':raise ValueError()
            if set(raw)!=fields:raise ValueError()
            if method=='withdrawal_close' and (not re.fullmatch(r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+',raw['id_token'])
                or len(raw['id_token'].encode())>16384 or not re.fullmatch(r'[A-Za-z0-9._~+/=-]{16,1024}',raw['authorization_code'])):raise ValueError()
            if 'nonce' in raw and not re.fullmatch(r'[A-Za-z0-9_-]{32,128}',raw['nonce']):raise ValueError()
        except Exception:raise ValueError('native method and UUID only; no account provider or success claims') from None
        if not self._lock.acquire(blocking=False):raise RuntimeError('withdrawal wire held; do not retry')
        try:
            if self._retired:raise RuntimeError('original invocation retired')
            if self._status_preparation is not None and self._status_grant is None:
                raise RuntimeError('committed native readback preparation required before challenge or close')
            row=self._lookup(bearer,request_id);participant=issue_server_participant_context(row['participant_id'])
            if method=='withdrawal_challenge':
                if row['provider']!='apple' or self._challenge_used or self._close_used:raise RuntimeError('challenge held')
                self._challenge_used=True
                challenge=self._nonces.issue(account_ref=row['account_ref'],participant=participant,current_token=bearer)
                self._nonce_digest=hashlib.sha256(challenge['nonce'].encode()).digest()
                row=self._lookup(bearer,request_id)
                issued,expires=_utc(challenge['issued_at']),_utc(challenge['expires_at'])
                if not issued<=datetime.now(timezone.utc)<expires or expires>_utc(row['session_expires_at']) or not 0<(expires-issued).total_seconds()<=300:raise RuntimeError('original challenge expired')
                return self._signed(row,request_id,'withdrawal_challenge',challenge)
            if self._close_used:raise RuntimeError('closure already attempted')
            self._close_used=True
            nonce=raw.get('nonce')
            if (row['provider']=='apple' and (not self._challenge_used or nonce is None or hashlib.sha256(nonce.encode()).digest()!=self._nonce_digest)) or (row['provider']=='google' and nonce is not None):raise RuntimeError('original provider challenge required')
            flow=self._factory(row['provider'],nonce)
            if (type(flow) is not ProviderWithdrawalCloseLocal or flow._normalizer._provider!=row['provider']
                or flow._key!=self._nonces._key or flow._withdrawal.accounts.execute is not self._binding._accounts.execute
                or (row['provider']=='apple' and flow._nonces is not self._nonces)):
                raise RuntimeError('original typed same-connection closure composition required')
            lookup_args={} if self._status_preparation is None else {'status_lookup_guard':self._status_preparation.close_guard(self._status_grant)}
            result=flow.run(participant=participant,current_token=bearer,id_token=raw['id_token'],authorization_code=raw['authorization_code'],nonce=nonce,**lookup_args)
            if result['account_closed'] is not True:raise RuntimeError('closure ACK unconfirmed')
            outcome=result.get('provider_result') or {}
            acknowledged=(outcome.get('state')=='acknowledged_recorded_local_only' and outcome.get('provider_acknowledged') is True
                and outcome.get('authority_confirmed_after_dispatch') is True and outcome.get('acknowledgement_persisted') is True)
            self._retired=True
            return self._signed(row,request_id,'withdrawal_receipt',{'account_closed':True,'provider_acknowledged':acknowledged,'whole_erasure':False})
        except Exception:
            self._retired=True
            raise RuntimeError('withdrawal response unconfirmed; do not resubmit') from None
        finally:self._lock.release()
