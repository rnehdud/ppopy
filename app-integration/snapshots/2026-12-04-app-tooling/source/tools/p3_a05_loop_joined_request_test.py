"""Unregistered original TEST route composition with single-use DB lifetimes.

No default credentials, SDK construction, listener, deployment or native hook.
All four adapters are server-injected. The original verifier uses its own auth
binding, so its rechecks cannot inherit a loop transaction's limited role.
"""
from copy import deepcopy
import hashlib
import pickle
import re

from skin_engine.app_account_postgres import PostgresAccountRepository
from skin_engine.app_authenticated_freemium import AuthenticatedFreemiumService
from skin_engine.app_freemium_postgres import PostgresFreemiumQuotaRepository
from skin_engine.app_history_notice import history_notice_test_enabled
from skin_engine.app_routine_portfolio_route import _response
from skin_engine.app_server_verifiers import PostgresSensitiveConsentVerifier
from skin_engine.config_loader import load
from skin_engine.miray_closed_loop import _json
from skin_engine.miray_closed_loop_domain_test import TestDomainLoopStore
from skin_engine.miray_closed_loop_envelope_store_test import TestLoopEnvelopeRecordStore, LockBoundLoopBearerVerifier
from skin_engine.miray_closed_loop_frequency_test import TestLoopFrequencyHttpRoute
from skin_engine.miray_closed_loop_state_http_test import TestLoopStateHttpRoute
from skin_engine.miray_closed_loop_worker_http_test import HeldLoopEngineReview, TestLoopWorkerHttpRoute
from skin_engine.miray_closed_loop_worker_test import TestLoopRoutineWorker
from tools.consumer_engine_review import verify_review
from tools.p3_a05_app_auth_data_api import AppAuthDataApi


def contract_sha256():
    from skin_engine.miray_closed_loop_frequency_test import contract_sha256 as frequency_digest
    return hashlib.sha256(_json([load('miray_closed_loop_joined_request_test'),
        frequency_digest(),load('beta_privacy')])).hexdigest()


def required_original_contracts():
    from importlib import import_module
    names=('miray_closed_loop_envelope_store_test','miray_closed_loop_domain_test',
        'miray_closed_loop_worker_test','miray_closed_loop_worker_http_test',
        'miray_closed_loop_state_http_test','miray_closed_loop_frequency_test')
    result={name:import_module('skin_engine.'+name).contract_sha256()for name in names}
    from skin_engine.miray_closed_loop_kms_test import contract_sha256 as crypto_digest
    result['miray_closed_loop_crypto_test']=crypto_digest()
    return result


def _contract_config_names():
    """All transitive configuration inputs of the original digest functions."""
    names={
        'miray_closed_loop_joined_request_test','beta_privacy',
        'miray_closed_loop_frequency_test','miray_closed_loop_frequency_review',
        'miray_closed_loop_state_http_test','miray_closed_loop_ui','miray_skin_state','miray_closed_loop_instances',
        'miray_closed_loop_worker_http_test','miray_closed_loop_intake_review','miray_closed_loop_intake_decision_review',
        'miray_closed_loop_worker_test','app_freemium','consumer_api','miray_closed_loop_portfolio',
        'miray_closed_loop_domain_test','miray_closed_loop_terminal_promotion_review',
        'miray_closed_loop_envelope_store_test','miray_closed_loop_crypto_test',
        'app_sensitive_retention','app_history_consent',
    }
    names.add(load('miray_closed_loop_domain_test')['domain_policy'])
    names.update(load('miray_closed_loop_envelope_store_test')['binding_kind_config'].values())
    names.update(name for name,_ in load('miray_closed_loop_crypto_test')['plaintext_scopes'].values())
    return tuple(sorted(names))


def _configuration_bytes(names):
    # A process-local, type-preserving equality check; never persisted or
    # deserialized. Replacing bool with int or changing a nested value fails.
    # Original SHA256 contracts remain the deployment attestations.
    return pickle.dumps(tuple((name,load(name)) for name in names),protocol=5)


