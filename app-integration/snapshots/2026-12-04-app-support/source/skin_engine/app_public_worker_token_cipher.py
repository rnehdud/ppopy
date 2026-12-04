"""Decrypt-only authority for one ACKed original closed-account reservation."""
import hashlib
import json
from .app_apple_token_kms_local import _ProviderTokenCipher
from .app_public_reserved_provider_token import PublicReservedProviderToken
from .app_public_token_cipher import _binding,_identity,_policy
from .app_public_worker_sdk import PublicWorkerSDKClients


class PublicReservedTokenCipher(_ProviderTokenCipher):
    def __init__(self,*,reservation,clients):
        if (type(reservation) is not PublicReservedProviderToken or type(clients) is not PublicWorkerSDKClients
                or clients._operation is not reservation._operation):
            raise TypeError('original reserved worker credential and SDK factory required')
        reservation.check();binding=_binding()
        self._reservation=reservation;self._binding=_identity([binding,_policy()])
        self._aad=json.dumps([_policy()['cipher_purposes'][reservation._provider],reservation._provider,
            reservation._original['client_id'],reservation._original['provider_subject_ref'],reservation._token],
            separators=(',',':')).encode()
        self._initialize(clients('kms'),key_arn=binding['token_key_arn'],authorize=self._authorize)

    def __repr__(self):return '<PublicReservedTokenCipher redacted>'
    def _policy(self):return _policy()
    def _require_request(self):
        self._reservation.check()
        if _identity([_binding(),_policy()])!=self._binding:raise PermissionError('original public token binding changed')

    def _authorize(self,action,key,aad):
        self._require_request()
        r=self._reservation
        return (action=='kms:Decrypt' and key==self.key_arn and aad==self._aad and r._decryption_started
                and r._original['key_ref']==self.key_ref and r._original['client_id']==_binding()['client_ids'][r._provider])

    def encrypt(self,*args,**kwargs):raise PermissionError('internal revocation cannot encrypt credentials')

    def decrypt_reserved(self):
        self._require_request();r=self._reservation;r._once('_decryption_started')
        r._operation._count_sdk('kms','decrypt')
        try:
            plain=super().decrypt(bytes.fromhex(r._original['ciphertext']),self._aad,key_ref=r._original['key_ref'])
        except Exception:
            r._operation._quarantine()
            raise RuntimeError('reserved credential decryption unconfirmed; stopped') from None
        object.__setattr__(r,'_plaintext_sha256',hashlib.sha256(plain).hexdigest())
        return plain

    def decrypt(self,*args,**kwargs):raise PermissionError('only original reserved ciphertext can be decrypted')
