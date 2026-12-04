"""Offline direct ACL proposal. Never creates a credential, LOGIN or SDK client.

Only fixed, column-bounded grants; no TEST membership or legacy worker access.
0095/0096 are separate prerequisites. Apply all statements atomically, after
reviewing the original metadata and reconciling the resulting live grants.
"""
from copy import deepcopy
import hashlib
import json
from skin_engine.config_loader import load

POLICY_SHA256='56d519d6a4dd5ef095de6dba67ae1e2612d955c6e65ebbbb1703b85eeafd0c38'

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def policy():
    p=load('app_public_request_acl_review')
    if digest(p)!=POLICY_SHA256:raise ValueError('exact reviewed public request ACL policy required')
    return deepcopy(p)

def statements():
    p=policy();out=[]
    for purpose,r in p['roles'].items():
        role=r['role']
        out.append("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='"+role+"') THEN RAISE EXCEPTION 'public request role exists; reconcile instead of overwriting'; END IF; END $$;")
        out.append('CREATE ROLE '+role+' NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;')
        out.append('GRANT USAGE ON SCHEMA '+','.join(r['schemas'])+' TO '+role+';')
        for name,privs in r['tables'].items():
            for privilege,columns in privs.items():
                out.append('GRANT '+privilege+('('+','.join(columns)+')' if columns else '')+' ON TABLE '+name+' TO '+role+';')
        for name,privs in r['sequences'].items():out.append('GRANT '+','.join(privs)+' ON SEQUENCE '+name+' TO '+role+';')
        for function in r['functions']:out.append('GRANT EXECUTE ON FUNCTION '+function+' TO '+role+';')
    out.append("GRANT EXECUTE ON FUNCTION service.app_withdrawal_database_origin() TO miray_public_loop_worker_reserver;")
    return out

def prepare(metadata):
    """Validate the original observed baseline, not a fabricated future catalog."""
    p=policy()
    if type(metadata) is not dict or type(metadata.get('data')) is not dict:raise ValueError('actual catalog envelope required')
    data=metadata['data']
    roles={r['rolname'] for r in data['roles']}
    if any(r['role'] in roles for r in p['roles'].values()):raise ValueError('public role already exists; reconcile')
    tables={r['name']:r for r in data['relations']};functions={r['signature']:r for r in data['functions']}
    for name,expected in p['relation_columns'].items():
        actual=tables.get(name)
        if (actual is None or actual['relkind']!='r' or actual['relrowsecurity'] or actual['relforcerowsecurity']
            or [{k:c[k] for k in ('name','type','notnull')} for c in actual['columns']]!=expected):
            raise ValueError('reviewed relation shape required: '+name)
    for name,expected in p['function_pins'].items():
        actual=functions.get(name)
        if actual is None or {k:actual[k] for k in expected}!=expected:raise ValueError('reviewed original function required: '+name)
    sql=statements()
    return dict(kind='OFFLINE_PUBLIC_REQUEST_ACL_NOT_APPLIED',AWS_calls=0,credential_or_login_creation=0,
        policy_sha256=digest(p),required_prior_migrations=['0095_app_public_loop_worker_review.sql','0096_app_public_loop_frequency_review.sql'],
        roles={k:r['role'] for k,r in p['roles'].items()},statements=sql,statement_sha256=digest(sql),
        notes=['Roles stay NOLOGIN; direct credentials and exact live role/grant attestation are separate.',
               'No TEST role membership, legacy reauthentication, provider-worker mutation or research access.',
               'All column grants remain fixed when future table columns are added; no GRANT OPTION.',
               'No original helper bodies or TEST grants are modified.'])