class RequestLoopDataApi:
    """Single-use, server-owned adapter set; explicit transaction ownership.

    Auth statements use one private READ COMMITTED, READ ONLY transaction per
    request. Each statement still queries current committed authority and uses
    clock_timestamp() for expiry; no authorization result is cached. The auth
    transaction never enters the loop/quota ownership map and ends on cleanup.
    No transaction or commit is replayed after an ambiguous acknowledgement.
    """
    def __init__(self, *, auth, reader, writer, reserver, dispose):
        adapters=dict(auth=auth,reader=reader,writer=writer,reserver=reserver)
        if (any(type(db)is not AppAuthDataApi for db in adapters.values())
                or len({id(db)for db in adapters.values()})!=4
                or len({db.secret_arn for db in adapters.values()})!=4
                or len({(db._cluster_arn,db._database)for db in adapters.values()})!=1
                or not callable(dispose)):
            raise ValueError('four distinct same-database non-owner TEST bindings required')
        self._adapters=adapters;self._dispose=dispose
        self._claimed=False;self._open=False;self._guard=None;self._mode=None
        self._transactions={};self._settled=set();self._count=0;self._auth_transaction=None

    def claim(self, *, mode, guard):
        if self._claimed or mode not in ('read','write') or not callable(guard):
            raise PermissionError('fresh request database ownership required')
        self._claimed=True;self._open=True;self._mode=mode;self._guard=guard

    def _live(self):
        if not self._open or self._guard()is not True:
            raise PermissionError('request database lifetime ended')

    def _live_authority(self):
        self._live()
        return True

    def verify_execute(self, *args, **kwargs):
        self._live()
        if kwargs.get('transaction_id')is not None:
            raise PermissionError('auth verification cannot borrow a loop transaction')
        if self._auth_transaction is None:
            tx=self._adapters['auth'].begin()
            if tx in self._transactions or tx in self._settled:
                self._adapters['auth'].rollback(tx)
                raise PermissionError('unique private authentication transaction required')
            self._auth_transaction=tx
        kwargs.pop('transaction_id',None)
        value=self._adapters['auth'].execute(*args,**kwargs,transaction_id=self._auth_transaction)
        self._live()
        return value

    def execute(self, sql, parameters=None, *, transaction_id=None, formatted=False):
        self._live()
        role='reserver' if transaction_id is None else self._transactions.get(transaction_id)
        if role is None:raise PermissionError('owned live transaction required')
        return self._adapters[role].execute(sql,parameters,transaction_id=transaction_id,formatted=formatted)

    def _begin(self, role):
        self._live();maximum=load('miray_closed_loop_joined_request_test')['max_request_transactions']
        if type(maximum)is not int or not 1<=maximum<=64 or self._count>=maximum:
            raise PermissionError('bounded request transactions required')
        if role in self._transactions.values():
            raise PermissionError('one open transaction per request binding required')
        tx=self._adapters[role].begin();self._count+=1
        if tx in self._transactions or tx in self._settled or tx==self._auth_transaction:
            self._adapters[role].rollback(tx)
            raise PermissionError('unique request transaction identity required')
        self._transactions[tx]=role
        return tx

    def begin(self):return self._begin('reader'if self._mode=='read'else 'writer')
    def reserve_begin(self):return self._begin('reserver')

    def commit(self, tx):
        self._live();role=self._transactions.pop(tx,None)
        if role is None:raise PermissionError('owned live transaction required')
        # Retire before dispatch. A failed commit ACK is never a known rollback.
        self._settled.add(tx)
        self._adapters[role].commit(tx)
        self._live()

    def rollback(self, tx):
        # Cleanup still runs if a notice/environment ends during the request.
        role=self._transactions.pop(tx,None)
        if role is None:
            if tx in self._settled:return
            raise PermissionError('owned live transaction required')
        self._settled.add(tx);self._adapters[role].rollback(tx)

    def close(self):
        if not self._claimed or not self._open:return
        self._open=False;failed=False
        for tx,role in tuple(self._transactions.items()):
            self._transactions.pop(tx);self._settled.add(tx)
            try:self._adapters[role].rollback(tx)
            except Exception:failed=True
        if self._auth_transaction is not None:
            tx=self._auth_transaction;self._auth_transaction=None;self._settled.add(tx)
            try:self._adapters['auth'].rollback(tx)
            except Exception:failed=True
        try:self._dispose()
        except Exception:failed=True
        if failed:raise RuntimeError('request resource cleanup unavailable')


