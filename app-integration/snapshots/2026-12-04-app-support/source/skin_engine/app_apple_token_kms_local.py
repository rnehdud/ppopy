"""Explicit KMS port for the local token path; no clients, keys or grants created.

Only a separately admitted caller can supply a key ARN and a no-retry SDK port.
This is not operational authorization. EncryptionContext contains a binding hash,
never a provider subject, app bearer or token. No ambient client/key discovery.
"""
import hashlib
import re
from copy import deepcopy

from .app_apple_login_token_local import _policy,require_token_context


class _ProviderTokenCipher:
    """Shared KMS wire operations; subclasses supply admission and policy."""
    def _policy(self):raise NotImplementedError
    def _require_request(self):raise NotImplementedError

    def _initialize(self, client, *, key_arn, authorize):
        self.transport = deepcopy(self._policy()['kms_transport'])
        if (not callable(authorize)
                or type(key_arn) is not str or not re.fullmatch(
                    re.escape('arn:aws:kms:'+self.transport['region']+':'+self.transport['account_id']+':key/')
                    +r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", key_arn)):
            raise ValueError("explicit local key/authority/SDK port required")
        self.client, self.key_arn, self.authorize = client, key_arn, authorize
        self.key_ref = "kms-provider-token-v1:" + key_arn
        self._gate()

    def _gate(self):
        if self._policy()['kms_transport'] != self.transport:
            raise PermissionError('KMS purpose/transport contract changed')
        meta = self.client.meta
        c = meta.config
        if (meta.region_name != self.transport['region']
                or meta.endpoint_url != self.transport['endpoint_url']
                or type(c.retries.get("total_max_attempts")) is not int
                or c.retries.get("total_max_attempts") != self.transport['maximum_attempts']
                or c.connect_timeout != self.transport['timeout_seconds']
                or c.read_timeout != self.transport['timeout_seconds'] or c.proxies != {}):
            raise PermissionError("fixed no-retry Seoul KMS transport required")

    def _authority(self, action, aad):
        self._require_request()
        self._gate()
        if type(aad) is not bytes or not 1 <= len(aad) <= self.transport['maximum_associated_data_bytes']:
            raise ValueError("bounded original credential binding required")
        try:
            allowed = self.authorize(action, self.key_arn, aad) is True
        except Exception:
            allowed = False
        self._gate()
        if not allowed:
            raise PermissionError("original token purpose authority unavailable")

    def _context(self, aad):
        return {**self.transport['encryption_context'],
                "binding_sha256": hashlib.sha256(aad).hexdigest()}

    def encrypt(self, plaintext, associated_data):
        self._authority("kms:Encrypt", associated_data)
        if type(plaintext) is not bytes or not 16 <= len(plaintext) <= self._policy()["maximum_token_bytes"]:
            raise ValueError("bounded token bytes required")
        try:
            result = self.client.encrypt(KeyId=self.key_arn, Plaintext=plaintext,
                EncryptionAlgorithm="SYMMETRIC_DEFAULT", EncryptionContext=self._context(associated_data))
            encrypted = result["CiphertextBlob"]
            if (result["KeyId"] != self.key_arn or result["EncryptionAlgorithm"] != "SYMMETRIC_DEFAULT"
                    or type(encrypted) is not bytes or not 29 <= len(encrypted) <= 6144):
                raise ValueError()
        except Exception:
            raise RuntimeError("token encryption unconfirmed; no automatic retry") from None
        self._authority("kms:Encrypt", associated_data)
        return encrypted

    def decrypt(self, ciphertext, associated_data, *, key_ref):
        if key_ref != self.key_ref:
            raise ValueError("exact provider-token key reference required")
        self._authority("kms:Decrypt", associated_data)
        if type(ciphertext) is not bytes or not 29 <= len(ciphertext) <= 6144:
            raise ValueError("bounded KMS ciphertext required")
        try:
            result = self.client.decrypt(KeyId=self.key_arn, CiphertextBlob=ciphertext,
                EncryptionAlgorithm="SYMMETRIC_DEFAULT", EncryptionContext=self._context(associated_data))
            plain = result["Plaintext"]
            if (result["KeyId"] != self.key_arn or result["EncryptionAlgorithm"] != "SYMMETRIC_DEFAULT"
                    or type(plain) is not bytes or not 16 <= len(plain) <= self._policy()["maximum_token_bytes"]):
                raise ValueError()
        except Exception:
            raise RuntimeError("token decryption unconfirmed; no automatic retry") from None
        self._authority("kms:Decrypt", associated_data)
        return plain


class KmsAppleTokenCipherLocal(_ProviderTokenCipher):
    """Existing exact TEST context/policy, independent of public admission."""
    def __init__(self, client, *, key_arn, authorize, deployment_context):
        self._request_context=require_token_context(deployment_context)
        self._initialize(client,key_arn=key_arn,authorize=authorize)

    def _policy(self):return _policy()

    def _require_request(self):
        if self._request_context is not None:require_token_context(self._request_context,active=True)
