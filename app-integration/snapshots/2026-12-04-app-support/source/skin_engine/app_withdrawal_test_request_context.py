"""Sealed TEST member context candidate, separate from metadata/restore review.

Only trusted server composition supplies the contract hash and Lambda identity.
This implements a candidate; it neither deploys nor authorizes an AWS mutation.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib,io,json,os,re,zipfile
from pathlib import Path
from types import MappingProxyType

from .config_loader import load
from .app_withdrawal_test_source_context import WithdrawalTestSourceContext

_ACTIVE=ContextVar('withdrawal_TEST_member_context',default=None)
_DIAGNOSTIC=ContextVar('withdrawal_TEST_diagnostic',default=None)
_DIAGNOSTIC_STAGES=frozenset(('entry','artifacts','request_context','request_factory',
    'provider_bootstrap','server_bootstrap','server_dispatch','original_login_key',
    'withdrawal_key','key_material','server_composition','credential_version',
    'db_begin','origin_metadata','binding_helper_metadata','repository_sql',
    'db_commit','db_rollback','binding_connection','binding_session_match','binding_link_lock',
    'db_begin_resuming','db_begin_denied','db_begin_secret_error','db_begin_unavailable',
    'db_begin_transport_timeout','db_begin_other_error','db_begin_ack','db_set_readonly','db_set_role'))
ROOT=Path(__file__).resolve().parents[1]


@contextmanager
def withdrawal_diagnostic_scope():
    """Invocation-local fixed labels only; never retain requests or exceptions."""
    state={'stage':'entry','failure':None};token=_DIAGNOSTIC.set(state)
    try:yield state
    finally:_DIAGNOSTIC.reset(token)


def diagnostic_stage(stage):
    state=_DIAGNOSTIC.get()
    if state is not None and type(stage) is str and stage in _DIAGNOSTIC_STAGES:
        state['stage']=stage


def diagnostic_failure():
    state=_DIAGNOSTIC.get()
    if state is not None and state['failure'] is None:state['failure']=state['stage']


def diagnostic_begin_failure(error):
    """Fixed error categories only; exception values never enter telemetry."""
    try:
        from botocore.exceptions import ClientError,ReadTimeoutError,ConnectTimeoutError
        stage='db_begin_other_error'
        if isinstance(error,ClientError):
            code=error.response.get('Error',{}).get('Code')
            if code=='DatabaseResumingException':stage='db_begin_resuming'
            elif code in {'AccessDeniedException','ForbiddenException'}:stage='db_begin_denied'
            elif code in {'SecretsErrorException','InvalidSecretException'}:stage='db_begin_secret_error'
            elif code in {'DatabaseUnavailableException','ServiceUnavailableError'}:stage='db_begin_unavailable'
        elif isinstance(error,(ReadTimeoutError,ConnectTimeoutError)):stage='db_begin_transport_timeout'
        diagnostic_stage(stage);diagnostic_failure()
    except Exception:pass


def policy():
    p=load('app_withdrawal_test_request_context')
    if (p.get('version')!='1.0.1' or p.get('scope')!='explicit_sealed_TEST_member_request_candidate'
            or any(p.get(k) is not False for k in ('public_enabled','production_enabled','automatic_activation','runtime_registered'))
            or p.get('maximum_contract_bytes')!=65536 or p.get('contract_env')!='WD' or p.get('contract_env_prefix')!='1:'):
        raise RuntimeError('sealed TEST request candidate policy unavailable')
    return p


def contract_fields(source,root=ROOT):
    """Trusted build-time fields, never selected by HTTP or environment values."""
    p=policy();source.check();facts={}
    for name,ref in p['prerequisites'].items():
        raw=(Path(root)/ref['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=ref['sha256']:raise ValueError('actual request prerequisite drift')
        facts[name]=json.loads(raw)
    if (facts['factory']['verified_restricted_roles']!=7 or facts['bootstrap']['original_subject_key_identity_preserved'] is not True
            or facts['authority']['actual_read_contract_verified'] is not True
            or facts['IAM_baseline']['successful_attempt']['mutation_calls']!=0):
        raise ValueError('actual request prerequisites incomplete')
    access=load('app_withdrawal_registration_access_review');baseline=(Path(root)/access['baseline_receipt_path']).read_bytes()
    if hashlib.sha256(baseline).hexdigest()!=access['baseline_receipt_sha256']:raise ValueError('actual Lambda baseline drift')
    with zipfile.ZipFile(io.BytesIO(baseline)) as z:runtime=json.loads(z.read('attempt/metadata.json'))['runtime']
    if (runtime['Role']!=p['target_role_arn'] or p['target_function_arn']!='arn:aws:lambda:ap-northeast-2:000000000000:function:'+runtime['FunctionName']):
        raise ValueError('request target differs from captured original Lambda')
    return dict(version='1.0.0',kind='SEALED_TEST_WITHDRAWAL_REQUEST_CANDIDATE_NOT_DEPLOYMENT_APPROVAL',
        target_function_arn=p['target_function_arn'],target_role_arn=p['target_role_arn'],
        origins=[list(v) for v in source._origins],credentials=[list(v) for v in source._credentials],
        key_pins=[r[3] for r in source._keys],prerequisites=p['prerequisites'],
        namespace='app_withdrawal_test_v1',public_enabled=False,production_enabled=False,
        automatic_retry=False,runtime_registered=False,
        missing_provider_settings='closure_holds_before_DB_or_durable_reservation',
        execution_authority='separate_exact_IAM_Lambda_API_native_registration_approval_required')


class WithdrawalTestRequestContext(WithdrawalTestSourceContext):
    __slots__=('_contract_sha','_code_hashes','_configuration_hashes','_environment','_request_policy_sha','_provider_digest')
    def __init__(self,*,public_evidence,contract_bytes,expected_contract_sha256,environment,invoked_function_arn):
        super().__init__(public_evidence=public_evidence)
        p=policy()
        try:
            if (type(contract_bytes) is not bytes or not 0<len(contract_bytes)<=p['maximum_contract_bytes']
                    or type(expected_contract_sha256) is not str or not re.fullmatch('[0-9a-f]{64}',expected_contract_sha256)
                    or hashlib.sha256(contract_bytes).hexdigest()!=expected_contract_sha256
                    or type(environment) is not dict or invoked_function_arn!=p['target_function_arn']):raise ValueError()
            expected_env={**p['required_environment'],p['contract_env']:p['contract_env_prefix']+expected_contract_sha256}
            if any(environment.get(k)!=v for k,v in expected_env.items()) or environment.get('RESTORE_REHEARSAL_ISOLATED')=='true':raise ValueError()
            contract=json.loads(contract_bytes);codes=contract.pop('code_hashes');configs=contract.pop('configuration_hashes')
            provider_binding=contract.pop('provider_binding',None)
            # Use the base metadata context to validate the exact inherited facts.
            base=WithdrawalTestSourceContext(public_evidence=public_evidence)
            if (json.dumps(contract,sort_keys=True)!=json.dumps(contract_fields(base),sort_keys=True)
                    or type(codes) is not dict or not codes or type(configs) is not dict):raise ValueError()
            for name,digest in codes.items():
                if (type(name) is not str or not name.startswith(('skin_engine/','tools/')) or '..' in Path(name).parts
                        or Path(name).suffix!='.py' or type(digest) is not str or not re.fullmatch('[0-9a-f]{64}',digest)):
                    raise ValueError()
            required={'skin_engine/app_withdrawal_test_request_context.py','skin_engine/app_withdrawal_test_source_context.py',
                'skin_engine/app_withdrawal_data_api_origin_local.py','skin_engine/app_withdrawal_request_factory_local.py',
                'skin_engine/app_withdrawal_server_composition_local.py','tools/app_withdrawal_lambda_candidate.py'}
            if not required<=set(codes):raise ValueError()
            for name,digest in configs.items():
                if (type(name) is not str or not name.startswith('skin_engine/config/') or '..' in Path(name).parts
                        or Path(name).suffix!='.json' or type(digest) is not str or not re.fullmatch('[0-9a-f]{64}',digest)):
                    raise ValueError()
            if not {'skin_engine/config/app_withdrawal_test_request_context.json',
                    'skin_engine/config/app_withdrawal_test_source_context.json',
                    'skin_engine/config/app_withdrawal_registration_access_review.json'}<=set(configs):raise ValueError()
            if provider_binding is not None:
                from .app_withdrawal_test_provider_bootstrap import binding_fields,encoded,CODE_FILES,CONFIG_FILES
                if (encoded(provider_binding)!=encoded(binding_fields())
                        or not CODE_FILES<=set(codes) or not CONFIG_FILES<=set(configs)):raise ValueError()
        except Exception:raise ValueError('sealed original TEST request contract required') from None
        for name,value in [('_contract_sha',expected_contract_sha256),('_code_hashes',tuple(sorted(codes.items()))),
                ('_configuration_hashes',tuple(sorted(configs.items()))),
                ('_provider_digest',None if provider_binding is None else hashlib.sha256(encoded(provider_binding)).hexdigest()),
                ('_environment',MappingProxyType(expected_env)),('_request_policy_sha',hashlib.sha256(json.dumps(p,sort_keys=True).encode()).hexdigest())]:
            object.__setattr__(self,name,value)
        self.check()
    def __repr__(self):return '<WithdrawalTestRequestContext redacted>'
    def check(self):
        super().check();p=policy()
        if hashlib.sha256(json.dumps(p,sort_keys=True).encode()).hexdigest()!=self._request_policy_sha:
            raise RuntimeError('TEST request policy changed')
        if any(os.environ.get(k)!=v for k,v in self._environment.items()) or os.environ.get('RESTORE_REHEARSAL_ISOLATED')=='true':
            raise RuntimeError('actual TEST member environment changed')
        for name,digest in (*self._code_hashes,*self._configuration_hashes):
            if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:raise RuntimeError('sealed TEST member code changed')
        if self._provider_digest is not None:
            from .app_withdrawal_test_provider_bootstrap import binding_fields,encoded
            if hashlib.sha256(encoded(binding_fields())).hexdigest()!=self._provider_digest:
                raise RuntimeError('sealed TEST provider purpose changed')
    def require_request_admission(self):self.check()
    def require_provider_admission(self):
        self.check()
        if self._provider_digest is None:raise PermissionError('separately sealed TEST provider purpose required')
    def require_active_request(self):
        self.check()
        if _ACTIVE.get() is not self:raise PermissionError('original active TEST request scope required')
    @contextmanager
    def request_scope(self):
        self.check();previous=_ACTIVE.get()
        if previous is not None and previous is not self:raise RuntimeError('another actual TEST request owns this scope')
        token=_ACTIVE.set(self)
        try:yield self
        finally:_ACTIVE.reset(token)
    def require_sql(self,sql,*,role=None):
        from .app_withdrawal_request_db_origin_local import _ROLES,_ISOLATION
        from tools.p3_a04_migration import split_sql_statements
        self.check()
        if (_ACTIVE.get() is not self or role not in _ROLES or type(sql) is not str
                or len(split_sql_statements(sql))!=1 or (sql!=_ISOLATION and not re.match(r'\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\b',sql,re.I))):
            raise PermissionError('original active TEST request role and repository SQL required')


def guard_withdrawal_request_review():
    """Member review policies only; never relax the retention/restore guard."""
    current=_ACTIVE.get()
    if current is None:
        from tools.p3_a05_retention import _guard_app_history_worker
        _guard_app_history_worker(restore_rehearsal=True)
    elif type(current) is WithdrawalTestRequestContext:current.check()
    else:raise RuntimeError('original actual TEST member scope unavailable')


def active_member_context():return _ACTIVE.get()
