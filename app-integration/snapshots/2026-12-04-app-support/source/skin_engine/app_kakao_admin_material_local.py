"""Pinned memory-only Kakao admin material; missing owner inputs stay closed.

A pinned receipt separates the provider's KAKAO_LOGIN category permission from
our server's unlink-only HTTP allowlist. The console cannot restrict a key to
one endpoint inside that category; never claim that broader powers are absent.
It is not provider key introspection or an acknowledgement of a member unlink.
This module never creates a key, credential, permission or console connection.
"""
import hashlib,json,re
from pathlib import Path
from threading import Lock
from .app_kakao_source_context import kakao_source_context
from .config_loader import load

ROOT=Path(__file__).resolve().parents[1]
_ISSUER=object()


def _object(raw):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError()
            out[k]=v
        return out
    value=json.loads(raw,object_pairs_hook=pairs)
    if type(value) is not dict:raise ValueError()
    return value


def _encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


def policy():
    p=load('app_kakao_admin_material_local')
    expected=dict(version='1.0.0-local-20261019',scope='sealed_TEST_Kakao_admin_unlink_material_candidate',
        selected=p.get('selected'),runtime_registered=False,public_enabled=False,automatic_retry=False,
        whole_erasure_receipt=False,account='000000000000',region='ap-northeast-2',
        expected_app_id=load('app_login_plan')['kakao_login']['expected_app_id'],allowed_API='kakao_login_unlink_only',
        unlink_url='https://kapi.kakao.com/v1/user/unlink',maximum_secret_bytes=4096,maximum_receipt_bytes=8192,
        maximum_secret_reads=1,connect_timeout_seconds=5,read_timeout_seconds=15,
        reference=p.get('reference'),owner_evidence=p.get('owner_evidence'))
    if (p!=expected or any(type(p[k]) is not type(v) for k,v in expected.items())
            or type(p['selected']) is not bool or (p['reference'] is None)!=(p['owner_evidence'] is None)):
        raise ValueError('exact Kakao admin material policy required')
    if p['reference'] is not None:
        ref=p['reference'];e=p['owner_evidence']
        if (type(ref) is not dict or set(ref)!={'arn','name','version_id'}
                or any(type(v) is not str for v in ref.values())
                or re.fullmatch(r'skinanalysis/test/[A-Za-z0-9/_+=.@-]{1,400}',ref['name']) is None
                or re.fullmatch('arn:aws:secretsmanager:'+p['region']+':'+p['account']+':secret:'
                    +re.escape(ref['name'])+'-[A-Za-z0-9]{6}',ref['arn']) is None
                or re.fullmatch('[A-Za-z0-9-]{32,64}',ref['version_id']) is None
                or type(e) is not dict or set(e)!={'path','sha256'}
                or type(e['path']) is not str or not e['path'].startswith('docs/launch_evidence/ledger/')
                or '..' in Path(e['path']).parts or Path(e['path']).suffix!='.json'
                or type(e['sha256']) is not str or re.fullmatch('[0-9a-f]{64}',e['sha256']) is None):
            raise ValueError('exact TEST Kakao admin reference required')
    return p


