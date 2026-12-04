"""Local per-login Google SDK ownership proof, piggybacked on session issuance.

No raw subject retention, new credential record, SDK access or runtime default.
The account transaction must prepare this proof before dispatching COMMIT.
"""
from datetime import datetime, timezone
import base64
import hashlib
import json
import re
import secrets

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from .app_google_identity import GoogleIdTokenVerifier
from .app_identity import require_server_identity_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_withdrawal_proof_profile_local import proof_scope
from .config_loader import load

_ISSUER = object()


def policy():
    p = load('app_google_sdk_owner_local')
    expected = dict(version='1.0.0',scope='local_google_sdk_owner_binding_review',runtime_registered=False,
        native_registered=False,public_enabled=False,whole_erasure_receipt=False,kind='google_sdk_owner_binding',
        isolated_proof_scope='isolated_local_review_google_sdk_owner',
        test_proof_scope='app_withdrawal_test_v1_binding_google_sdk_owner',digest_domain='poppy-google-sdk-owner-v1',
        bundle_identifier='com.miraylab.poppy',maximum_payload_bytes=1536,maximum_envelope_bytes=2048,
        maximum_identity_age_seconds=30,maximum_subject_bytes=512,nonce_bytes=32,maximum_session_days=56,
        expired_proof_use='local_exact_session_credential_retirement_only',
        session_vault_contract_version='1.1.0-google-sdk-owner-review',maximum_vault_bytes=4096,maximum_sdk_archive_bytes=65536,signature='pinned_P256_SHA256_raw64')
    if p != expected or any(type(p[k]) is not type(v) for k,v in expected.items()):
        raise ValueError('exact Google SDK owner review policy required')
    if p['maximum_session_days'] != load('beta_privacy')['retention']['service_data_retention_days']:
        raise ValueError('Google owner proof and original session retention must agree')
    return p


def _utc_ms(value):
    if not isinstance(value,datetime) or value.tzinfo is None or value.utcoffset().total_seconds()!=0:
        raise ValueError('server UTC clock required')
    return int(value.timestamp()*1000)


def owner_digest(*, client_id, nonce, subject):
    """Length-prefixed UTF-8 avoids cross-language JSON escaping differences."""
    return _owner_digest(policy(), client_id=client_id, nonce=nonce, subject=subject)


def _owner_digest(p, *, client_id, nonce, subject):
    if (type(client_id) is not str or not re.fullmatch(r'[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com',client_id)
            or type(nonce) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{43}',nonce)
            or type(subject) is not str or not 1<=len(subject.encode())<=p['maximum_subject_bytes']):
        raise ValueError('bounded Google SDK owner digest inputs required')
    value=hashlib.sha256()
    for part in (p['digest_domain'],client_id,nonce,subject):
        raw=part.encode('utf-8');value.update(len(raw).to_bytes(4,'big'));value.update(raw)
    return value.hexdigest()


