"""Memory-only parser candidate. Parsed bytes confer no operating authority.

No SDK, HTTP, secret write, provider exchange, or server activation is performed.
Stored public references confer no authority. Actual server provider guards stay closed.
"""
import hashlib,json,re
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from .config_loader import load
from .app_apple_withdrawal_revoke_local import _APPLE_ID,_OPAQUE
from .app_withdrawal_test_source_context import WithdrawalTestSourceContext

def _require(value):
    if not value:raise ValueError('provider material review unconfirmed')

def _object(raw):
    def unique(pairs):
        d={}
        for k,v in pairs:
            _require(k not in d);d[k]=v
        return d
    value=json.loads(raw,object_pairs_hook=unique)
    _require(type(value) is dict);return value

def _policy():
    p=load('app_withdrawal_provider_material_review')
    _require(p['version']=='1.0.0' and p['scope']=='offline_TEST_provider_material_parser_not_operating_admission'
        and all(p[k] is False for k in ['runtime_registered','provider_calls_authorized','member_operations_authorized'])
        and p['maximum_secret_bytes']==8192 and p['region']=='ap-northeast-2' and p['account']=='000000000000')
    return p

def current_input_status():
    p=_policy()
    return dict(kind='PROVIDER_INPUT_PREPARATION_STATUS_NOT_AUTHORITY',
        references_present=p['references'] is not None,owner_configuration_confirmed=p['owner_provider_configuration_confirmed'],
        runtime_admission_authorized=False,provider_credential_ownership_verified=False)

class ParsedProviderMaterialReview:
    __slots__=('_apple_key','_google_secret','_apple_pin','_public_ids')
    def __init__(self,*args,**kwargs):raise TypeError('use reviewed material parser')
    def __repr__(self):return '<ParsedProviderMaterialReview redacted; no operating authority>'
    def __setattr__(self,n,v):raise AttributeError('provider material is immutable')
    def __reduce_ex__(self,protocol):raise TypeError('private material serialization prohibited')
    def public_summary(self):
        return dict(material_format_verified=True,apple_public_sha256=self._apple_pin,
            expected_public_ids=dict(self._public_ids),provider_credential_ownership_verified=False,
            runtime_admission_authorized=False,member_operations_authorized=False)

class ParsedAppleMaterialReview:
    __slots__=('_apple_key','_apple_pin','_public_ids')
    def __init__(self,*args,**kwargs):raise TypeError('use pinned Apple material parser')
    def __repr__(self):return '<ParsedAppleMaterialReview redacted; no operating authority>'
    def __setattr__(self,n,v):raise AttributeError('Apple material is immutable')
    def __reduce_ex__(self,protocol):raise TypeError('private material serialization prohibited')


def parse_apple_only(*,reference,response,source_context):
    """Reuse the stored Apple pin without reading unrelated Google material."""
    try:
        p=_policy();_require(isinstance(source_context,WithdrawalTestSourceContext));source_context.check()
        _require(reference==p['references']['apple'])
        ref=reference;r=response
        _require(type(r) is dict and r.get('ARN')==ref['arn'] and r.get('Name')==ref['name']
            and r.get('VersionId')==ref['version_id'] and r.get('VersionStages')==['AWSCURRENT']
            and 'SecretBinary' not in r and type(r.get('SecretString')) is str)
        raw=r['SecretString'].encode();_require(0<len(raw)<=p['maximum_secret_bytes'])
        v=_object(raw)
        team=load('app_withdrawal_native_admission_review')['team_identifier']
        client=load('app_login_plan')['apple_login']['server_client_id']
        _require(set(v)=={'version','purpose','environment','client_id','team_id','key_id','private_key_pkcs8_pem'}
            and v['version']=='1.0.0' and v['purpose']=='app_withdrawal_apple' and v['environment']=='test'
            and v['client_id']==client and v['team_id']==team and v['key_id']==ref['key_id']
            and type(v['key_id']) is str and _APPLE_ID.fullmatch(v['key_id'])
            and type(v['private_key_pkcs8_pem']) is str and v['private_key_pkcs8_pem'].startswith('-----BEGIN PRIVATE KEY-----\n'))
        key=serialization.load_pem_private_key(v['private_key_pkcs8_pem'].encode(),password=None)
        _require(isinstance(key,ec.EllipticCurvePrivateKey) and isinstance(key.curve,ec.SECP256R1))
        pin=hashlib.sha256(key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)).hexdigest()
        _require(pin==ref['public_sha256'] and pin not in {k[3] for k in source_context._keys})
        value=object.__new__(ParsedAppleMaterialReview)
        for n,x in [('_apple_key',key),('_apple_pin',pin),('_public_ids',(client,team,ref['key_id']))]:object.__setattr__(value,n,x)
        return value
    except Exception:raise ValueError('Apple material review unconfirmed') from None

class ParsedGoogleMaterialReview:
    __slots__ = ('_google_secret','_client_id')
    def __init__(self,*args,**kwargs):raise TypeError('use pinned Google material parser')
    def __repr__(self):return '<ParsedGoogleMaterialReview redacted; no operating authority>'
    def __setattr__(self,n,v):raise AttributeError('Google material is immutable')
    def __reduce_ex__(self,protocol):raise TypeError('private material serialization prohibited')


