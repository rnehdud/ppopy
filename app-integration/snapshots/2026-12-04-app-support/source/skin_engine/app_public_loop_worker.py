"""Public full-engine worker; original request, record store and quota SQL only.

No route registration, SDK factory, deployment or research activation here.
Shared algorithms preserve original input, quota and deadlines on recovery.
"""
from copy import deepcopy
import hashlib

from .app_account_postgres import PostgresAccountRepository
from .app_authenticated_freemium import AuthenticatedFreemiumService
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_public_loop_database import PublicLoopRequestDatabase
from .app_public_loop_domain import PublicDomainLoopStore
from .miray_closed_loop_worker_test import _LoopRoutineWorker
from .miray_closed_loop import _json
from .config_loader import load


def _policy(domain):
    p=load('app_public_loop_worker_review')
    expected=dict(version='1.0.0-public-loop-worker-20261020',
        scope='public_service_loop_worker_not_TEST_or_research',
        input_schema_version='poppy-public-loop-worker-input-v1',legacy_input_schema_versions=[],
        catalog_encoding='zlib-base64',catalog_compression_level=9,
        result_schema_version='poppy-public-loop-worker-result-v1',purpose='poppy_public_loop_worker',
        max_input_bytes=2097152,max_result_bytes=65536,automatic_recompute=False,
        automatic_pending_refund=False,persistent_queue_enabled=False,
        completion_function='service.complete_app_public_loop_operation')
    if p!=expected or _json(p)!=_json(expected):
        raise PermissionError('reviewed public worker contract required')
    return p,_json([p,domain.digest,load('app_freemium'),load('consumer_api'),load('miray_closed_loop_portfolio')])


class PublicLoopRoutineWorker(_LoopRoutineWorker):
    def __init__(self,domain,freemium):
        if type(domain) is not PublicDomainLoopStore:
            raise TypeError('original public event domain required')
        domain._gate();self.domain=domain;self.freemium=freemium
        self._original_domain=domain;self._original_freemium=freemium
        p,snapshot=_policy(domain);self.config=deepcopy(p);self._snapshot=snapshot
        self.digest=hashlib.sha256(snapshot).hexdigest();self._gate()

    def _gate(self):
        if self.domain is not self._original_domain or self.freemium is not self._original_freemium:
            raise PermissionError('original public worker composition changed')
        self.domain._gate();f=self.freemium;db=self.domain.records._database
        if (type(db) is not PublicLoopRequestDatabase or not callable(self.domain.records.request_authority)
                or type(f) is not AuthenticatedFreemiumService
                or type(f.accounts) is not PostgresAccountRepository
                or type(f.quotas) is not PostgresFreemiumQuotaRepository
                or f.accounts.execute!=db.execute or f.quotas.execute!=db.execute
                or f.accounts.begin!=db.reserve_begin or f.quotas.begin!=db.reserve_begin
                or f.accounts.commit!=db.commit or f.quotas.commit!=db.commit
                or f.accounts.rollback!=db.rollback or f.quotas.rollback!=db.rollback):
            raise PermissionError('same original public quota transaction ports required')
        p,snapshot=_policy(self.domain)
        if snapshot!=self._snapshot or _json(self.config)!=_json(p) or self.digest!=hashlib.sha256(snapshot).hexdigest():
            raise PermissionError('public worker contract changed')

    def _completion_function(self):
        self._gate();return self.config['completion_function']

    def _completion_notices(self):
        self._gate()
        return load('beta_privacy')['notices'],load('app_history_consent')['notice']['version']

    def _guarded_reservation_available(self):
        self._gate()
        return type(getattr(self.domain.records.execute,'__self__',None)) is PublicLoopRequestDatabase