class GoogleSDKOwnerGrantLocal:
    __slots__=('identity','_signer','_nonce','_digest','_used')
    def __init__(self,*,identity,signer,nonce,digest,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('verified original Google SDK owner required')
        for k,v in dict(identity=identity,_signer=signer,_nonce=nonce,_digest=digest,_used=False).items():
            object.__setattr__(self,k,v)
    def __setattr__(self,name,value):raise AttributeError('original Google owner grant is immutable')
    def __repr__(self):return '<GoogleSDKOwnerGrantLocal redacted>'

    def prepare(self,*,identity,session_digest_hex,expires_at):
        original=require_server_identity_context(self.identity)
        if (self._used or identity['provider']!='google'
                or identity['provider_subject_ref']!=original._normalized_assertion()['provider_subject_ref']):
            raise ValueError('same original Google identity required')
        if type(session_digest_hex) is not str or re.fullmatch('[0-9a-f]{64}',session_digest_hex) is None:
            raise ValueError('rotated app session digest required')
        object.__setattr__(self,'_used',True)
        return self._signer._prepare(self,session_digest_hex=session_digest_hex,expires_at=expires_at)


class _GoogleSDKOwnerSigner:
    """Shared verification/envelope algorithm; concrete classes own admission."""

    def _policy(self):
        return policy()

    def _check(self):
        if self._context is not None:
            self._context.require_active_request()

    def _material(self):
        key, profile = self._key, self._profile
        if self._context is not None:
            from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
            self._check()
            material = self._source_key_loader()
            if type(material) is not WithdrawalKeyMaterialLocal or material._context is not self._context:
                raise ValueError("same pinned Google signing material required")
            material.check(); key, profile = material._signing, material._profile
        return key, proof_scope(profile, key, "withdrawal_binding") + "_google_sdk_owner"

    def __init__(self,*,signing_key,client_id,deployment_context,proof_profile=None,
                 clock=lambda:datetime.now(timezone.utc),random_bytes=secrets.token_bytes,source_key_loader=None):
        p=policy()
        from .app_google_login_token_local import google_source_context
        self._context=google_source_context(deployment_context)
        if self._context is None:
            if (not isinstance(signing_key,ec.EllipticCurvePrivateKey) or not isinstance(signing_key.curve,ec.SECP256R1)
                    or source_key_loader is not None):raise ValueError('explicit local Google proof adapters required')
        elif signing_key is not None or proof_profile is not None or not callable(source_key_loader):
            raise ValueError('request-owned pinned Google proof loader required')
        if (type(client_id) is not str or not re.fullmatch(r'[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com',client_id)
                or not callable(clock) or not callable(random_bytes)):
            raise ValueError('explicit local Google proof adapters required')
        scope=(proof_scope(proof_profile,signing_key,'withdrawal_binding')+'_google_sdk_owner'
            if self._context is None else p['test_proof_scope'])
        if scope not in {p['isolated_proof_scope'],p['test_proof_scope']}:
            raise ValueError('distinct original Google proof purpose required')
        self._key,self._profile,self.client_id,self._clock,self._random=signing_key,proof_profile,client_id,clock,random_bytes
        self._source_key_loader=source_key_loader
    def __repr__(self):return '<GoogleSDKOwnerSignerLocal redacted>'

    def verify_original(self,normalizer,credential):
        p=self._policy()
        self._check()
        if (type(normalizer) is not ProviderIdentityNormalizer or normalizer._provider!='google'
                or type(normalizer._verify_credential) is not GoogleIdTokenVerifier
                or normalizer._verify_credential._audience!=self.client_id):
            raise ValueError('same cryptographic Google verifier and client required')
        # Exactly one original ID-token verification; no additional Google
        # request, refresh, identity claim from JS or reauthentication UI.
        subject=normalizer._verify_credential(credential)
        identity=normalizer._normalize_verified_subject(subject)
        nonce=self._random(p['nonce_bytes'])
        if type(nonce) is not bytes or len(nonce)!=p['nonce_bytes']:
            raise ValueError('fresh Google owner salt unavailable')
        encoded=base64.urlsafe_b64encode(nonce).decode('ascii').rstrip('=')
        return GoogleSDKOwnerGrantLocal(identity=identity,signer=self,nonce=encoded,
            digest=_owner_digest(p,client_id=self.client_id,nonce=encoded,subject=subject),_issuer=_ISSUER)

    def _prepare(self,grant,*,session_digest_hex,expires_at):
        p=self._policy();self._check();now=self._clock();issued=_utc_ms(now)
        identity=require_server_identity_context(grant.identity)
        if not 0<=(now-identity.verified_at).total_seconds()<=p['maximum_identity_age_seconds']:
            raise ValueError('original Google identity expired before session commit')
        if type(expires_at) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)',expires_at):
            raise ValueError('original UTC app session expiry required')
        expires=_utc_ms(datetime.fromisoformat(expires_at.replace('Z','+00:00')))
        if not issued<expires<=issued+p['maximum_session_days']*86400000:
            raise ValueError('owner proof cannot extend app session expiry')
        key,scope=self._material()
        self._check()
        # Material loading can outlive the fresh verified identity window.
        now=self._clock();issued=_utc_ms(now)
        if (not 0<=(now-identity.verified_at).total_seconds()<=p['maximum_identity_age_seconds']
                or not issued<expires<=issued+p['maximum_session_days']*86400000):
            raise ValueError('original Google identity expired during material loading')
        payload=json.dumps(dict(version=p['version'],scope=scope,kind=p['kind'],provider='google',
            bundle_identifier=p['bundle_identifier'],client_id=self.client_id,session_ref='sha256:'+session_digest_hex,
            owner_nonce=grant._nonce,owner_digest=grant._digest,issued_ms=issued,expires_ms=expires),
            sort_keys=True,separators=(',',':')).encode()
        if len(payload)>p['maximum_payload_bytes']:raise ValueError('Google owner proof too large')
        r,s=utils.decode_dss_signature(key.sign(payload,ec.ECDSA(hashes.SHA256())))
        envelope=json.dumps(dict(version=p['version'],scope=scope,payload=base64.b64encode(payload).decode(),
            signature=base64.b64encode(r.to_bytes(32,'big')+s.to_bytes(32,'big')).decode()),sort_keys=True,separators=(',',':'))
        if len(envelope.encode())>p['maximum_envelope_bytes']:raise ValueError('Google owner envelope too large')
        self._check()
        return envelope


class GoogleSDKOwnerSignerLocal(_GoogleSDKOwnerSigner):
    """Existing TEST/local admission; public requests use a separate class."""
