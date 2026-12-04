"""Public Google native-owner proof; no TEST proof/key namespace translation.

The final material factory supplies a version-pinned private key. This adapter
checks the independently reviewed public pin before pre-COMMIT signing. The
checked-in pin is null and therefore cannot sign. No key is fetched here.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .app_google_sdk_owner_local import _GoogleSDKOwnerSigner
from .app_public_dispatch import PublicRequestOperation
from .config_loader import load


def _policy():
    p = load('app_public_google_owner_review')
    if (set(p) != {'version', 'scope', 'proof_scope', 'public_key_sha256', 'client_id', 'algorithm'}
            or p['version'] != '1.0.0-public-google-owner-review-20261020'
            or p['scope'] != 'public_original_google_native_owner_not_TEST_proof'
            or p['proof_scope'] != 'poppy_public_v1_binding_google_sdk_owner'
            or p['client_id'] != load('app_login_plan')['google_login']['server_oauth_client_id']
            or type(p['public_key_sha256']) is not str
            or not re.fullmatch('[0-9a-f]{64}', p['public_key_sha256'])):
        raise PermissionError('reviewed public Google ownership pin required')
    expected = dict(version='1.0.0', kind='google_sdk_owner_binding',
        digest_domain='poppy-google-sdk-owner-v1', bundle_identifier='com.miraylab.poppy',
        maximum_payload_bytes=1536, maximum_envelope_bytes=2048,
        maximum_identity_age_seconds=30, maximum_subject_bytes=512, nonce_bytes=32,
        maximum_session_days=load('beta_privacy')['retention']['service_data_retention_days'],
        signature='pinned_P256_SHA256_raw64')
    if (p['algorithm'] != expected
            or json.dumps(p['algorithm'], sort_keys=True) != json.dumps(expected, sort_keys=True)):
        raise PermissionError('fixed Google ownership envelope contract required')
    return p


class PublicGoogleSDKOwnerSigner(_GoogleSDKOwnerSigner):
    def __init__(self, *, operation, signing_key_loader, clock=lambda:datetime.now(timezone.utc),
                 random_bytes=secrets.token_bytes):
        if (type(operation) is not PublicRequestOperation or operation._operation != 'new_login'
                or not callable(signing_key_loader) or not callable(clock) or not callable(random_bytes)):
            raise TypeError('original public login and trusted signing loader required')
        operation.check()
        p = _policy()
        self._operation, self._loader = operation, signing_key_loader
        self._snapshot = json.dumps(p, sort_keys=True)
        self.client_id = p['client_id']
        self._clock, self._random = clock, random_bytes
        self._material_used = False

    def __repr__(self):
        return '<PublicGoogleSDKOwnerSigner redacted>'

    def _check(self):
        self._operation.check()
        if json.dumps(_policy(), sort_keys=True) != self._snapshot:
            raise PermissionError('original Google ownership binding changed')

    def _policy(self):
        self._check()
        return _policy()['algorithm']

    def _material(self):
        self._check()
        if self._material_used:
            raise PermissionError('ownership signing material already used')
        self._material_used = True
        key = self._loader(self._operation)
        self._check()
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError('pinned P-256 signing material required')
        raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        if hashlib.sha256(raw).hexdigest() != _policy()['public_key_sha256']:
            raise PermissionError('public owner key pin mismatch')
        return key, _policy()['proof_scope']
