"""Verify pinned public receipts only; never elevate possession to DB authority."""
import base64
import hashlib
import json
import re
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec


def verify(raw, *, artifact_sha256, plan):
    try:
        if type(raw) is not bytes or not 0 < len(raw) < 16384:
            raise ValueError()
        if hashlib.sha256(raw).hexdigest() != artifact_sha256:
            raise ValueError()
        def pairs(items):
            result = {}
            for k, v in items:
                if k in result: raise ValueError()
                result[k] = v
            return result
        observed = json.loads(raw, object_pairs_hook=pairs)
        if set(observed) != {'source','restore','isolated'}: raise ValueError()
        pins = set()
        nonces = set()
        def b64(v):
            if type(v) is not str: raise ValueError()
            b = base64.b64decode(v, validate=True)
            if base64.b64encode(b).decode() != v: raise ValueError()
            return b
        for p, v in observed.items():
            if set(v) != {'ARN','VersionId','public_x963_b64','public_sha256',
                          'challenge_b64','signature_der_b64'}: raise ValueError()
            if v['VersionId'] != plan['version_tokens'][p] or not v['ARN'].startswith(
                'arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:'+plan['names'][p]+'-'):
                raise ValueError()
            public = b64(v['public_x963_b64'])
            if len(public) != 65 or public[0] != 4 or hashlib.sha256(public).hexdigest() != v['public_sha256']:
                raise ValueError()
            key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
            challenge = b64(v['challenge_b64'])
            content = json.loads(challenge, object_pairs_hook=pairs)
            if set(content) != {'kind','purpose','review_id','origin_evidence_sha256','nonce'}:
                raise ValueError()
            if (content['kind'] != 'TEST_KEY_POSSESSION_ONLY' or content['purpose'] != p or
                content['review_id'] != plan['review_id'] or
                content['origin_evidence_sha256'] != plan['origin_evidence_sha256'] or
                re.fullmatch('[0-9a-f]{64}',content['nonce']) is None): raise ValueError()
            key.verify(b64(v['signature_der_b64']), challenge, ec.ECDSA(hashes.SHA256()))
            pins.add(v['public_sha256'])
            nonces.add(content['nonce'])
        if len(pins) != 3 or len(nonces) != 3: raise ValueError()
    except Exception:
        raise ValueError('pinned TEST key possession evidence unconfirmed') from None
    return dict(kind='PINNED_TEST_KEY_POSSESSION_VERIFIED_ONLY',
        public_pins={p:v['public_sha256'] for p,v in observed.items()},
        signed_DB_authority_verified=False, runtime_registered=False,
        whole_erasure_verified=False)
