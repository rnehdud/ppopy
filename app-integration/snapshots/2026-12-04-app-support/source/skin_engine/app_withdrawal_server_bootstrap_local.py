"""Explicit version-pinned secret bootstrap for unregistered synthetic review.

No AWS defaults, environment lookup, secret cache, retry or operating namespace.
A trusted server supplies the original DB factory and exact secret references.
"""
import re
import hashlib,json
from threading import RLock
from weakref import WeakSet
from .config_loader import load
from .app_withdrawal_test_request_context import diagnostic_stage,diagnostic_failure
from .app_withdrawal_key_material_local import WithdrawalKeyMaterialLocal
from .app_withdrawal_request_factory_local import WithdrawalDataApiRequestFactoryLocal
from .app_withdrawal_server_composition_local import WithdrawalServerCompositionLocal, WithdrawalProviderSettingsLocal

_EXPECTED=dict(version='1.0.0',scope='unregistered_explicit_version_pinned_withdrawal_bootstrap_review',
 runtime_registered=False,operating_secret_access_authorized=False,automatic_retry=False,
 deployment_context='synthetic_test',region='ap-northeast-2',account='000000000000',
 connect_timeout_seconds=5,read_timeout_seconds=15,maximum_secret_bytes=8192,
 secret_reads=2,cache=False,secret_stages=['AWSCURRENT'],
 lifetime='fresh_owned_secret_client_each_build_close_once_before_server_return',
 identity='preserve_original_auth_subject_key_no_owner_or_environment_fallback')


def policy():
    p=load('app_withdrawal_server_bootstrap_local')
    if p!=_EXPECTED or any(type(p[k]) is not type(v) for k,v in _EXPECTED.items()):
        raise RuntimeError('withdrawal bootstrap policy unavailable')
    return p


def _references(value,db):
    p=policy()
    if type(value) is not dict or set(value)!={'original_login','withdrawal'}:raise ValueError()
    result=[]
    for purpose in ('original_login','withdrawal'):
        row=value[purpose]
        if (type(row) is not dict or set(row)!={'arn','name','version_id'}
            or any(type(row[k]) is not str for k in row)
            or not re.fullmatch(r'[A-Za-z0-9/_+=.@-]{1,128}',row['name'])
            or not row['name'].startswith('skinanalysis/test/')
            or not re.fullmatch(r'[A-Za-z0-9-]{32,64}',row['version_id'])
            or not re.fullmatch(re.escape('arn:aws:secretsmanager:'+p['region']+':'+p['account']+':secret:'+row['name'])+r'-[A-Za-z0-9]{6}',row['arn'])
            or (purpose=='withdrawal' and row['name']!='skinanalysis/test/app-withdrawal/proof-key-material')):
            raise ValueError()
        result.append((purpose,row['arn'],row['name'],row['version_id']))
    refs={x[1] for x in result}
    if len(refs)!=2 or refs & {db._source[1],*(e[2] for e in db._entries)}:raise ValueError()
    return tuple(result)


def _actual_policy():
    p=load('app_withdrawal_test_bootstrap')
    if (p.get('version')!='1.0.0' or p.get('scope')!='unregistered_actual_TEST_version_pinned_key_bootstrap'
            or any(p.get(k) is not False for k in ('runtime_registered','member_operations_authorized','provider_calls_authorized'))
            or set(p.get('secret_references',{}))!={'original_login','withdrawal'}):
        raise RuntimeError('actual TEST key bootstrap policy unavailable')
    return p


def _actual_references(value,db,context):
    context.check();p=_actual_policy()
    if value!=p['secret_references'] or db._context is not context:raise ValueError()
    source=context._keys[0]
    if (value['withdrawal']['arn'],value['withdrawal']['version_id'])!=(source[1],source[2]):raise ValueError()
    refs=[]
    for purpose in ('original_login','withdrawal'):
        r=value[purpose]
        if (type(r) is not dict or set(r)!={'arn','name','version_id'}
                or not all(type(v) is str for v in r.values())
                or not re.fullmatch(r'[A-Za-z0-9-]{32,64}',r['version_id'])
                or not r['arn'].startswith('arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:'+r['name']+'-')):
            raise ValueError()
        refs.append((purpose,r['arn'],r['name'],r['version_id']))
    if len({r[1] for r in refs})!=2 or {r[1] for r in refs}&{db._source[1],*(e[2] for e in db._entries)}:
        raise ValueError()
    return tuple(refs)


