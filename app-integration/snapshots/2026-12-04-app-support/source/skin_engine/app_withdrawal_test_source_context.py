"""Typed admission to an unregistered, metadata-only actual TEST DB factory.

Pinned historical signatures select expected origins; every actual transaction
still probes the DB. No caller-selected endpoint, owner fallback, secret values,
HTTP registration or member operation is authorized by these public receipts.
"""
import base64
import hashlib
import json

from .config_loader import load


def _encoded(value):
    return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


def _policy():
    p=load('app_withdrawal_test_source_context')
    if (p.get('version')!='1.0.0' or p.get('scope')!='actual_TEST_source_factory_metadata_admission'
            or any(p.get(k) is not False for k in ('runtime_registered','public_enabled',
                'member_operations_authorized','whole_erasure_receipt','automatic_retry'))
            or type(p.get('maximum_artifact_bytes')) is not int or p['maximum_artifact_bytes']!=65536
            or p.get('metadata_sql')!=['SELECT 1 AS value']):
        raise RuntimeError('actual TEST metadata admission policy unavailable')
    return p


class WithdrawalTestSourceContext:
    __slots__=('_policy_digest','_origins','_keys','_credentials')

    def __init__(self,*,public_evidence):
        from tools.verify_app_withdrawal_test_key_possession import verify as verify_keys
        from tools.verify_app_withdrawal_signed_origin_bindings import verify as verify_origins
        from tools.verify_app_withdrawal_trust_chain import object_bytes
        p=_policy()
        try:
            if type(public_evidence) is not dict or set(public_evidence)!=set(p['evidence']):raise ValueError()
            values={}
            for name,ref in p['evidence'].items():
                raw=public_evidence[name]
                if (type(raw) is not bytes or not 0<len(raw)<=p['maximum_artifact_bytes']
                        or hashlib.sha256(raw).hexdigest()!=ref['sha256']):raise ValueError()
                values[name]=object_bytes(raw)
            roots=values['key_receipt'];plan=values['credential_plan'];attempt=values['credential_attempt']
            verify_keys(public_evidence['key_receipt'],artifact_sha256=p['evidence']['key_receipt']['sha256'],
                plan=values['key_plan'])
            verify_origins(public_evidence['signed_origins'],artifact_sha256=p['evidence']['signed_origins']['sha256'],
                roots=roots,source_identity_sha256=p['source_identity_sha256'])
            if (attempt['outcome']!='SEVEN_NEW_RESTRICTED_TEST_LOGINS_AUTHENTICATED_UNREGISTERED'
                    or attempt['commit_ack'] is not True or attempt['reclose_attempted'] is not False
                    or attempt['private_values_saved_locally'] is not False
                    or attempt['runtime_registered'] is not False
                    or len(plan['bindings'])!=7 or len(attempt['created_secrets'])!=7
                    or len(set(attempt['authenticated']))!=7):raise ValueError()
            credentials=[]
            for i,row in enumerate(plan['bindings']):
                ref=next(x for x in attempt['created_secrets'] if x['principal']==row['principal'])
                auth=values['credential_auth_'+str(i)]
                if (ref['VersionId']!=row['version_token'] or ref['capability']!=row['capability']
                        or row['principal'] not in attempt['authenticated']
                        or auth['principal']!=row['principal'] or auth['role']!=row['capability']
                        or auth['source_identifier_sha256']!=p['source_identity_sha256']
                        or auth['database_oid']!=16412 or auth['in_recovery'] is not False
                        or auth['membership_exact'] is not True or auth['principal_login'] is not True
                        or any(auth[n] is not False for n in ('principal_inherit','principal_privileged',
                            'capability_login','capability_inherit','capability_privileged'))):raise ValueError()
                credentials.append((row['logical_role'],row['principal'],row['capability'],ref['ARN'],ref['VersionId']))
            origins=[]
            for purpose in ('source','restore'):
                payload=object_bytes(base64.b64decode(values['signed_origins'][purpose]['payload_b64'],validate=True))
                o=payload['origin'];origins.append((o['cluster_identifier'],o['database_oid']))
            keys=tuple((purpose,roots[purpose]['ARN'],roots[purpose]['VersionId'],
                roots[purpose]['public_sha256'],base64.b64decode(roots[purpose]['public_x963_b64'],validate=True))
                for purpose in ('source','restore','isolated'))
        except Exception:
            raise ValueError('pinned actual TEST source admission evidence unconfirmed') from None
        for name,value in zip(WithdrawalTestSourceContext.__slots__,(hashlib.sha256(_encoded(p)).hexdigest(),tuple(origins),keys,tuple(credentials))):
            object.__setattr__(self,name,value)

    def __setattr__(self,name,value):raise AttributeError('actual TEST context is immutable')
    def __repr__(self):return '<WithdrawalTestSourceContext redacted>'
    def check(self):
        if hashlib.sha256(_encoded(_policy())).hexdigest()!=self._policy_digest:
            raise RuntimeError('actual TEST admission policy changed')

    def binding(self):
        """Expected identities from verified historical DB attestations.

        This performs no live authority read. The Data API adapter must prove
        the original DB tuple before and after each actual metadata statement.
        """
        self.check()
        from .app_withdrawal_source_origin_local import ServerIsolatedWithdrawalOrigin,_ISSUER
        from .app_withdrawal_request_db_origin_local import WithdrawalRequestOriginBindingLocal
        return WithdrawalRequestOriginBindingLocal(
            source_origin=ServerIsolatedWithdrawalOrigin(self._origins[0],'authority',_issuer=_ISSUER),
            restore_origin=ServerIsolatedWithdrawalOrigin(self._origins[1],'restore',_issuer=_ISSUER),
            source_public_key=self._keys[0][4],restore_public_key=self._keys[1][4],deployment_context=self)

    def require_adapter(self,*,role,principal,capability,source):
        self.check()
        from tools.app_withdrawal_reader_context_capture import SOURCE
        row=next((r for r in self._credentials if r[0]==role),None)
        if (row is None or (principal,capability)!=(row[1],row[2])
                or source!=dict(resourceArn=SOURCE,secretArn=row[3],database='skinanalysis')):
            raise ValueError('actual TEST fixed principal source and capability required')

    def require_binding(self,binding):
        self.check()
        if (binding._source._identity!=self._origins[0] or binding._restore._identity!=self._origins[1]
                or binding._source_pin!=self._keys[0][3] or binding._restore_pin!=self._keys[1][3]):
            raise ValueError('actual TEST source restore and key pins unconfirmed')

    def require_factory(self,*,binding,cluster_arn,owner_secret_arn,database,role_bindings,role_profile):
        from tools.app_withdrawal_reader_context_capture import SOURCE,CREDENTIAL
        self.require_binding(binding)
        expected={r:dict(principal=principal,secretArn=arn) for r,principal,_,arn,_ in self._credentials}
        if (cluster_arn!=SOURCE or owner_secret_arn!=CREDENTIAL or database!='skinanalysis'
                or role_profile!='separated_account' or role_bindings!=expected
                or binding._context is not self):
            raise ValueError('fixed authenticated TEST source credentials required')

    def require_sql(self,sql,*,role=None):
        self.check()
        from .app_withdrawal_request_db_origin_local import _ISOLATION
        if sql not in (*_policy()['metadata_sql'],_ISOLATION):
            raise PermissionError('actual TEST member operations remain unregistered')

    def require_version(self,role,response):
        self.check()
        row=next((r for r in self._credentials if r[0]==role),None)
        versions=response.get('VersionIdsToStages',{}) if type(response) is dict else None
        if (row is None or type(response) is not dict or type(versions) is not dict
                or any(type(version) is not str or type(stages) is not list
                    or any(type(stage) is not str for stage in stages) for version,stages in versions.items())
                or response.get('ARN')!=row[3]
                or response.get('RotationEnabled',False) is not False
                or response.get('DeletedDate') is not None
                or [version for version,stages in versions.items()
                    if 'AWSCURRENT' in stages]!=[row[4]]):
            raise RuntimeError('actual TEST credential current version unconfirmed')

    def require_profile(self,public,pins):
        self.check()
        if public!=self._keys[0][4] or pins!=(self._keys[0][3],self._keys[2][3],self._keys[1][3]):
            raise ValueError('actual TEST source isolated and restore pins required')

    def require_request_admission(self):
        self.check()
        raise PermissionError('actual TEST member request registration remains pending')


