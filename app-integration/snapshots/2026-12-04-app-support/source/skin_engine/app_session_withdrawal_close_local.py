"""One explicit original-session service closure; provider revocation stays separate."""
import hashlib
import os
import re
from datetime import timedelta
from types import SimpleNamespace

from .config_loader import load
from .app_withdrawal_test_request_context import guard_withdrawal_request_review
from .app_account_postgres import _rows
from .app_provider_withdrawal_session_binding_local import _utc, _ms
from .app_withdrawal_status_lookup_local import _lookup


def policy(*, require_admission=True):
    if require_admission:guard_withdrawal_request_review()
    expected = dict(version='1.0.0', scope='explicit_original_session_withdrawal_review',
        runtime_registered=False, public_enabled=False, automatic_retry=False, whole_erasure_receipt=False,
        method='withdrawal_session_close',
        identity='active_original_bearer_server_binding_and_committed_original_lookup',
        confirmation='explicit_user_action_only_no_mount_or_background_close',
        provider_authentication='none_for_service_account_closure',
        provider_revocation='separate_unconfirmed_without_suitable_user_token',
        maximum_request_bytes=512, maximum_grant_seconds=300)
    p=load('app_session_withdrawal_close_local')
    hashes=p.get('function_source_sha256',{})
    if (set(hashes)!={'lock_active_app_session_withdrawal_identity(text,uuid,text,text,text,timestamp with time zone,boolean)',
                     'close_app_session_withdrawal(text,text,uuid,text,text)'}
            or any(type(v) is not str or re.fullmatch('[0-9a-f]{64}',v) is None for v in hashes.values())
            or {k:v for k,v in p.items() if k!='function_source_sha256'} != expected
            or any(type(p[k]) is not type(v) for k,v in expected.items())):
        raise RuntimeError('exact original-session closure policy required')
    return p


def _schema(accounts,tx):
    expected=policy()['function_source_sha256']
    rows=_rows(accounts.execute("""SELECT p.oid::regprocedure::text AS signature,
        encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') AS source_hash,
        p.prosecdef AS definer,p.proisstrict AS strict,p.proconfig::text AS config,
        r.rolname AS owner,l.lanname AS language,
        r.rolcanlogin OR r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls AS unsafe_owner,
        (SELECT count(*) FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) x
          WHERE x.grantee NOT IN (p.proowner,(SELECT oid FROM pg_roles WHERE rolname='miray_app_withdrawal_account_capability'))
             OR x.is_grantable OR x.privilege_type<>'EXECUTE') AS extra_acl,
        has_function_privilege(current_user,p.oid,'EXECUTE') AS callable
        FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
        WHERE p.oid IN (
          'service.lock_active_app_session_withdrawal_identity(text,uuid,text,text,text,timestamptz,boolean)'::regprocedure,
          'service.close_app_session_withdrawal(text,text,uuid,text,text)'::regprocedure)""",
        transaction_id=tx,formatted=True))
    if len(rows)!=2:raise RuntimeError('reviewed session kernel unavailable')
    for row in rows:
        name=row['signature'].removeprefix('service.')
        helper=name.startswith('lock_')
        if (row['source_hash']!=expected.get(name) or row['definer'] is not helper
                or row['strict'] is not True or row['config']!='{search_path=pg_catalog}'
                or row['language']!='plpgsql' or row['unsafe_owner'] is not False
                or row['extra_acl']!=0 or row['callable'] is not True
                or row['owner']!=('miray_app_provider_close_lock_owner' if helper else 'miray_app_withdrawal_account_capability')):
            raise RuntimeError('reviewed session kernel changed')


def close_original_session(*,attempts,withdrawal,bearer,lookup_token,operation_ref):
    from .app_account_withdrawal import PostgresAppAccountWithdrawalRepository
    from .app_withdrawal_operation_attempt_local import PostgresWithdrawalOperationAttemptLocal
    p=policy()
    if (type(attempts) is not PostgresWithdrawalOperationAttemptLocal
            or type(withdrawal) is not PostgresAppAccountWithdrawalRepository
            or attempts._binding._accounts is not withdrawal.accounts
            or type(bearer) is not str or re.fullmatch(r'[A-Za-z0-9_-]{32,200}',bearer) is None):
        raise ValueError('same original account and lookup composition required')
    args=_lookup(lookup_token,operation_ref)
    args.update(digest=hashlib.sha256(bearer.encode('ascii')).hexdigest(),
        rotation_seed=os.urandom(32).hex())
    args['event_ref']='sha256:'+hashlib.sha256(('withdrawal-session-close\1'+args['lookup_ref']+'\1'+str(operation_ref)+'\1sha256:'+args['digest']).encode('ascii')).hexdigest()
    a=withdrawal.accounts;tx=None
    if not attempts._slot.acquire(blocking=False):raise RuntimeError('original account busy')
    try:
        tx=a.begin();attempts._schema(tx);_schema(a,tx)
        rows=_rows(a.execute("""SELECT * FROM service.close_app_session_withdrawal(
            :digest,:lookup_ref,CAST(:operation_ref AS uuid),:event_ref,:rotation_seed)""",
            args,transaction_id=tx,formatted=True))
        fields={'account_ref','provider','provider_subject_ref','participant_id','session_expires_at','now',
            'grant_expires_at','account_closed','history_deletion_scheduled'}
        if len(rows)!=1 or set(rows[0])!=fields:raise RuntimeError('original session receipt unavailable')
        row=rows[0];deadline=_utc(row['grant_expires_at']);now=_utc(row['now'])
        if (row['account_closed'] is not True or type(row['history_deletion_scheduled']) is not bool
                or not now<deadline<=min(now+timedelta(seconds=p['maximum_grant_seconds']),_utc(row['session_expires_at']))):
            raise RuntimeError('original receipt deadline unavailable')
        a.commit(tx);tx=None
        original={k:v for k,v in row.items() if k not in {'grant_expires_at','account_closed','history_deletion_scheduled'}}
        return original,SimpleNamespace(_expires_ms=_ms(deadline)),{
            'account_closed':True,'history_deletion_scheduled':row['history_deletion_scheduled']}
    except Exception:
        if tx is not None:
            try:a.rollback(tx)
            except Exception:pass
        raise RuntimeError('session closure unconfirmed; original status only') from None
    finally:attempts._slot.release()
