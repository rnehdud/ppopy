"""Explicit raw-key decoding for OFF synthetic composition, never secret access."""
import base64
import hashlib
import json
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from .config_loader import load
from .app_withdrawal_reference_keys_local import WithdrawalReferenceKeysLocal
from .app_withdrawal_proof_profile_local import WithdrawalProofProfileLocal
from tools.p3_a05_app_auth_lambda import _keys as original_login_keys

_EXPECTED=dict(version='1.0.0',scope='explicit_synthetic_withdrawal_key_material_review',
 runtime_registered=False,operating_secret_access_authorized=False,namespace='app_withdrawal_test_v1',
 maximum_secret_bytes=8192,maximum_reference_key_bytes=64,
 selection='explicit_server_bytes_no_environment_HTTP_AWS_fallback',
 login_identity='original_auth_keys_parser_subject_only_preserve_existing_binding',
 signing='canonical_unencrypted_DER_PKCS8_P256_separate_source_restore_isolated',
 activation='exact_source_key_IAM_API_native_review_required')


def policy():
    p=load('app_withdrawal_key_material_local')
    if p!=_EXPECTED or any(type(p[k]) is not type(v) for k,v in _EXPECTED.items()):raise RuntimeError('withdrawal key material policy unavailable')
    return p


def _object(raw,bound):
    if type(raw) is not bytes or not 0<len(raw)<=bound:raise ValueError()
    def pairs(values):
        result={}
        for k,v in values:
            if k in result:raise ValueError()
            result[k]=v
        return result
    value=json.loads(raw,object_pairs_hook=pairs)
    if type(value) is not dict:raise ValueError()
    return value


def _b64(value):
    if type(value) is not str:raise ValueError()
    raw=base64.b64decode(value,validate=True)
    if base64.b64encode(raw).decode()!=value:raise ValueError()
    return raw


def _public(raw):
    if len(raw)!=65:raise ValueError()
    key=ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(),raw)
    if key.public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)!=raw:raise ValueError()
    return raw


class WithdrawalKeyMaterialLocal:
    def __init__(self,*,original_login_secret,withdrawal_secret,deployment_context):
        p=policy()
        from .app_withdrawal_test_source_context import reviewed_source_context
        try:
            if not reviewed_source_context(deployment_context):raise ValueError()
            rate,subject,email,_=original_login_keys(_object(original_login_secret,p['maximum_secret_bytes']))
            v=_object(withdrawal_secret,p['maximum_secret_bytes'])
            if (set(v)!={'version','configured','namespace','reference_hmac_b64','source_private_pkcs8_b64','restore_public_x963_b64','isolated_public_x963_b64'}
                or v['version']!='1.0.0' or v['configured'] is not True or v['namespace']!=p['namespace']):raise ValueError()
            ref=_b64(v['reference_hmac_b64'])
            if not 32<=len(ref)<=p['maximum_reference_key_bytes'] or ref in (rate,subject,email):raise ValueError()
            encoded=_b64(v['source_private_pkcs8_b64'])
            key=serialization.load_der_private_key(encoded,password=None)
            if (not isinstance(key,ec.EllipticCurvePrivateKey) or not isinstance(key.curve,ec.SECP256R1)
                or key.private_bytes(serialization.Encoding.DER,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())!=encoded
                or key.private_numbers().private_value.to_bytes(32,'big') in (rate,subject,email,ref)):raise ValueError()
            public=_public(key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint))
            restore=_public(_b64(v['restore_public_x963_b64']));isolated=_public(_b64(v['isolated_public_x963_b64']))
            refs=WithdrawalReferenceKeysLocal(subject_reference_key=subject,withdrawal_reference_key=ref,deployment_context=deployment_context)
            profile=WithdrawalProofProfileLocal(public_key_x963=public,expected_key_sha256=hashlib.sha256(public).hexdigest(),
                isolated_key_sha256=hashlib.sha256(isolated).hexdigest(),restore_key_sha256=hashlib.sha256(restore).hexdigest(),deployment_context=deployment_context)
        except Exception:
            raise ValueError('withdrawal key material unconfirmed') from None
        self._references,self._signing,self._profile,self._restore_public=refs,key,profile,restore
        self._context=deployment_context

    def __setattr__(self,name,value):
        if hasattr(self,name):raise AttributeError('withdrawal key material is immutable')
        object.__setattr__(self,name,value)
    def __repr__(self):return '<WithdrawalKeyMaterialLocal redacted>'
    def check(self):
        policy();self._references.check();self._profile.require_key(self._signing)
        if hashlib.sha256(self._restore_public).hexdigest()!=self._profile._pins[2]:raise ValueError('withdrawal restore pin unconfirmed')