def reviewed_source_context(value):
    from .app_withdrawal_test_request_context import active_member_context
    current=active_member_context()
    if current is not None and value is not current:return False
    if type(value) is str and value=='synthetic_test':return True
    if actual_source_context(value):
        value.check();return True
    return False


def actual_source_context(value):
    from .app_withdrawal_test_request_context import WithdrawalTestRequestContext
    return type(value) in {WithdrawalTestSourceContext,WithdrawalTestRequestContext}


def require_component_context(context,*components):
    if not reviewed_source_context(context):raise ValueError('reviewed withdrawal context required')
    for component in components:
        actual=getattr(component,'_context','synthetic_test')
        if actual is not context and actual!=context:
            raise ValueError('same original withdrawal context required')


def require_repository_context(context,execute,begin,commit,rollback):
    if not reviewed_source_context(context):raise ValueError('reviewed withdrawal context required')
    if context=='synthetic_test':return
    from .app_withdrawal_data_api_origin_local import DataApiWithdrawalRequestDBLocal
    db=getattr(execute,'__self__',None)
    if (type(db) is not DataApiWithdrawalRequestDBLocal or db._context is not context
            or any(getattr(fn,'__self__',None) is not db for fn in (begin,commit,rollback))):
        raise ValueError('actual TEST context requires original guarded repository callbacks')
