"""OFF per-login proof for conditional local Kakao SDK retirement, no SDK/HTTP."""
import base64,hashlib,json,re,secrets
from datetime import datetime,timezone
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec,utils
from .app_google_sdk_owner_local import _utc_ms
from .config_loader import load


def policy():
    p=load('app_kakao_sdk_owner_local')
    expected=dict(version='1.0.0',scope='local_kakao_sdk_owner_binding_review',runtime_registered=False,
        native_registered=False,public_enabled=False,whole_erasure_receipt=False,kind='kakao_sdk_owner_binding',
        isolated_proof_scope='isolated_local_review_kakao_sdk_owner',test_proof_scope='app_withdrawal_test_v1_binding_kakao_sdk_owner',
        digest_domain='poppy-kakao-sdk-owner-v1',bundle_identifier='com.miraylab.poppy',maximum_payload_bytes=1536,
        maximum_envelope_bytes=2048,maximum_identity_age_seconds=30,maximum_token_bytes=2048,nonce_bytes=32,
        maximum_session_days=56,expired_proof_use='local_exact_session_credential_retirement_only',
        session_vault_contract_version='1.2.0-kakao-sdk-owner-review',maximum_vault_bytes=4096,
        maximum_sdk_archive_bytes=65536,signature='pinned_P256_SHA256_raw64')
    if (p!=expected or any(type(p[k]) is not type(v) for k,v in expected.items())
            or p['maximum_session_days']!=load('beta_privacy')['retention']['service_data_retention_days']):
        raise ValueError('exact Kakao SDK owner policy required')
    return p


def owner_digest(*,app_id,nonce,access_digest):
    return _owner_digest(policy(),app_id=app_id,nonce=nonce,access_digest=access_digest)


def _owner_digest(p,*,app_id,nonce,access_digest):
    if (type(app_id) is not int or app_id!=load('app_login_plan')['kakao_login']['expected_app_id']
            or type(nonce) is not str or not re.fullmatch('[A-Za-z0-9_-]{43}',nonce)
            or type(access_digest) is not str or not re.fullmatch('[0-9a-f]{64}',access_digest)):
        raise ValueError('bounded verified Kakao SDK digest inputs required')
    h=hashlib.sha256()
    for part in (p['digest_domain'],str(app_id),nonce,access_digest):
        raw=part.encode();h.update(len(raw).to_bytes(4,'big'));h.update(raw)
    return h.hexdigest()