def prepared_binding():
    p=policy()
    if not p['selected'] or p['reference'] is None:raise ValueError('Kakao admin material is not prepared')
    try:
        ref=p['reference'];e=p['owner_evidence'];path=ROOT/e['path']
        if (not path.is_file() or path.is_symlink()
                or not path.resolve().is_relative_to((ROOT/'docs/launch_evidence/ledger').resolve())
                or not 0<path.stat().st_size<=p['maximum_receipt_bytes']):raise ValueError()
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=e['sha256']:raise ValueError()
        value=_object(raw)
        if (set(value)!={'kind','app_id','test_only','owner_authorized','configuration_verified_by',
                'server_allowed_APIs','provider_API_categories','all_other_provider_categories_disabled',
                'provider_key_is_unlink_only','secret_reference','confirmed_at'}
                or value['kind']!='OWNER_AUTHORIZED_KAKAO_LOGIN_CATEGORY_SERVER_UNLINK_CONFIGURATION'
                or type(value['app_id']) is not int or value['app_id']!=p['expected_app_id']
                or value['test_only'] is not True or value['owner_authorized'] is not True
                or value['configuration_verified_by'] not in ('human_owner','verified_by_automation')
                or value['server_allowed_APIs']!=['POST '+p['unlink_url']]
                or value['provider_API_categories']!=['KAKAO_LOGIN']
                or value['all_other_provider_categories_disabled'] is not True
                or value['provider_key_is_unlink_only'] is not False or value['secret_reference']!=ref
                or type(value['confirmed_at']) is not str
                or re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z',value['confirmed_at']) is None):raise ValueError()
        from datetime import datetime
        datetime.fromisoformat(value['confirmed_at'].replace('Z','+00:00'))
        return p,hashlib.sha256(_encoded(p)+raw).hexdigest()
    except Exception:raise ValueError('Kakao owner configuration receipt unconfirmed') from None


class KakaoAdminMaterial:
    __slots__=('_key','_app_id','_API','_context','_binding')
    def __init__(self,*,key,context,binding,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('use pinned Kakao material loader')
        p,digest=prepared_binding()
        if binding!=digest:raise ValueError('same pinned Kakao material required')
        for n,v in [('_key',key),('_app_id',p['expected_app_id']),('_API',p['allowed_API']),
                ('_context',context),('_binding',digest)]:object.__setattr__(self,n,v)
    def __setattr__(self,n,v):raise AttributeError('Kakao admin material is immutable')
    def __repr__(self):return '<KakaoAdminMaterial redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('private material serialization prohibited')
    def check(self,context):
        ctx=kakao_source_context(context)
        if ctx is None or ctx is not self._context:
            raise ValueError('same request-owned Kakao material required')
        context.require_active_request()
        if prepared_binding()[1]!=self._binding:raise ValueError('same request-owned Kakao material required')


class KakaoAdminMaterialLoader:
    def __init__(self,*,context,sdk_client_factory):
        self._context=kakao_source_context(context)
        if self._context is None or not callable(sdk_client_factory):
            raise ValueError('sealed Kakao material source/SDK required')
        self._policy,self._binding=prepared_binding();self._sdk=sdk_client_factory;self._once=Lock()
    def __repr__(self):return '<KakaoAdminMaterialLoader redacted>'
    def check_prepared(self):
        kakao_source_context(self._context)
        p,digest=prepared_binding()
        if p!=self._policy or digest!=self._binding:raise ValueError('Kakao material binding changed')
        return p
    def __call__(self):
        try:
            p=self.check_prepared();self._context.require_active_request()
            if not self._once.acquire(blocking=False):raise ValueError()
            from botocore.config import Config
            client=self._sdk('secretsmanager',region_name=p['region'],config=Config(
                connect_timeout=p['connect_timeout_seconds'],read_timeout=p['read_timeout_seconds'],
                retries={'total_max_attempts':1},proxies={}))
            meta=client.meta;c=meta.config
            if (meta.region_name!=p['region'] or meta.endpoint_url!='https://secretsmanager.'+p['region']+'.amazonaws.com'
                    or c.region_name!=p['region'] or c.connect_timeout!=p['connect_timeout_seconds']
                    or c.read_timeout!=p['read_timeout_seconds'] or type(c.retries.get('total_max_attempts')) is not int
                    or c.retries.get('total_max_attempts')!=1 or c.proxies!={}):raise ValueError()
            ref=p['reference'];r=client.get_secret_value(SecretId=ref['arn'],VersionId=ref['version_id'],VersionStage='AWSCURRENT')
            self._context.require_active_request();self.check_prepared()
            if (type(r) is not dict or r.get('ARN')!=ref['arn'] or r.get('Name')!=ref['name']
                    or r.get('VersionId')!=ref['version_id'] or r.get('VersionStages')!=['AWSCURRENT']
                    or 'SecretBinary' in r or type(r.get('SecretString')) is not str):raise ValueError()
            raw=r['SecretString'].encode()
            if not 0<len(raw)<=p['maximum_secret_bytes']:raise ValueError()
            value=_object(raw)
            if (set(value)!={'version','purpose','environment','app_id','allowed_API','admin_key'}
                    or value['version']!='1.0.0' or value['purpose']!='app_withdrawal_kakao_admin'
                    or value['environment']!='test' or type(value['app_id']) is not int
                    or value['app_id']!=p['expected_app_id'] or value['allowed_API']!=p['allowed_API']
                    or type(value['admin_key']) is not str or re.fullmatch('[A-Za-z0-9_-]{16,256}',value['admin_key']) is None):raise ValueError()
            return KakaoAdminMaterial(key=value['admin_key'],context=self._context,binding=self._binding,_issuer=_ISSUER)
        except Exception:raise RuntimeError('pinned Kakao admin material unconfirmed; no retry') from None
