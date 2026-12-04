"""Closed TEST envelope crypto candidate, never registered by an HTTP runtime.

Only a fresh 32-byte per-record key reaches KMS Encrypt. Payload/AAD never
reach KMS; its non-secret context contains a domain-separated AAD digest.
Encrypt/Decrypt authority is a NEW held review, not the old Q3 Encrypt grant.
The server callback must recheck original account/consent/retention/record AAD.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .app_history_notice import history_notice_test_enabled
from .config_loader import load


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def contract_sha256():
    config = load('miray_closed_loop_crypto_test')
    bounds = {scope: load(name)[key] for scope, (name, key) in config['plaintext_scopes'].items()}
    return hashlib.sha256(_json([config, bounds])).hexdigest()


class _LoopEnvelopeCipher:
    """No key cache/old-format fallback/ambient key discovery/automatic retry."""
    def __init__(self, client, *, deployment_context, environment, scope, authorize,
                 random_bytes=secrets.token_bytes):
        self.config = deepcopy(load('miray_closed_loop_crypto_test'))
        if deployment_context != 'aws_test' or scope not in self.config['plaintext_scopes']:
            raise PermissionError('exact TEST crypto scope required')
        if not callable(authorize) or not callable(random_bytes):
            raise ValueError('trusted record authority and entropy required')
        if not callable(getattr(client, 'encrypt', None)) or not callable(getattr(client, 'decrypt', None)):
            raise ValueError('bounded KMS client required')
        self.client = client; self.environment = environment; self.scope = scope
        self.authorize = authorize; self.random_bytes = random_bytes
        self.contract_digest = contract_sha256()
        name, key = self.config['plaintext_scopes'][scope]
        self.max_plaintext_bytes = load(name)[key]
        self._initialize_algorithm()
        self._gate()

    def _initialize_algorithm(self):
        self.magic = self.config['header_magic'].encode('ascii')
        if (len(self.magic) != 4 or self.config['data_key_bytes'] != 32
                or self.config['nonce_bytes'] != 12 or self.config['authentication_tag_bytes'] != 16
                or not 1 <= self.config['max_wrapped_key_bytes'] <= 6144
                or type(self.max_plaintext_bytes) is not int or not 1 <= self.max_plaintext_bytes <= self.config['max_plaintext_ceiling_bytes']
                or self.config['encryption_algorithm'] != 'SYMMETRIC_DEFAULT'):
            raise ValueError('exact reviewed envelope algorithm and bounds required')
        self.max_ciphertext_bytes = (self.max_plaintext_bytes + len(self.magic) + 2 +
            self.config['max_wrapped_key_bytes'] + self.config['nonce_bytes'] + self.config['authentication_tag_bytes'])
        self.key_ref = self.config['key_ref_prefix'] + self.config['key_id']

    def _gate(self):
        c = self.config
        if (load('miray_closed_loop_crypto_test') != c or contract_sha256() != self.contract_digest
                or c['runtime_enabled'] is not False or c['runtime_registered'] is not False
                or c['automatic_retry'] is not False
                or any(self.environment.get(k) != v for k, v in c['required_environment'].items())
                or self.environment.get(c['contract_environment_variable']) != self.contract_digest
                or self.environment.get(c['key_ref_environment_variable']) != self.key_ref
                or not history_notice_test_enabled(self.environment)):
            raise PermissionError('exact TEST crypto/notice approval is unavailable')

    def _authority(self, aad):
        self._authorize_with(aad,self.authorize)

    def _authorize_with(self,aad,authorize):
        self._gate()
        if not isinstance(aad, bytes) or not 0 < len(aad) <= self.config['max_associated_data_bytes']:
            raise ValueError('bounded original server record AAD required')
        try: authorized = authorize(aad) is True
        except Exception: authorized = False
        self._gate()
        if not authorized:
            raise PermissionError('original record authority ended')

    def _local_authority(self,aad):
        # Legacy/TEST and arbitrary callers retain the original fresh check.
        # Only the public store can separately bind pure CPU-step checks.
        self._authority(aad)

    def _context(self, aad):
        digest = hashlib.sha256(_json([self.scope, self.contract_digest]) + b'\x00' + aad).hexdigest()
        return {**self.config['encryption_context'], 'contract_sha256': self.contract_digest,
                'record_binding_sha256': digest}

    def _aead_aad(self, header, aad):
        return _json([self.scope, self.contract_digest]) + b'\x00' + header + b'\x00' + aad

    def _bytes(self, size):
        result = self.random_bytes(size)
        if not isinstance(result, bytes) or len(result) != size:
            raise RuntimeError('fresh exact entropy required')
        return result

    def encrypt(self, plaintext, associated_data):
        self._local_authority(associated_data)
        if not isinstance(plaintext, bytes) or not 0 < len(plaintext) <= self.max_plaintext_bytes:
            raise ValueError('bounded protected plaintext required')
        key = self._bytes(self.config['data_key_bytes'])
        self._local_authority(associated_data)
        nonce = self._bytes(self.config['nonce_bytes'])
        self._authority(associated_data)
        try:
            response = self.client.encrypt(KeyId=self.config['key_id'], Plaintext=key,
                EncryptionAlgorithm=self.config['encryption_algorithm'], EncryptionContext=self._context(associated_data))
        except Exception:
            raise RuntimeError('loop envelope KMS encryption unavailable') from None
        # A response after authority ends cannot be stored or returned. The
        # already completed KMS invocation is not represented as cancelled.
        self._local_authority(associated_data)
        if (not isinstance(response, dict) or response.get('KeyId') != self.config['key_id']
                or response.get('EncryptionAlgorithm') != self.config['encryption_algorithm']):
            raise RuntimeError('exact KMS key response required')
        wrapped = response.get('CiphertextBlob')
        if not isinstance(wrapped, bytes) or not 0 < len(wrapped) <= self.config['max_wrapped_key_bytes']:
            raise RuntimeError('bounded wrapped key required')
        header = self.magic + len(wrapped).to_bytes(2, 'big') + wrapped + nonce
        encrypted = AESGCM(key).encrypt(nonce, plaintext, self._aead_aad(header, associated_data))
        self._authority(associated_data)
        result = header + encrypted
        if len(result) > self.max_ciphertext_bytes:
            raise RuntimeError('bounded envelope required')
        return result

    def decrypt(self, ciphertext, associated_data, *, key_ref):
        self._local_authority(associated_data)
        if key_ref != self.key_ref:
            raise ValueError('exact versioned envelope key reference required')
        if (not isinstance(ciphertext, bytes) or not 0 < len(ciphertext) <= self.max_ciphertext_bytes
                or ciphertext[:4] != self.magic or len(ciphertext) < 6):
            raise ValueError('exact bounded envelope required')
        size = int.from_bytes(ciphertext[4:6], 'big')
        offset = 6 + size; header_size = offset + self.config['nonce_bytes']
        encrypted = ciphertext[header_size:]
        if (not 0 < size <= self.config['max_wrapped_key_bytes']
                or not self.config['authentication_tag_bytes'] < len(encrypted)
                    <= self.max_plaintext_bytes + self.config['authentication_tag_bytes']):
            raise ValueError('envelope key/payload bounds invalid')
        wrapped = ciphertext[6:offset]; nonce = ciphertext[offset:header_size]
        header = ciphertext[:header_size]
        self._authority(associated_data)
        try:
            response = self.client.decrypt(KeyId=self.config['key_id'], CiphertextBlob=wrapped,
                EncryptionAlgorithm=self.config['encryption_algorithm'], EncryptionContext=self._context(associated_data))
        except Exception:
            raise RuntimeError('loop envelope KMS decryption unavailable') from None
        self._local_authority(associated_data)
        if (not isinstance(response, dict) or response.get('KeyId') != self.config['key_id']
                or response.get('EncryptionAlgorithm') != self.config['encryption_algorithm']):
            raise RuntimeError('exact KMS unwrap key response required')
        key = response.get('Plaintext')
        if not isinstance(key, bytes) or len(key) != self.config['data_key_bytes']:
            raise RuntimeError('exact unwrapped key required')
        plaintext = AESGCM(key).decrypt(nonce, encrypted, self._aead_aad(header, associated_data))
        self._authority(associated_data)
        if not 0 < len(plaintext) <= self.max_plaintext_bytes:
            raise RuntimeError('bounded authenticated plaintext required')
        return plaintext


class KmsLoopEnvelopeTestCipher(_LoopEnvelopeCipher):
    """Existing exact TEST admission for the shared envelope algorithm."""


def build_kms_loop_test_cipher(*, environment, scope, authorize, client_factory=None):
    """Fail closed before constructing an SDK client with missing attestations."""
    class ClosedClient:
        def encrypt(self, **_): raise AssertionError('preflight only')
        def decrypt(self, **_): raise AssertionError('preflight only')
    candidate = KmsLoopEnvelopeTestCipher(ClosedClient(), deployment_context='aws_test',
        environment=environment, scope=scope, authorize=authorize)
    if client_factory is None:
        import boto3
        from botocore.config import Config
        def client_factory(name, **kwargs):
            return boto3.client(name, **kwargs, config=Config(connect_timeout=5, read_timeout=15,
                retries={'max_attempts': 0}))
    candidate.client = client_factory('kms', region_name=candidate.config['region'])
    candidate._gate()
    return candidate