class _KakaoSDKOwnerSigner:
    def _policy(self):return policy()

    def _check(self):
        if self._context is not None:self._context.require_active_request()

    def _material(self):
        p=self._policy()
        if self._context is None:return self.key,p['isolated_proof_scope']
        from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
        from .app_withdrawal_proof_profile_local import proof_scope
        from .app_kakao_source_context import kakao_source_context
        kakao_source_context(self._context);material=self._source_key_loader()
        if type(material) is not WithdrawalKeyMaterialLocal or material._context is not self._context:
            raise ValueError('same pinned Kakao signing material required')
        material.check();key=material._signing
        scope=proof_scope(material._profile,key,'withdrawal_binding')+'_kakao_sdk_owner'
        if scope!=p['test_proof_scope']:raise ValueError('distinct Kakao source proof scope required')
        return key,scope

    def __init__(self,*,signing_key,deployment_context,clock=lambda:datetime.now(timezone.utc),random_bytes=secrets.token_bytes,source_key_loader=None):
        policy()
        from .app_kakao_source_context import kakao_source_context
        try:self._context=kakao_source_context(deployment_context)
        except Exception:raise ValueError('explicit synthetic Kakao owner proof or sealed source required') from None
        if self._context is None:
            if (not isinstance(signing_key,ec.EllipticCurvePrivateKey) or not isinstance(signing_key.curve,ec.SECP256R1)
                    or source_key_loader is not None):raise ValueError('explicit synthetic Kakao owner proof only')
        elif signing_key is not None or not callable(source_key_loader):
            raise ValueError('request-owned pinned Kakao proof loader required')
        if not callable(clock) or not callable(random_bytes):
            raise ValueError('explicit synthetic Kakao owner proof only')
        self.key,self.clock,self.random=signing_key,clock,random_bytes
        self._source_key_loader=source_key_loader
    def __repr__(self):return '<KakaoSDKOwnerSignerLocal redacted>'

    def prepare(self,captured,*,identity,session_digest_hex,expires_at):
        from .app_kakao_admin_target_local import CapturedKakaoAdminTarget
        p=self._policy()
        self._check()
        if (type(captured) is not CapturedKakaoAdminTarget or not captured._persisted or captured._owner_prepared
                or identity!=captured.identity._normalized_assertion() or identity['provider']!='kakao'):
            raise ValueError('same fresh persisted Kakao login before COMMIT required')
        # Consume before every remaining failure point. A failed proof rolls
        # back login; it cannot be reissued from that rolled-back capture.
        object.__setattr__(captured,'_owner_prepared',True)
        if captured._context is not self._context:raise ValueError('same original Kakao proof request required')
        self._check()
        now=self.clock();issued=_utc_ms(now)
        if (not 0<=(now-captured.identity.verified_at).total_seconds()<=p['maximum_identity_age_seconds']
                or type(session_digest_hex) is not str or not re.fullmatch('[0-9a-f]{64}',session_digest_hex)
                or type(expires_at) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)',expires_at)):
            raise ValueError('same fresh persisted Kakao login before COMMIT required')
        expires=_utc_ms(datetime.fromisoformat(expires_at.replace('Z','+00:00')))
        if not issued<expires<=issued+p['maximum_session_days']*86400000:
            raise ValueError('Kakao SDK proof cannot extend original session')
        salt=self.random(p['nonce_bytes'])
        if type(salt) is not bytes or len(salt)!=p['nonce_bytes']:raise ValueError('fresh Kakao owner salt required')
        nonce=base64.urlsafe_b64encode(salt).decode().rstrip('=');app=load('app_login_plan')['kakao_login']['expected_app_id']
        key,scope=self._material()
        self._check()
        after=self.clock();issued=_utc_ms(after)
        if not 0<=(after-captured.identity.verified_at).total_seconds()<=p['maximum_identity_age_seconds']:
            raise ValueError('same fresh persisted Kakao login before COMMIT required')
        if not issued<expires<=issued+p['maximum_session_days']*86400000:
            raise ValueError('Kakao SDK proof cannot extend original session')
        payload=json.dumps(dict(version=p['version'],scope=scope,kind=p['kind'],provider='kakao',
            bundle_identifier=p['bundle_identifier'],app_id=app,session_ref='sha256:'+session_digest_hex,
            owner_nonce=nonce,owner_digest=_owner_digest(p,app_id=app,nonce=nonce,access_digest=captured._access_digest),
            issued_ms=issued,expires_ms=expires),sort_keys=True,separators=(',',':')).encode()
        if len(payload)>p['maximum_payload_bytes']:raise ValueError('Kakao SDK proof too large')
        r,s=utils.decode_dss_signature(key.sign(payload,ec.ECDSA(hashes.SHA256())))
        envelope=json.dumps(dict(version=p['version'],scope=scope,payload=base64.b64encode(payload).decode(),
            signature=base64.b64encode(r.to_bytes(32,'big')+s.to_bytes(32,'big')).decode()),sort_keys=True,separators=(',',':'))
        if len(envelope.encode())>p['maximum_envelope_bytes']:raise ValueError('Kakao SDK envelope too large')
        self._check()
        return envelope


class KakaoSDKOwnerSignerLocal(_KakaoSDKOwnerSigner):
    """Existing exact TEST/local admission; public proof scope stays separate."""


_OWNER_ISSUER=object()


class KakaoSDKOwnerGrant:
    """Opaque original signer capability; request JSON cannot construct it."""
    __slots__=('_signer','_context','_used')
    def __init__(self,*,signer,context,_issuer=None):
        if _issuer is not _OWNER_ISSUER:raise TypeError('original server Kakao signer capability required')
        object.__setattr__(self,'_signer',signer);object.__setattr__(self,'_context',context);object.__setattr__(self,'_used',False)
    def __setattr__(self,*_):raise AttributeError('Kakao owner grant is immutable')
    def __repr__(self):return '<KakaoSDKOwnerGrant redacted>'
    def _check(self):self._signer._check()
    def prepare(self,captured,**kwargs):
        self._check()
        if self._used or captured._context is not self._context:
            raise ValueError('same single-use original Kakao owner required')
        object.__setattr__(self,'_used',True)
        return self._signer.prepare(captured,**kwargs)


def _issue_original_kakao_owner(signer,context):
    # Internal composition only. Each concrete signer owns its admission; no
    # import of a public adapter is introduced into the TEST source closure.
    signer._check()
    return KakaoSDKOwnerGrant(signer=signer,context=context,_issuer=_OWNER_ISSUER)


def require_kakao_owner_pair(owner,captured):
    from .app_kakao_admin_target_local import CapturedKakaoAdminTarget
    if type(captured) is not CapturedKakaoAdminTarget:
        raise ValueError('original Kakao target required')
    if type(owner) not in (KakaoSDKOwnerSignerLocal,KakaoSDKOwnerGrant) or owner._context is not captured._context:
        raise ValueError('same original Kakao signer and capture required')
    if type(owner) is KakaoSDKOwnerGrant:owner._check()
