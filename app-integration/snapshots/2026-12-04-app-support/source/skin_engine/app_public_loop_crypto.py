"""Public service-loop envelope crypto; no TEST attestation translation.

Shares the existing AES-GCM/data-key wire algorithm. Its header, key reference,
KMS context and contract digest are separate. A trusted record store must supply
fresh account/consent/expiry/AAD authorization. There is no default authorizer.
"""
from copy import deepcopy
import hashlib
import re
import secrets

from .miray_closed_loop_kms_test import _LoopEnvelopeCipher,_json
from .app_public_dispatch import PublicRequestOperation
from .config_loader import load


def _policy():
    p=load('app_public_loop_crypto_review')
    expected=dict(version='1.0.0-public-loop-envelope-20261020',scope='public_service_loop_envelope_not_research',
        key_id=p.get('key_id'),region='ap-northeast-2',encryption_algorithm='SYMMETRIC_DEFAULT',
        key_ref_prefix='poppy-public-loop-envelope-v1:',header_magic='PLK1',
        data_key_bytes=32,nonce_bytes=12,authentication_tag_bytes=16,max_wrapped_key_bytes=6144,
        max_plaintext_ceiling_bytes=2097152,max_associated_data_bytes=4096,
        encryption_context=dict(project='SkinAnalysis',purpose='public-miray-closed-loop-envelope-v1',environment='production'),
        plaintext_scopes=dict(loop_event=['miray_closed_loop','max_envelope_bytes'],
            routine_result=['app_routine_result','max_plaintext_bytes'],admission=['miray_closed_loop_admission','max_plaintext_bytes'],
            next_decision=['miray_closed_loop_next_review','max_plaintext_bytes'],next_intake=['miray_closed_loop_intake_review','max_plaintext_bytes'],
            entry_intake=['miray_closed_loop_entry_intake_review','max_plaintext_bytes'],terminal_fresh=['miray_closed_loop_terminal_fresh_review','max_plaintext_bytes'],
            frequency_correction=['miray_closed_loop_frequency_review','max_plaintext_bytes']))
    if (p!=expected or _json(p)!=_json(expected) or type(p['key_id']) is not str
            or not re.fullmatch(r'arn:aws:kms:ap-northeast-2:000000000000:key/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',p['key_id'])):
        raise PermissionError('reviewed public service-loop key and wire contract required')
    bounds={scope:load(name)[field] for scope,(name,field) in p['plaintext_scopes'].items()}
    if any(type(n) is not int or not 1<=n<=p['max_plaintext_ceiling_bytes'] for n in bounds.values()):
        raise ValueError('bounded original loop plaintext contracts required')
    return p,bounds


class PublicLoopEnvelopeCipher(_LoopEnvelopeCipher):
    def __init__(self,client,*,operation,scope,authorize,random_bytes=secrets.token_bytes,local_authorize=None):
        if (type(operation) is not PublicRequestOperation or operation._operation not in ('member_read','member_intake')
                or not callable(authorize) or not callable(random_bytes)):
            raise TypeError('original public loop request and explicit record authorization required')
        operation.check();p,bounds=_policy()
        if scope not in bounds:raise PermissionError('reviewed loop record scope required')
        meta=client.meta
        if (meta.region_name!='ap-northeast-2' or meta.endpoint_url!='https://kms.ap-northeast-2.amazonaws.com'
                or meta.config.retries.get('total_max_attempts')!=1 or meta.config.connect_timeout!=3
                or meta.config.read_timeout!=3 or meta.config.proxies!={}):
            raise PermissionError('single-attempt public KMS transport required')
        if not callable(getattr(client,'encrypt',None)) or not callable(getattr(client,'decrypt',None)):
            raise TypeError('explicit KMS encrypt/decrypt client required')
        self._operation=operation;self._uncertain=False
        self._policy_snapshot=_json([p,bounds])
        self.config=deepcopy(p);self.client=client;self.scope=scope
        self.authorize=authorize;self._original_authorize=authorize;self._original_scope=scope;self.random_bytes=random_bytes
        if local_authorize is not None:
            # Capability is issued only by the held original record transaction.
            from .miray_closed_loop_envelope_store_test import _LocalCryptoAuthority
            if (type(local_authorize) is not _LocalCryptoAuthority or local_authorize.fresh is not authorize
                    or getattr(local_authorize.transaction.store,'_operation',None) is not operation
                    or not local_authorize.transaction.open):
                raise TypeError('same transaction CPU-step authority required')
        self._local_authorize=local_authorize;self._original_local_authorize=local_authorize
        self.contract_digest=hashlib.sha256(self._policy_snapshot).hexdigest()
        self.max_plaintext_bytes=bounds[scope]
        self.key_ref=p['key_ref_prefix']+p['key_id']
        self._initialize_algorithm();self._gate()

    def __repr__(self):return '<PublicLoopEnvelopeCipher redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('loop crypto serialization prohibited')

    def _gate(self):
        if self._uncertain:raise PermissionError('loop crypto stopped after unconfirmed result')
        self._operation.check()
        p,bounds=_policy()
        if (self.authorize is not self._original_authorize or self.scope!=self._original_scope
                or self._local_authorize is not self._original_local_authorize
                or self.magic!=p['header_magic'].encode('ascii')
                or self.max_ciphertext_bytes!=bounds[self.scope]+len(self.magic)+2+p['max_wrapped_key_bytes']+p['nonce_bytes']+p['authentication_tag_bytes']
                or _json([p,bounds])!=self._policy_snapshot or _json(self.config)!=_json(p)
                or self.key_ref!=p['key_ref_prefix']+p['key_id']
                or self.max_plaintext_bytes!=bounds.get(self.scope)
                or self.contract_digest!=hashlib.sha256(self._policy_snapshot).hexdigest()):
            raise PermissionError('original loop crypto contract changed')

    def _local_authority(self,aad):
        if self._local_authorize is None:return self._authority(aad)
        # No data crosses an I/O or release boundary in header parsing,
        # randomness or local AES. Fresh SQL authorization still precedes the
        # KMS request and the return of plaintext/ciphertext, without exception.
        return self._authorize_with(aad,self._local_authorize)

    def encrypt(self,*args,**kwargs):
        self._gate()
        if self._operation._operation!='member_intake':
            raise PermissionError('public loop read cannot encrypt')
        try:return super().encrypt(*args,**kwargs)
        except Exception:
            self._uncertain=True
            raise RuntimeError('public loop encryption unavailable') from None

    def decrypt(self,*args,**kwargs):
        self._gate()
        try:return super().decrypt(*args,**kwargs)
        except Exception:
            self._uncertain=True
            raise RuntimeError('public loop decryption unavailable') from None
