"""Shared bounded deletion transaction; purpose-specific callers validate pins."""
import json
from .app_account_postgres import _rows
from .app_public_data_api import _fingerprint
from .app_public_worker_context import PublicInternalWorkerOperation
from .app_public_worker_data_api import PublicWorkerDataApi
from .app_public_worker_sdk import PublicWorkerSDKClients
from .app_public_worker_metadata import WORKER_ROLES_SQL,DELETION_HELPER_PROFILE_SQL


def execute_deletion_helper(*,operation,clients,purpose,policy_loader,validate_result):
    allowed={'auth_expiry':'hourly_expiry','provider_expiry':'hourly_expiry',
        'history_expiry':'daily_retention','session_expiry':'daily_retention','terminal_expiry':'daily_retention'}
    if (type(operation) is not PublicInternalWorkerOperation or purpose not in allowed or operation._operation not in ((allowed[purpose],'closure_cleanup') if allowed[purpose]=='daily_retention' else (allowed[purpose],))
            or type(clients) is not PublicWorkerSDKClients or clients._operation is not operation
            or not callable(policy_loader) or not callable(validate_result)):
        raise TypeError('original purpose-bound public worker and trusted phase validators required')
    operation.check();p=policy_loader();snapshot=_fingerprint(p)
    db=PublicWorkerDataApi(clients('rds-data'),operation=operation,purpose=purpose)
    if db._credential['role']!=p['caller']:raise PermissionError('separate deletion worker role required')
    tx=db.begin()
    try:
        roles=_rows(db.execute(WORKER_ROLES_SQL,dict(owner=p['owner'],caller=p['caller']),transaction_id=tx,formatted=True))
        expected=[dict(name=name,login=name==p['caller'],unsafe=False,parents=0,members=0) for name in sorted((p['owner'],p['caller']))]
        if roles!=expected or _fingerprint(roles)!=_fingerprint(expected):raise PermissionError('private expiry roles/delegation changed')
        profile=_rows(db.execute(DELETION_HELPER_PROFILE_SQL,dict(function=p['function']),transaction_id=tx,formatted=True))
        if len(profile)==1 and isinstance(profile[0].get('acl'),str):profile[0]['acl']=json.loads(profile[0]['acl'])
        wanted=[dict(body_sha256=p['body_sha256'],definer=True,
            settings=['search_path=pg_catalog',f"lock_timeout={p['lock_timeout_ms']}ms",f"statement_timeout={p['statement_timeout_ms']}ms"],language='plpgsql',
            owner=p['owner'],owner_unsafe=False,owner_parents=0,owner_create=False,
            acl=[dict(grantee=n,privilege='EXECUTE',grantable=False) for n in sorted((p['owner'],p['caller']))])]
        if profile!=wanted or _fingerprint(profile)!=_fingerprint(wanted):raise PermissionError('public expiry helper profile changed')
        rows=_rows(db.execute('SELECT '+p['function']+'::text AS result',transaction_id=tx,formatted=True))
        if len(rows)!=1 or set(rows[0])!={'result'} or type(rows[0]['result']) is not str:raise ValueError('explicit expiry result required')
        result=json.loads(rows[0]['result']);validate_result(result,p)
        operation.check()
        if _fingerprint(policy_loader())!=snapshot:raise PermissionError('original expiry policy changed')
    except Exception:
        if not operation._uncertain and not db._poisoned:db.rollback(tx)
        raise
    db.commit(tx)
    return dict(result,COMMIT_ACK=True,whole_deletion_completed=False)
