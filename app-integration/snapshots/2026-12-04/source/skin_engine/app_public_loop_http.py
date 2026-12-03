"""Public state/review/frequency routes over original request-owned SQL/crypto.

No TEST context translation, fallback route or runtime activation. The lazy
factory receives exact public operation capabilities from public dispatch.
"""
from copy import deepcopy
from contextlib import contextmanager
import hashlib

from .app_account_postgres import PostgresAccountRepository
from .app_authenticated_freemium import AuthenticatedFreemiumService
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_loop_database import PublicLoopRequestDatabase
from .app_public_loop_domain import PublicDomainLoopStore
from .app_public_loop_store import PublicLoopEnvelopeRecordStore
from .app_public_loop_worker import PublicLoopRoutineWorker
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresSensitiveConsentVerifier
from .miray_closed_loop import _json
from .miray_closed_loop_envelope_store_test import LockBoundLoopBearerVerifier
from .miray_closed_loop_worker_http_test import _LoopWorkerHttpRoute,HeldLoopEngineReview
from .miray_closed_loop_state_http_test import _LoopStateHttpRoute
from .miray_closed_loop_frequency_test import _LoopFrequencyHttpRoute
from .config_loader import load
from tools.consumer_engine_review import verify_review


def _policy(part):
    common=dict(version=f'1.0.0-public-loop-{part}-http-20261020',
        scope=f'public_service_loop_{part}_http_not_TEST_or_research',purpose=f'poppy_public_loop_{part}_http',
        automatic_retry=False,automatic_poll=False)
    contracts=dict(
        worker=dict(routes=dict(read=dict(method='GET',path='/api/v1/app/loop/review'),
            submit=dict(method='POST',path='/api/v1/app/loop/review')),max_request_bytes=65536,
            max_response_bytes=262144,max_target_events=160,max_quota_rows=160,registration_confirms_actual_use=False),
        state=dict(routes=dict(read=dict(method='GET',path='/api/v1/app/loop/state'),
            registration=dict(method='POST',path='/api/v1/app/loop/state/registration'),
            actual=dict(method='POST',path='/api/v1/app/loop/state/actual'),
            followup=dict(method='POST',path='/api/v1/app/loop/state/followup')),
            max_request_bytes=65536,max_response_bytes=262144,registration_confirms_actual_use=False,
            portfolio_edit_confirms_actual_use=False,product_confirmation_modes=['newly_started','current_use'],
            current_use_action_type='current_use_confirmed'),
        frequency=dict(routes=dict(read=dict(method='GET',path='/api/v1/app/loop/frequency'),
            confirm=dict(method='POST',path='/api/v1/app/loop/frequency')),max_request_bytes=8192,
            max_response_bytes=65536,automatic_correction=False,correction_confirms_new_actual_use=False,
            metadata_table='care_sensitive.app_public_loop_frequency_correction',
            correction_function='service.apply_app_public_loop_frequency_correction'))
    p=load('app_public_loop_'+part+'_http_review');expected={**common,**contracts[part]}
    if p!=expected or _json(p)!=_json(expected):raise PermissionError('reviewed exact public loop HTTP contract required')
    return p


def _digest(value):return hashlib.sha256(_json(value)).hexdigest()


class PublicLoopWorkerHttpRoute(_LoopWorkerHttpRoute):
    def __init__(self,worker,*,verify_session,verify_sensitive_consent,review):
        if type(worker) is not PublicLoopRoutineWorker or type(review) is not HeldLoopEngineReview:
            raise TypeError('original public worker and immutable engine review required')
        self.worker=worker;self._original_worker=worker
        self.verify_session=verify_session;self.verify_sensitive_consent=verify_sensitive_consent
        self._verifiers=(verify_session,verify_sensitive_consent)
        self._held_review=self._original_review=review
        self.config=deepcopy(_policy('worker'));self.digest=self._digest();self._gate()
        r=self.review;verify_review(r['manifest'],r['catalog'],expected_digest=r['expected_manifest_digest'])

    def _digest(self):
        return _digest([_policy('worker'),self.worker.digest,load('miray_closed_loop_intake_review'),
            load('miray_closed_loop_intake_decision_review')])

    def _gate(self):
        if self.worker is not self._original_worker or (self.verify_session,self.verify_sensitive_consent)!=self._verifiers:
            raise PermissionError('original public HTTP composition changed')
        self.worker._gate();self._require_review();db=self.worker.domain.records._database
        verifier=getattr(self.verify_session,'__self__',None)
        sensitive=getattr(self.verify_sensitive_consent,'__self__',None)
        if (type(verifier) is not LockBoundLoopBearerVerifier or self.verify_session!=verifier.verify_for_member_login
                or verifier.execute!=db.verify_execute or type(sensitive) is not PostgresSensitiveConsentVerifier
                or self.verify_sensitive_consent!=sensitive.verify or type(sensitive.accounts) is not PostgresAccountRepository
                or sensitive.accounts.execute!=db.verify_execute or _json(self.config)!=_json(_policy('worker'))
                or self.digest!=self._digest()):
            raise PermissionError('same original public request verifiers required')

    def _request_worker(self,guard):
        if not callable(guard):raise TypeError('original fresh bearer guard required')
        self._gate();original=self.worker.domain.records
        def authority():
            self._gate()
            if original.request_authority() is not True:raise PermissionError('original public request ended')
            return guard()
        return bind_public_review_authority(self.worker,self.verify_session.__self__,authority)

    def _guarded_reservation_available(self):
        self._gate();return type(self.worker.domain.records._database) is PublicLoopRequestDatabase


