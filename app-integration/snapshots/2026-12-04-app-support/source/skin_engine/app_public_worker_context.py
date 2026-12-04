"""Separate internal worker authority from fixed events and verified package.

Auth/public intake pauses and research state never authorize or block this
service-deletion purpose. No HTTP event, client account/reference, member
capability or TEST context is accepted. Default deployment binding is null.
"""
from collections.abc import Mapping
from contextlib import contextmanager
import hashlib
import json
import math
import re
import time

from .app_public_source_manifest import VerifiedPublicSourceManifest
from .config_loader import load

_ISSUER=object()
_SDK={'rds-data':{'begin_transaction','execute_statement','commit_transaction','rollback_transaction'},
      'kms':{'decrypt'},'secretsmanager':{'get_secret_value'}}


def _json(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def worker_policy():
    p=load('app_public_worker_admission_review')
    expected=dict(version='1.0.0-public-internal-worker-20261020',scope='separate_public_service_worker_not_HTTP_member_or_TEST',
        jobs={'provider_revoke':dict(source='public_app_provider_token_revoke_v1',contract='1.0.0-public-worker-wakeup-20261020'),
              'hourly_expiry':dict(source='public_app_hourly_expiry_v1',contract='1.0.0-public-hourly-expiry-20261020'),
              'daily_retention':dict(source='public_app_daily_retention_v1',contract='1.0.0-public-daily-retention-20261020'),
              'closure_cleanup':dict(source='public_app_closure_cleanup_v1',contract='1.0.0-public-closure-cleanup-20261021')},
        maximum_duration_seconds=180,maximum_SDK_calls=200,automatic_retry=False,HTTP_events_accepted=False,
        test_contexts_accepted=False,admission_creates_credentials_or_calls_SDK=False,research_export_allowed=False,
        whole_erasure_receipt=False,database_lock_timeout_ms=2000,database_statement_timeout_ms=10000,
        database_resume_retry=dict(max_attempts=6,delay_seconds=20,
            retryable_error_code='DatabaseResumingException',existing_transaction_or_commit_retry=False))
    if p!=expected or _json(p)!=_json(expected):raise PermissionError('exact bounded public worker contract required')
    return p


def _verified(environment,invoked):
    p=worker_policy();binding=load('app_public_runtime_review').get('internal_worker')
    fields={'function_arn','source_manifest_sha256','database_origin_sha256','credential_policy_sha256','go_receipt_sha256'}
    if (type(binding) is not dict or set(binding)!=fields
            or type(binding['function_arn']) is not str
            or re.fullmatch(r'arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-[a-z0-9-]{1,44}',binding['function_arn']) is None
            or any(type(binding[k]) is not str or re.fullmatch(r'[a-f0-9]{64}',binding[k]) is None for k in fields-{'function_arn'})
            or not isinstance(environment,Mapping)):
        raise PermissionError('independently reviewed public worker deployment required')
    version=environment.get('AWS_LAMBDA_FUNCTION_VERSION')
    if type(version) is not str or re.fullmatch('[1-9][0-9]*',version) is None or invoked!=binding['function_arn']+':'+version:
        raise PermissionError('original immutable worker invocation version required')
    expected={'SKINANALYSIS_ENVIRONMENT':'production','AWS_REGION':'ap-northeast-2',
        'APP_PUBLIC_WORKER_ENABLED':'true','APP_AUTH_TEST_ENABLED':'false','LOG_PAYLOADS_ALLOWED':'false',
        'APP_PUBLIC_WORKER_SOURCE_MANIFEST_SHA256':binding['source_manifest_sha256'],
        'APP_PUBLIC_WORKER_DATABASE_ORIGIN_SHA256':binding['database_origin_sha256'],
        'APP_PUBLIC_WORKER_CREDENTIAL_POLICY_SHA256':binding['credential_policy_sha256'],
        'APP_PUBLIC_WORKER_GO_RECEIPT_SHA256':binding['go_receipt_sha256']}
    if any(environment.get(k)!=v for k,v in expected.items()):raise PermissionError('original worker environment binding required')
    return p,binding,hashlib.sha256(_json([p,binding,version]).encode()).hexdigest()


class PublicInternalWorkerOperation:
    __slots__=('_environment','_invoked','_operation','_identity','_clock','_started','_deadline','_active','_uncertain','_calls')
    def __init__(self,*,environment,invoked,operation,verified_source,clock,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('worker operation must be issued by internal event admission')
        p,binding,identity=_verified(environment,invoked)
        if (type(verified_source) is not VerifiedPublicSourceManifest or verified_source.sha256!=binding['source_manifest_sha256']
                or operation not in p['jobs'] or not callable(clock)):
            raise PermissionError('independently verified worker package and fixed job required')
        started=clock()
        if type(started) not in (int,float) or not math.isfinite(started) or started<0:
            raise ValueError('finite original monotonic worker clock required')
        for k,v in dict(_environment=environment,_invoked=invoked,_operation=operation,_identity=identity,
                        _clock=clock,_started=started,_deadline=started+p['maximum_duration_seconds'],_active=True,_uncertain=False,_calls=0).items():
            object.__setattr__(self,k,v)

    def __setattr__(self,*_):raise AttributeError('internal worker operation is immutable')
    def __repr__(self):return '<PublicInternalWorkerOperation redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('worker authority serialization prohibited')

    @property
    def sdk_calls(self):return self._calls

    def check(self):
        if not self._active or self._uncertain:raise PermissionError('internal worker ended or outcome uncertain')
        now=self._clock()
        if (type(now) not in (int,float) or not math.isfinite(now) or not self._started<=now<self._deadline
                or _verified(self._environment,self._invoked)[2]!=self._identity):
            raise PermissionError('original worker binding or bounded lifetime ended')
        return True

    def _count_sdk(self,service,name):
        # Trusted adapters check live authority before normal work. An original
        # known transaction may roll back through its frozen binding after a
        # local deadline/config denial. Unknown outcomes forbid ALL roles.
        if (not self._active or self._uncertain or service not in _SDK or name not in _SDK[service]
                or self._operation not in ('provider_revoke','closure_cleanup') and service!='rds-data'
                or self._calls>=worker_policy()['maximum_SDK_calls']):
            raise PermissionError('worker SDK budget or service boundary ended')
        object.__setattr__(self,'_calls',self._calls+1)

    def _quarantine(self):object.__setattr__(self,'_uncertain',True)


@contextmanager
def public_worker_operation(*,event,environment,invoked_function_arn,verified_source,clock=time.monotonic):
    p=worker_policy()
    job=next((name for name,value in p['jobs'].items() if type(event) is dict and event==value and _json(event)==_json(value)),None)
    if job is None:raise PermissionError('fixed internal event only; HTTP/member fields are not accepted')
    operation=PublicInternalWorkerOperation(environment=environment,invoked=invoked_function_arn,operation=job,
        verified_source=verified_source,clock=clock,_issuer=_ISSUER)
    try:yield operation
    finally:object.__setattr__(operation,'_active',False)