def parse_google_only(*,reference,response,source_context):
    """Exact Google version/purpose/client only; never retrieve Apple material."""
    try:
        p=_policy();_require(isinstance(source_context,WithdrawalTestSourceContext));source_context.check()
        _require(reference==p['references']['google'])
        ref=reference;r=response
        _require(type(r) is dict and r.get('ARN')==ref['arn'] and r.get('Name')==ref['name']
            and r.get('VersionId')==ref['version_id'] and r.get('VersionStages')==['AWSCURRENT']
            and 'SecretBinary' not in r and type(r.get('SecretString')) is str)
        raw=r['SecretString'].encode();_require(0<len(raw)<=p['maximum_secret_bytes'])
        v=_object(raw);client=load('app_login_plan')['google_login']['server_oauth_client_id']
        _require(set(v)=={'version','purpose','environment','client_id','client_secret'}
            and v['version']=='1.0.0' and v['purpose']=='app_withdrawal_google' and v['environment']=='test'
            and v['client_id']==client and type(v['client_secret']) is str and _OPAQUE.fullmatch(v['client_secret']))
        value=object.__new__(ParsedGoogleMaterialReview)
        object.__setattr__(value,'_google_secret',v['client_secret']);object.__setattr__(value,'_client_id',client)
        return value
    except Exception:raise ValueError('Google material review unconfirmed') from None


def parse(*,references,responses,source_context):
    """Explicit caller-owned responses only; no source/private credential fetch.

    Pinned ARN/version, purpose and public IDs are checked. Matching these does
    not prove provider-console ownership or an OAuth exchange/revoke result.
    """
    try:
        p=_policy();_require(isinstance(source_context,WithdrawalTestSourceContext));source_context.check()
        _require(type(references) is dict and type(responses) is dict and set(references)==set(responses)=={'apple','google'})
        login=load('app_login_plan');team=load('app_withdrawal_native_admission_review')['team_identifier']
        ids=dict(apple_client_id=login['apple_login']['server_client_id'],apple_team_id=team,
            google_client_id=login['google_login']['server_oauth_client_id'])
        values={};arns=[]
        for provider in ['apple','google']:
            ref=references[provider];fields={'arn','name','version_id'}|({'key_id','public_sha256'} if provider=='apple' else set())
            _require(type(ref) is dict and set(ref)==fields and all(type(v) is str for v in ref.values()))
            _require(ref['name']==p['secret_names'][provider]
                and re.fullmatch('arn:aws:secretsmanager:'+p['region']+':'+p['account']+':secret:'+re.escape(ref['name'])+'-[A-Za-z0-9]{6}',ref['arn'])
                and re.fullmatch('[A-Za-z0-9-]{32,64}',ref['version_id']))
            r=responses[provider]
            _require(type(r) is dict and r.get('ARN')==ref['arn'] and r.get('Name')==ref['name']
                and r.get('VersionId')==ref['version_id'] and r.get('VersionStages')==['AWSCURRENT']
                and 'SecretBinary' not in r and type(r.get('SecretString')) is str)
            raw=r['SecretString'].encode();_require(0<len(raw)<=p['maximum_secret_bytes'])
            v=_object(raw);expected={'version','purpose','environment','client_id'}|({'team_id','key_id','private_key_pkcs8_pem'} if provider=='apple' else {'client_secret'})
            _require(set(v)==expected and v['version']=='1.0.0' and v['purpose']=='app_withdrawal_'+provider
                and v['environment']=='test' and v['client_id']==ids[provider+'_client_id'])
            values[provider]=v;arns.append(ref['arn'])
        _require(len(set(arns))==2)
        a=values['apple'];ref=references['apple']
        _require(a['team_id']==team and type(a['key_id']) is str and _APPLE_ID.fullmatch(a['key_id'])
            and a['key_id']==ref['key_id'] and re.fullmatch('[0-9a-f]{64}',ref['public_sha256'])
            and type(a['private_key_pkcs8_pem']) is str and a['private_key_pkcs8_pem'].startswith('-----BEGIN PRIVATE KEY-----\n'))
        key=serialization.load_pem_private_key(a['private_key_pkcs8_pem'].encode(),password=None)
        _require(isinstance(key,ec.EllipticCurvePrivateKey) and isinstance(key.curve,ec.SECP256R1))
        point=key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
        pin=hashlib.sha256(point).hexdigest()
        _require(pin==ref['public_sha256'] and pin not in {k[3] for k in source_context._keys})
        secret=values['google']['client_secret'];_require(type(secret) is str and _OPAQUE.fullmatch(secret))
        parsed=object.__new__(ParsedProviderMaterialReview)
        for n,v in [('_apple_key',key),('_google_secret',secret),('_apple_pin',pin),('_public_ids',tuple(ids.items()))]:object.__setattr__(parsed,n,v)
        return parsed
    except Exception:raise ValueError('provider material review unconfirmed') from None