class PublicLoopStateHttpRoute(_LoopStateHttpRoute):
    def __init__(self,worker_http):
        if type(worker_http) is not PublicLoopWorkerHttpRoute:raise TypeError('original public review HTTP required')
        self.http=self._original_http=worker_http;self.config=deepcopy(_policy('state'))
        self.ui=deepcopy(load('miray_closed_loop_ui'));self.digest=self._digest();self._gate()

    def _digest(self):
        return _digest([_policy('state'),self.http.digest,load('miray_closed_loop_ui'),
            load('miray_skin_state'),load('miray_closed_loop_instances')])

    def _gate(self):
        if self.http is not self._original_http:raise PermissionError('original public state HTTP changed')
        self.http._gate()
        if (_json(self.config)!=_json(_policy('state')) or self.digest!=self._digest()
                or _json(self.ui)!=_json(load('miray_closed_loop_ui'))):
            raise PermissionError('public state HTTP contract changed')


class PublicLoopFrequencyHttpRoute(_LoopFrequencyHttpRoute):
    def __init__(self,state):
        if type(state) is not PublicLoopStateHttpRoute:raise TypeError('original public state HTTP required')
        self.state=self._original_state=state;self.config=deepcopy(_policy('frequency'))
        self.projection=deepcopy(load('miray_closed_loop_frequency_review'));self.digest=self._digest();self._gate()

    def _digest(self):return _digest([_policy('frequency'),self.state.digest,load('miray_closed_loop_frequency_review')])

    def _gate(self):
        if self.state is not self._original_state:raise PermissionError('original public frequency HTTP changed')
        self.state._gate()
        if (_json(self.config)!=_json(_policy('frequency')) or self.digest!=self._digest()
                or _json(self.projection)!=_json(load('miray_closed_loop_frequency_review'))):
            raise PermissionError('public frequency HTTP contract changed')

    def _metadata_table(self):self._gate();return self.config['metadata_table']

    def _correction_function(self):self._gate();return self.config['correction_function']


def bind_public_review_authority(worker,verifier,authority,*,transaction_scoped=False):
    original=worker.domain.records
    records=PublicLoopEnvelopeRecordStore(database=original._database,client_factory=original.client_factory,
        locked_session_verifier=verifier,
        request_authority=original.request_authority if transaction_scoped else authority,
        transaction_authority=authority if transaction_scoped else None)
    return PublicLoopRoutineWorker(PublicDomainLoopStore(records),worker.freemium)


@contextmanager
def public_worker_for_request(context,client_factory,operation,*,member_resolver_factory=None):
    if (type(operation) is not PublicRequestOperation or operation._context is not context
            or operation._operation not in ('member_read','member_intake')):
        raise TypeError('Original public member operation required')
    operation.check()
    client=client_factory('rds-data');operation.check()
    ports={name:PublicRequestDataApi(client,operation=operation,purpose=purpose) for name,purpose in
        dict(auth='account',reader='loop_read',writer='loop_write',reserver='loop_reserve').items()}
    db=PublicLoopRequestDatabase(operation=operation,**ports,dispose=lambda:None)
    try:
        resolver=None if member_resolver_factory is None else member_resolver_factory(db.verify_execute)
        verifier=LockBoundLoopBearerVerifier(db.verify_execute,member_session_resolver=resolver)
        accounts=PostgresAccountRepository(db.execute,db.reserve_begin,db.commit,db.rollback)
        quotas=PostgresFreemiumQuotaRepository(db.execute,db.reserve_begin,db.commit,db.rollback)
        sensitive=PostgresSensitiveConsentVerifier(PostgresAccountRepository(db.verify_execute,
            db.reserve_begin,db.commit,db.rollback))
        records=PublicLoopEnvelopeRecordStore(database=db,client_factory=client_factory,
            locked_session_verifier=verifier,request_authority=db._live)
        worker=PublicLoopRoutineWorker(PublicDomainLoopStore(records),AuthenticatedFreemiumService(accounts,quotas))
        yield worker,verifier,sensitive
    finally:db.close()

def compose_public_loop_routes(*,context,client_factory,catalog,manifest,expected_manifest_digest):
    require_public_runtime_context(context,'member_read')
    if not callable(client_factory):raise TypeError('trusted lazy public SDK factory required')
    review=HeldLoopEngineReview(catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest)
    verify_review(manifest,catalog,expected_digest=expected_manifest_digest)
    contracts={part:deepcopy(_policy(part)) for part in ('worker','state','frequency')}
    def handler(part):
        def handle(event,operation):
            if (type(operation) is not PublicRequestOperation or operation._context is not context
                    or operation._operation not in ('member_read','member_intake')):
                raise TypeError('same original public loop operation required')
            operation.check()
            if any(_json(c)!=_json(_policy(k)) for k,c in contracts.items()):
                raise PermissionError('original public loop routes changed')
            with public_worker_for_request(context,client_factory,operation) as (worker,verifier,sensitive):
                http=PublicLoopWorkerHttpRoute(worker,verify_session=verifier.verify_for_member_login,
                    verify_sensitive_consent=sensitive.verify,review=review)
                state=PublicLoopStateHttpRoute(http)
                route=http if part=='worker' else state if part=='state' else PublicLoopFrequencyHttpRoute(state)
                return route.handle(event)

        return handle
    result={}
    for part,c in contracts.items():
        handle=handler(part)
        for route in c['routes'].values():
            key=(route['method'],route['path'])
            if key in result:raise ValueError('unique exact public loop routes required')
            result[key]=handle
    if len(result)!=8:raise ValueError('complete public loop route set required')
    return result