class WithdrawalServerBootstrapLocal:
    def __init__(self,*,data_api_factory,secret_references,secret_client_factory,provider_settings,deployment_context):
        policy()
        from .app_withdrawal_test_source_context import reviewed_source_context,require_component_context
        try:
            if (not reviewed_source_context(deployment_context) or type(data_api_factory) is not WithdrawalDataApiRequestFactoryLocal
                or not callable(secret_client_factory)
                or (deployment_context=='synthetic_test' and provider_settings is not None
                    and type(provider_settings) is not WithdrawalProviderSettingsLocal)):
                raise ValueError()
            require_component_context(deployment_context,data_api_factory)
            if deployment_context!='synthetic_test' and provider_settings is not None:
                from .app_withdrawal_test_provider_bootstrap import require_provider_settings
                require_provider_settings(provider_settings,deployment_context)
            refs=(_references(secret_references,data_api_factory) if deployment_context=='synthetic_test'
                else _actual_references(secret_references,data_api_factory,deployment_context))
        except Exception:raise ValueError('explicit original withdrawal bootstrap inputs required') from None
        self._db,self._refs,self._sdk,self._providers=data_api_factory,refs,secret_client_factory,provider_settings
        self._context=deployment_context
        self._actual_policy_sha=(None if deployment_context=='synthetic_test' else
            hashlib.sha256(json.dumps(_actual_policy(),sort_keys=True).encode()).hexdigest())
        self._clients,self._lock=WeakSet(),RLock()
    def __setattr__(self,name,value):
        if hasattr(self,name):raise AttributeError('withdrawal bootstrap is immutable')
        object.__setattr__(self,name,value)
    def __repr__(self):return '<WithdrawalServerBootstrapLocal redacted>'

    def build(self):
        policy();client=None;owned=False
        try:
            self._check_context()
            from botocore.config import Config
            p=policy()
            client=self._sdk('secretsmanager',region_name=p['region'],config=Config(
                connect_timeout=p['connect_timeout_seconds'],read_timeout=p['read_timeout_seconds'],
                retries={'total_max_attempts':1}))
            with self._lock:
                try:
                    if client in self._clients:raise RuntimeError()
                    self._clients.add(client);owned=True
                except TypeError:
                    owned=True;raise
            if not callable(getattr(client,'get_secret_value',None)) or not callable(getattr(client,'close',None)):
                raise RuntimeError()
            cfg=client.meta.config
            if (cfg.region_name!=p['region'] or cfg.connect_timeout!=p['connect_timeout_seconds']
                or cfg.read_timeout!=p['read_timeout_seconds'] or cfg.retries.get('total_max_attempts')!=1
                or 'max_attempts' in cfg.retries):raise RuntimeError()
            raw={}
            for purpose,arn,name,version in self._refs:
                diagnostic_stage('original_login_key' if purpose=='original_login' else 'withdrawal_key')
                response=client.get_secret_value(SecretId=arn,VersionId=version,VersionStage='AWSCURRENT')
                if (type(response) is not dict or response.get('ARN')!=arn or response.get('Name')!=name
                    or response.get('VersionId')!=version or response.get('VersionStages')!=['AWSCURRENT']
                    or 'SecretBinary' in response or type(response.get('SecretString')) is not str):raise RuntimeError()
                value=response['SecretString'].encode()
                if not 0<len(value)<=p['maximum_secret_bytes']:raise RuntimeError()
                raw[purpose]=value
            diagnostic_stage('key_material')
            material=WithdrawalKeyMaterialLocal(original_login_secret=raw['original_login'],
                withdrawal_secret=raw['withdrawal'],deployment_context=self._context)
            diagnostic_stage('server_composition')
            server=WithdrawalServerCompositionLocal.from_key_material(data_api_factory=self._db,key_material=material,
                provider_settings=self._providers,deployment_context=self._context)
            self._check_context()
        except Exception:
            diagnostic_failure()
            if owned:
                try:client.close()
                except Exception:pass
            raise RuntimeError('withdrawal bootstrap unconfirmed') from None
        # Even a valid server must not escape a secret-client cleanup failure.
        try:client.close()
        except Exception:raise RuntimeError('withdrawal bootstrap cleanup unconfirmed') from None
        return server

    def _check_context(self):
        if self._context=='synthetic_test':return
        self._context.check()
        if hashlib.sha256(json.dumps(_actual_policy(),sort_keys=True).encode()).hexdigest()!=self._actual_policy_sha:
            raise RuntimeError('actual TEST key bootstrap policy changed')
