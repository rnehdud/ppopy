"""Fixed metadata-only binding helper contract, not operating authorization."""
from .config_loader import load

SHA = '9bb38d23145f354041ee52bf14a896483c6a242a285f029548ea5b2152d18d4b'
QUERY = '''SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(f.prosrc,'UTF8')),'hex') AS body,
    f.prosecdef AS definer,f.proisstrict AS strict,f.proconfig AS config,
    l.lanname AS language,r.rolname AS owner,
    r.rolcanlogin OR r.rolinherit OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
        OR r.rolreplication OR r.rolbypassrls AS unsafe_owner,
    pg_catalog.has_function_privilege(current_user,f.oid,'EXECUTE') AS allowed,
    (SELECT count(*) FROM pg_catalog.aclexplode(COALESCE(f.proacl,pg_catalog.acldefault('f',f.proowner))) acl
      WHERE acl.grantee NOT IN (f.proowner,'miray_app_withdrawal_account_capability'::regrole)
        OR acl.privilege_type<>'EXECUTE'
        OR (acl.grantee<>f.proowner AND acl.is_grantable)) AS unexpected_acl
    FROM pg_catalog.pg_proc f JOIN pg_catalog.pg_roles r ON r.oid=f.proowner JOIN pg_catalog.pg_language l ON l.oid=f.prolang
    WHERE f.oid=pg_catalog.to_regprocedure('service.read_app_withdrawal_binding(text,boolean)')'''
SQL = 'SELECT * FROM service.read_app_withdrawal_binding(:digest,:lock)'


def policy():
    p = load('app_withdrawal_binding_helper_local')
    if (p['version'] != '1.0.0' or p['runtime_registered'] is not False
            or p['scope'] != 'isolated_fixed_withdrawal_binding_helper'
            or p['function'] != 'service.read_app_withdrawal_binding(text,boolean)'
            or p['owner'] != 'miray_app_withdrawal_binding_owner' or p['body_sha256'] != SHA):
        raise RuntimeError('fixed isolated binding helper required')
    return p
