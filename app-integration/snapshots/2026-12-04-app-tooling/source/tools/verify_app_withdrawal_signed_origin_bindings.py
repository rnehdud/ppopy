"""Verify pinned historical TEST origin attestations, never a runtime lease."""
import base64
import hashlib
import re
from datetime import datetime
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from .app_withdrawal_reader_context_capture import SOURCE, TARGET, FN_SHA, ROLES, encoded
from .verify_app_withdrawal_trust_chain import object_bytes


def verify(raw, *, artifact_sha256, roots, source_identity_sha256):
    try:
        assert type(raw) is bytes and len(raw)<=16384 and hashlib.sha256(raw).hexdigest()==artifact_sha256
        signed=object_bytes(raw)
        assert set(signed)=={'source','restore'}
        observed={};pairs=set();nonces=set()
        def b64(value):
            assert type(value) is str
            decoded=base64.b64decode(value,validate=True)
            assert base64.b64encode(decoded).decode()==value
            return decoded
        for purpose,oid,cluster in [('source',16412,SOURCE),('restore',23685,TARGET)]:
            entry=signed[purpose];root=roots[purpose]
            assert set(entry)=={'payload_b64','signature_der_b64','public_x963_b64'}
            public=b64(entry['public_x963_b64'])
            assert len(public)==65 and public[0]==4 and hashlib.sha256(public).hexdigest()==root['public_sha256']
            payload=b64(entry['payload_b64']);v=object_bytes(payload)
            assert set(v)=={'kind','purpose','namespace','cluster_arn','origin','pair_sha256',
                           'function_sha256','key_ARN','key_version','public_sha256',
                           'isolated_public_sha256','nonce','issued_at'}
            assert v['kind']=='SIGNED_TEST_DATABASE_ORIGIN_BINDING_V1' and v['purpose']==purpose
            assert v['namespace']=='app_withdrawal_test_v1_origin_binding' and v['cluster_arn']==cluster
            assert v['function_sha256']==FN_SHA and v['key_ARN']==root['ARN'] and v['key_version']==root['VersionId']
            assert v['public_sha256']==root['public_sha256'] and v['isolated_public_sha256']==roots['isolated']['public_sha256']
            assert re.fullmatch('[0-9a-f]{64}',v['nonce']) and datetime.fromisoformat(v['issued_at']).utcoffset() is not None
            origin=v['origin'];assert set(origin)=={'cluster_identifier','database_oid','in_recovery','reader_role'}
            assert type(origin['database_oid']) is int and origin['database_oid']==oid
            assert origin['in_recovery'] is False and origin['reader_role']==ROLES[purpose]
            assert type(origin['cluster_identifier']) is str and re.fullmatch('[1-9][0-9]*',origin['cluster_identifier'])
            assert int(origin['cluster_identifier'])<2**64 and hashlib.sha256(origin['cluster_identifier'].encode()).hexdigest()==source_identity_sha256
            key=ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(),public)
            key.verify(b64(entry['signature_der_b64']),payload,ec.ECDSA(hashes.SHA256()))
            observed[purpose]=origin;pairs.add(v['pair_sha256']);nonces.add(v['nonce'])
        assert len(nonces)==2 and pairs=={hashlib.sha256(encoded(observed)).hexdigest()}
        assert len({roots[p]['public_sha256'] for p in ('source','restore','isolated')})==3
    except Exception:
        raise ValueError('pinned signed TEST database origin binding unconfirmed') from None
    return dict(kind='SIGNED_TEST_DATABASE_ORIGIN_SNAPSHOT_VERIFIED',signed_origin_pair_verified=True,
        live_runtime_authority=False,role_credentials_authenticated=False,runtime_registered=False,
        whole_erasure_verified=False)
