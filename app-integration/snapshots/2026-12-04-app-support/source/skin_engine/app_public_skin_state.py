"""Public skin-state write with a request-owned, exact-key KMS encryptor.

No ambient client/key lookup or research export. This is service history under
its original consent/end-event contract; the checked-in public key stays null.
"""
import json
import re
from types import SimpleNamespace

from .app_account_access import AccountAccessService
from .app_account_postgres import PostgresAccountRepository
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresBearerSessionVerifier,PostgresSensitiveConsentVerifier
from .miray_skin_state import PostgresSkinStateRepository
from .miray_skin_state_kms import KmsSkinStateEncryptor
from .miray_skin_state_route import MiraySkinStateRoute
from .config_loader import load


def _policy():
    p=load('app_public_skin_state_encryption_review')
    expected=dict(version='1.0.0-public-skin-state-encryption-20261020',
        scope='request_bound_service_skin_state_encrypt_only_not_research',key_arn=p.get('key_arn'),
        maximum_plaintext_bytes=4096,maximum_ciphertext_bytes=8192,algorithm='SYMMETRIC_DEFAULT',
        context=dict(project='SkinAnalysis',purpose='public-miray-skin-state-v1',environment='production'))
    if (p!=expected or json.dumps(p,sort_keys=True)!=json.dumps(expected,sort_keys=True)
            or type(p['key_arn']) is not str
            or not re.fullmatch(r'arn:aws:kms:ap-northeast-2:000000000000:key/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',p['key_arn'])):
        raise PermissionError('reviewed exact public skin-state key required')
    return p


class PublicSkinStateEncryptor:
    def __init__(self,client,*,operation):
        if type(operation) is not PublicRequestOperation or operation._operation!='member_intake':
            raise TypeError('original public sensitive intake request required')
        operation.check();p=_policy()
        meta=client.meta
        if (meta.region_name!='ap-northeast-2' or meta.endpoint_url!='https://kms.ap-northeast-2.amazonaws.com'
                or meta.config.retries.get('total_max_attempts')!=1 or meta.config.connect_timeout!=3
                or meta.config.read_timeout!=3 or meta.config.proxies!={}):
            raise PermissionError('bounded single-attempt Seoul KMS client required')
        self._client,self._operation=client,operation
        self._snapshot=json.dumps(p,sort_keys=True);self._used=False;self._failed=False
        self._encryptor=KmsSkinStateEncryptor(SimpleNamespace(encrypt=self._send),key_id=p['key_arn'],
            max_plaintext_bytes=p['maximum_plaintext_bytes'],algorithm=p['algorithm'],encryption_context=p['context'])

    def __repr__(self):return '<PublicSkinStateEncryptor redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('sensitive encryptor serialization prohibited')

    def _check(self):
        if self._failed:raise PermissionError('skin-state encryption unavailable')
        self._operation.check()
        if json.dumps(_policy(),sort_keys=True)!=self._snapshot:
            raise PermissionError('original sensitive encryption binding changed')

    def _send(self,**kwargs):
        self._check()
        result=self._client.encrypt(**kwargs)
        self._check()
        if (type(result) is not dict or result.get('ResponseMetadata',{}).get('HTTPStatusCode')!=200
                or result.get('EncryptionAlgorithm')!='SYMMETRIC_DEFAULT'):
            raise RuntimeError('skin-state encryption acknowledgement unavailable')
        return result

    def __call__(self,plaintext):
        self._check()
        if self._used:raise PermissionError('original skin-state encryption already consumed')
        self._used=True
        try:
            result=self._encryptor(plaintext)
            self._check()
            if not 0<len(result[0])<=_policy()['maximum_ciphertext_bytes']:
                raise ValueError('bounded ciphertext required')
            return result
        except Exception:
            self._failed=True
            raise RuntimeError('skin-state encryption unavailable') from None


def _transactional_access(db,transaction):
    """Authorization rechecks share the held transaction, never open another."""
    def execute(sql,parameters=None,*,transaction_id=None,formatted=False):
        if transaction_id is not None and transaction_id is not transaction:
            raise PermissionError('same sensitive write transaction required')
        return db.execute(sql,parameters,transaction_id=transaction,formatted=formatted)
    def unavailable(*args,**kwargs):raise PermissionError('access reader cannot own transactions')
    return AccountAccessService(PostgresAccountRepository(execute,unavailable,unavailable,unavailable))


class PublicSkinStateRoute(MiraySkinStateRoute):
    def __init__(self,*,operation,**kwargs):
        if type(operation) is not PublicRequestOperation or operation._operation!='member_intake':
            raise TypeError('public skin-state intake operation required')
        self._operation=operation
        super().__init__(**kwargs)

    def _route_available(self,config):
        self._operation.check()
        return True


def compose_public_skin_state_route(*,context,client_factory):
    require_public_runtime_context(context,'member_read')
    if not callable(client_factory):raise TypeError('trusted lazy client factory required')
    route=load('miray_skin_state')['http']
    if route['method']!='POST' or route['path']!='/api/v1/app/skin-state':
        raise ValueError('exact public skin-state route required')
    def handle(event,operation):
        if (type(operation) is not PublicRequestOperation or operation._context is not context
                or operation._operation!='member_intake'):
            raise TypeError('same original public sensitive request required')
        operation.check()
        db=PublicRequestDataApi(client_factory('rds-data'),operation=operation,purpose='account')
        operation.check()
        encryptor=PublicSkinStateEncryptor(client_factory('kms'),operation=operation)
        accounts=PostgresAccountRepository(db.execute,db.begin,db.commit,db.rollback)
        verifier=PostgresBearerSessionVerifier(db.execute)
        sensitive=PostgresSensitiveConsentVerifier(accounts)
        def authorized():operation.check();return True
        repository=PostgresSkinStateRepository(db.execute,db.begin,db.commit,db.rollback,
            accounts=accounts,access=AccountAccessService(accounts),encrypt=encryptor,
            history_notice_version=load('app_history_consent')['notice']['version'],history_storage_authorized=authorized,
            access_in_transaction=lambda transaction:_transactional_access(db,transaction))
        return PublicSkinStateRoute(operation=operation,verify_session=verifier.verify_for_member_access,
            verify_sensitive_consent=sensitive.verify,repository=repository).handle(event)
    return {('POST','/api/v1/app/skin-state'):handle}
