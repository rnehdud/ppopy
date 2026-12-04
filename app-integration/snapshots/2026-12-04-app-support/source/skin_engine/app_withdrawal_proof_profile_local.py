"""Explicit TEST candidate signing domain; this does not activate a runtime.

The deployment composition, never an HTTP body, chooses this immutable
profile. Its P256 pin must differ from the isolated proof and restore pins.
The reserved operating namespace remains unavailable. Actual key assignment,
source inspection and deployment need their separate exact review.
"""
import hashlib
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .config_loader import load

_EXPECTED = dict(version='1.0.0', scope='withdrawal_test_candidate_profile_review',
    namespace='app_withdrawal_test_v1', binding_scope='app_withdrawal_test_v1_binding',
    operation_scope='app_withdrawal_test_v1_operation',
    reserved_operating_namespace='app_withdrawal_operating_v1_separate_exact_review_required',
    runtime_registered=False, native_plugin_registered=False, operating_key_registered=False,
    operating_member_transport_authorized=False, whole_erasure_receipt=False,
    key_rule='explicit_P256_source_pin_distinct_from_isolated_and_restore_pins',
    selection='trusted_composition_only_never_request_or_response_selected',
    activation='exact_key_source_DB_API_server_native_review_required')


def proof_profile_policy():
    p = load('app_withdrawal_proof_profile_local')
    if p != _EXPECTED or any(type(p[k]) is not type(v) for k, v in _EXPECTED.items()):
        raise RuntimeError('withdrawal TEST candidate proof policy unavailable')
    return p


class WithdrawalProofProfileLocal:
    def __init__(self, *, public_key_x963, expected_key_sha256, isolated_key_sha256,
                 restore_key_sha256, deployment_context):
        proof_profile_policy()
        from .app_withdrawal_test_source_context import reviewed_source_context
        pins = (expected_key_sha256, isolated_key_sha256, restore_key_sha256)
        if (not reviewed_source_context(deployment_context) or type(public_key_x963) is not bytes
                or any(type(p) is not str or re.fullmatch('[0-9a-f]{64}', p) is None for p in pins)
                or len(set(pins)) != 3 or hashlib.sha256(public_key_x963).hexdigest() != expected_key_sha256):
            raise ValueError('explicit distinct source isolated and restore P256 pins required')
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public_key_x963)
        if key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint) != public_key_x963:
            raise ValueError('canonical uncompressed P256 source key required')
        self._pins, self._public = pins, public_key_x963
        self._context=deployment_context
        if self._context!='synthetic_test':self._context.require_profile(self._public,self._pins)

    def __setattr__(self, name, value):
        if hasattr(self, name): raise AttributeError('original proof profile is immutable')
        object.__setattr__(self, name, value)

    def __repr__(self): return '<WithdrawalProofProfileLocal redacted>'

    def require_key(self, key):
        proof_profile_policy()
        if self._context!='synthetic_test':self._context.require_profile(self._public,self._pins)
        if isinstance(key, ec.EllipticCurvePrivateKey): key = key.public_key()
        if (not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1)
                or key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint) != self._public):
            raise ValueError('original TEST candidate proof key required')

    def scope(self, kind):
        p = proof_profile_policy()
        if kind not in {'withdrawal_binding', 'withdrawal_lookup_grant', 'withdrawal_challenge',
                        'withdrawal_receipt', 'withdrawal_status'}:
            raise ValueError('fixed proof purpose required')
        return p['binding_scope' if kind == 'withdrawal_binding' else 'operation_scope']


def proof_scope(profile, key, kind):
    if profile is None:
        return 'isolated_local_review' if kind == 'withdrawal_binding' else 'isolated_loopback_review'
    if type(profile) is not WithdrawalProofProfileLocal:
        raise ValueError('typed original proof profile required')
    profile.require_key(key)
    return profile.scope(kind)