class JoinedLoopRequestTestRuntime:
    """Explicit local composition, separate from the normal auth Lambda."""
    def __init__(self, *, environment, database_factory, client_factory,
                 catalog, manifest, expected_manifest_digest, deployment_context):
        if deployment_context!='aws_test' or not callable(database_factory)or not callable(client_factory):
            raise PermissionError('explicit held original TEST factories required')
        self.environment=environment;self.database_factory=database_factory;self.client_factory=client_factory
        self.config=deepcopy(load('miray_closed_loop_joined_request_test'));self.digest=contract_sha256()
        names=_contract_config_names();before=_configuration_bytes(names)
        contracts=tuple(sorted(required_original_contracts().items()))
        if before!=_configuration_bytes(names) or contract_sha256()!=self.digest:
            raise PermissionError('stable original contract configuration required')
        self._contract_state=(names,before,contracts)
        self._original_contract_state=self._contract_state
        self._held_review=HeldLoopEngineReview(catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest)
        self._original_review=self._held_review
        self._gate();verify_review(**self._manifest_args())

    @property
    def review(self):
        self._require_review()
        return self._held_review.view()

    def _require_review(self):
        if type(self._held_review) is not HeldLoopEngineReview or self._held_review is not self._original_review:
            raise PermissionError('original immutable engine review required')
        self._held_review.require_original()

    def _manifest_args(self):
        review=self.review
        return dict(manifest=review['manifest'],catalog=review['catalog'],expected_digest=review['expected_manifest_digest'])

    def _gate(self):
        c=self.config
        if (self._contract_state is not self._original_contract_state
                or _configuration_bytes(self._contract_state[0])!=self._contract_state[1]):
            raise PermissionError('original contract configuration changed')
        if (load('miray_closed_loop_joined_request_test')!=c
                or c['scope']!='aws_test_candidate_not_applied'
                or c['database_bindings']!=['auth','reader','writer','reserver']
                or any(c[k]is not False for k in ('runtime_enabled','runtime_registered','automatic_retry','automatic_poll'))
                or any(self.environment.get(k)!=v for k,v in c['required_environment'].items())
                or self.environment.get(c['contract_environment_variable'])!=self.digest):
            raise PermissionError('exact held joined request attestation required')
        self._require_review()
        # Recheck every configuration value and environment on every gate.
        # Only the deterministic recursive hash calculation is reused; session,
        # consent, record metadata, clock, KMS and post-commit checks are fresh.
        for name,digest in self._contract_state[2]:
            original=load(name)
            if (any(self.environment.get(k)!=v for k,v in original['required_environment'].items())
                    or self.environment.get(original['contract_environment_variable'])!=digest
                    or original['runtime_enabled']is not False or original['runtime_registered']is not False):
                raise PermissionError('original TEST environment and contracts required')
        crypto=load('miray_closed_loop_crypto_test')
        if (self.environment.get(crypto['key_ref_environment_variable'])!=crypto['key_ref_prefix']+crypto['key_id']
                or not history_notice_test_enabled(self.environment)):
            raise PermissionError('exact original key and separate notice required')
        return True

    @staticmethod
    def routes():
        result={}
        for name,kind in (('miray_closed_loop_state_http_test','state'),('miray_closed_loop_worker_http_test','worker'),('miray_closed_loop_frequency_test','frequency')):
            for route in load(name)['routes'].values():
                key=(route['method'],route['path'])
                if key in result:raise ValueError('distinct reviewed route identities required')
                result[key]=kind
        return result

    def _compose(self, db):
        records=TestLoopEnvelopeRecordStore(db.execute,db.begin,db.commit,db.rollback,
            deployment_context='aws_test',environment=self.environment,client_factory=self.client_factory,
            mode=db._mode,request_authority=db._live_authority)
        domain=TestDomainLoopStore(records,deployment_context='aws_test')
        accounts=PostgresAccountRepository(db.execute,db.reserve_begin,db.commit,db.rollback)
        quotas=PostgresFreemiumQuotaRepository(db.execute,db.reserve_begin,db.commit,db.rollback)
        worker=TestLoopRoutineWorker(domain,AuthenticatedFreemiumService(accounts,quotas),deployment_context='aws_test')
        auth_accounts=PostgresAccountRepository(db.verify_execute,db.reserve_begin,db.commit,db.rollback)
        http=TestLoopWorkerHttpRoute(worker,verify_session=LockBoundLoopBearerVerifier(db.verify_execute).verify_for_member_login,
            verify_sensitive_consent=PostgresSensitiveConsentVerifier(auth_accounts).verify,
            **deepcopy(self.review),deployment_context='aws_test')
        state=TestLoopStateHttpRoute(http,deployment_context='aws_test')
        return dict(worker=http,state=state,frequency=TestLoopFrequencyHttpRoute(state,deployment_context='aws_test'))

    def handle(self, event):
        try:self._gate()
        except Exception:return _response(503,{'code':'route_not_available'})
        if not isinstance(event,dict):return _response(400,{'code':'invalid_request'})
        rc=event.get('requestContext');http=rc.get('http')if isinstance(rc,dict)else None
        method=http.get('method')if isinstance(http,dict)else None;path=event.get('rawPath')
        kind=self.routes().get((method,path))if isinstance(method,str)and isinstance(path,str)else None
        if (kind is None or event.get('rawQueryString','')or event.get('queryStringParameters')not in (None,{})
                or event.get('isBase64Encoded',False)is not False):return _response(404,{'code':'not_found'})
        headers=event.get('headers');tokens=[v for k,v in headers.items()if str(k).lower()=='authorization']if isinstance(headers,dict)else []
        if len(tokens)!=1 or not isinstance(tokens[0],str)or re.fullmatch(r'Bearer [A-Za-z0-9_-]{32,200}',tokens[0])is None:
            return _response(401,{'code':'session_required'})
        db=None;result=None;owned=False;dispatch_started=False
        try:
            from skin_engine.app_current_request_pause_review import member_intake_paused, pause_policy_identity
            pause_identity = pause_policy_identity()
            def request_gate():
                self._gate()
                if method != 'GET' and member_intake_paused(self.environment, expected_policy=pause_identity):
                    raise PermissionError('member intake paused during loop transaction')
                return True
            request_gate()
            db=self.database_factory()
            if type(db)is not RequestLoopDataApi:raise PermissionError('fresh original request database required')
            db.claim(mode='read'if method=='GET'else 'write',guard=request_gate)
            owned=True
            # The fixed credential factory has only performed read-only role
            # attestations. Once composition starts, any error is ambiguous:
            # neither route work nor a commit may be replayed.
            dispatch_started=True
            result=self._compose(db)[kind].handle(event)
            db._live();self._gate()
        except Exception as error:
            code='temporarily_unavailable'
            response=getattr(error,'response',{})
            detail=response.get('Error',{})if isinstance(response,dict)else {}
            if (not dispatch_started and isinstance(detail,dict)
                    and detail.get('Code')=='DatabaseResumingException'):
                try:self._gate()
                except Exception:pass
                else:code='auth_database_resuming'
            result=_response(503,{'code':code})
        finally:
            if owned:
                try:db.close()
                except Exception:result=_response(503,{'code':'temporarily_unavailable'})
        return result
