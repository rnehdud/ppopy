"""Opt-in metadata-only bridge for original-session Apple closure readback."""
import json
import re

from .app_account_postgres import _rows
from .config_loader import load

PROFILE = """SELECT encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') AS body,
 p.prosecdef AS definer,p.proconfig AS config,p.provolatile::text AS volatility,l.lanname AS language,
 o.rolname AS owner,o.rolcanlogin OR o.rolinherit OR o.rolsuper OR o.rolcreatedb OR o.rolcreaterole
 OR o.rolreplication OR o.rolbypassrls AS unsafe_owner,
 has_function_privilege(current_user,p.oid,'EXECUTE') AS allowed,
 (SELECT count(*)::int FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
 WHERE a.privilege_type='EXECUTE' AND (a.is_grantable OR a.grantee NOT IN
 (p.proowner,(SELECT oid FROM pg_roles WHERE rolname='miray_app_withdrawal_status_reader')))) AS unexpected_acl,
 (SELECT count(*)::int FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname||'.'||c.relname IN ('service.app_stored_token_revoke',
 'identity.app_provider_revocation_token','service.app_apple_code_dispatch')
 AND c.relkind='r' AND NOT c.relrowsecurity AND NOT c.relforcerowsecurity
 AND NOT EXISTS(SELECT 1 FROM pg_rewrite w WHERE w.ev_class=c.oid)
 AND NOT EXISTS(SELECT 1 FROM pg_inherits i WHERE i.inhparent=c.oid OR i.inhrelid=c.oid)) AS metadata_relations
 FROM pg_proc p JOIN pg_roles o ON o.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid=to_regprocedure('service.app_stored_apple_token_status(text,uuid)')"""
QUERY = 'SELECT * FROM service.app_stored_apple_token_status(:lookup_ref,CAST(:operation_ref AS uuid))'


def policy():
    p = load('app_stored_apple_token_status_local')
    expected = dict(version='1.0.0-local-20261017', scope='explicit_TEST_stored_apple_token_status_candidate',
                    selected=p.get('selected'), runtime_registered=False, public_enabled=False,
                    provider_calls=0, credential_fields_read=[], original_lookup_seconds=300,
                    whole_erasure_receipt=False, helper_body_sha256=p.get('helper_body_sha256'))
    if (p != expected or any(type(p[k]) is not type(v) for k, v in expected.items())
            or type(p['selected']) is not bool or type(p['helper_body_sha256']) is not str
            or re.fullmatch(r'[0-9a-f]{64}', p['helper_body_sha256']) is None):
        raise RuntimeError('stored token status policy unconfirmed')
    return p


def read_original_status(execute, tx, *, lookup_args):
    return _read_original_status(execute,tx,lookup_args=lookup_args,p=policy(),provider='apple')


def _read_original_status(execute,tx,*,lookup_args,p,provider):
    if provider not in ('apple','google'):raise ValueError('fixed provider status required')
    if not p['selected']:
        return None
    profile=PROFILE.replace('app_stored_apple_token_status','app_stored_'+provider+'_token_status').replace('service.app_apple_code_dispatch','service.app_'+provider+'_code_dispatch')
    query=QUERY.replace('app_stored_apple_token_status','app_stored_'+provider+'_token_status')
    rows = _rows(execute(profile, transaction_id=tx, formatted=True))
    want = dict(body=p['helper_body_sha256'], definer=True, config=['search_path=pg_catalog'],
                volatility='s', language='sql', owner='miray_app_stored_apple_token_service',
                unsafe_owner=False, allowed=True, unexpected_acl=0, metadata_relations=3)
    for row in rows:
        if type(row.get('config')) is str:
            row['config'] = json.loads(row['config'])
    if rows != [want] or any(type(rows[0].get(k)) is not type(v) for k, v in want.items()):
        raise RuntimeError('stored token status helper changed')
    values = _rows(execute(query, lookup_args, transaction_id=tx, formatted=True))
    fields = {'journal_count', 'acknowledged_count', 'wrong_event_count',
              'remaining_credentials', 'unsettled_dispatches'}
    if len(values) != 1 or set(values[0]) != fields or any(type(v) is not int or v < 0 for v in values[0].values()):
        raise RuntimeError('same original token status unconfirmed')
    r = values[0]
    if r['wrong_event_count'] or r['acknowledged_count'] > r['journal_count']:
        raise RuntimeError('same original token event unconfirmed')
    if (r['journal_count'] > 0 and r['acknowledged_count'] == r['journal_count']
            and r['remaining_credentials'] == r['unsettled_dispatches'] == 0):
        return 'ACKNOWLEDGED'
    return ('UNCONFIRMED' if any(r[k] for k in
            ('journal_count', 'remaining_credentials', 'unsettled_dispatches')) else 'NOT_RECORDED')
