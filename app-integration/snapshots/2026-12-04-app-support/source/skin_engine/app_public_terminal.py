"""Public service originals and terminal metadata, under exact daily authority."""
import re
from .app_public_data_api import _fingerprint
from .app_public_deletion_helper import execute_deletion_helper
from .config_loader import load

LEGACY_REFERENCE_TABLES=('service.app_apple_withdrawal_nonce','service.app_kakao_unlink_journal',
    'service.app_kakao_unlink_original_operation','service.app_provider_revoke_journal','service.app_withdrawal_status_lookup')

def policy(*,require_pins=True):
    p=load('app_public_terminal_review')
    legacy=list(LEGACY_REFERENCE_TABLES)
    expected=dict(version='1.2.0-public-terminal-observed-edges-20261021',
        scope='complete_public_account_stores_with_nonmutating_legacy_reference_guards_not_research',
        owner='miray_public_terminal_owner',caller='miray_public_terminal_worker',
        functions=dict(service='service.purge_public_app_service_originals()',identity='service.purge_public_app_terminal_identity()'),
        body_sha256=p.get('body_sha256'),maximum_accounts_per_phase=1,maximum_participants_per_account=500,
        maximum_workspace_rows_per_table=1,maximum_metadata_rows_per_account=100,maximum_matching_cache_rows_per_provider=25,
        backup_retention_days=7,all_ended_history_reasons_preserved=True,provider_pending_blocks_service_originals=False,
        payment_or_support_cascade_allowed=False,lock_timeout_ms=1000,statement_timeout_ms=5000,
        automatic_retry=False,provider_calls=0,whole_erasure_receipt=False,
        legacy_reference_tables=legacy,legacy_reference_column_sha256=p.get('legacy_reference_column_sha256'),
        legacy_reference_lock_privilege='MAINTAIN',legacy_reference_minimum_server_version_num=170000,
        legacy_reference_modification_allowed=False,
        legacy_nonmutating_foreign_keys=p.get('legacy_nonmutating_foreign_keys'),
        legacy_future_write_fence='foreign_key_not_valid_existing_rows_preserved',
        legacy_future_write_constraint='poppy_public_terminal_legacy_identity_ref')
    edges=p.get('legacy_nonmutating_foreign_keys')
    edge_keys={'parent','child','parent_columns','child_columns','delete_action','update_action','validated','deferrable'}
    if (type(edges) is not list or not edges or len({_fingerprint(e) for e in edges})!=len(edges)
            or any(type(e) is not dict or set(e)!=edge_keys or e['parent'] not in legacy
                or type(e['child']) is not str or re.fullmatch(r'service\.[a-z][a-z0-9_]+',e['child']) is None
                or type(e['parent_columns']) is not list or not e['parent_columns']
                or any(c not in ('lookup_ref','dispatch_ref','account_ref','withdrawal_event_hash') for c in e['parent_columns'])
                or e['parent_columns']!=e['child_columns'] or e['delete_action'] not in ('a','r')
                or e['update_action']!='a' or e['validated'] is not True or e['deferrable'] is not False for e in edges)):
        raise PermissionError('exact nonmutating legacy FK review required')
    pins=p.get('body_sha256')
    if (p!=expected or _fingerprint(p)!=_fingerprint(expected) or type(pins) is not dict or set(pins)!={'service','identity'}
            or require_pins and any(type(v) is not str or re.fullmatch('[a-f0-9]{64}',v) is None for v in pins.values())
            or not require_pins and any(v is not None for v in pins.values())
            or type(p.get('legacy_reference_column_sha256')) is not dict
            or set(p['legacy_reference_column_sha256'])!=set(legacy)
            or any(type(v) is not str or re.fullmatch('[a-f0-9]{64}',v) is None for v in p['legacy_reference_column_sha256'].values())
            or load('app_sensitive_retention')['backup_retention_days']!=p['backup_retention_days']):
        raise PermissionError('exact public terminal source review required')
    return p


def _phase(phase):
    if phase not in ('service','identity'):raise ValueError('fixed public terminal phase required')
    p=policy();return dict(p,function=p['functions'][phase],body_sha256=p['body_sha256'][phase])


def _validate(result,p,phase):
    counts={'processed_accounts','deleted_participants','deleted_portfolios','deleted_candidates','deleted_metadata_rows',
        'deleted_cache_rows','remaining_closed_accounts','blocked_closed_accounts','provider_calls'}
    flags={'provider_acknowledged','whole_erasure_verified','COMMIT_ACK'}
    if (type(result) is not dict or set(result)!=counts|flags|{'phase'} or result['phase']!=phase
            or any(type(result[k]) is not int or result[k]<0 for k in counts) or any(result[k] is not False for k in flags)
            or result['provider_calls']!=0 or result['processed_accounts']>p['maximum_accounts_per_phase']
            or result['deleted_participants']>p['maximum_participants_per_account']
            or any(result[k]>result['processed_accounts'] for k in ('deleted_portfolios','deleted_candidates'))
            or result['deleted_metadata_rows']+result['deleted_cache_rows']>p['maximum_metadata_rows_per_account']
            or result['blocked_closed_accounts']>result['remaining_closed_accounts']
            or phase=='service' and (result['deleted_metadata_rows']!=0 or result['deleted_cache_rows']!=0)
            or phase=='identity' and any(result[k] for k in ('deleted_participants','deleted_portfolios','deleted_candidates'))
            or result['processed_accounts']==0 and any(result[k] for k in ('deleted_participants','deleted_portfolios','deleted_candidates','deleted_metadata_rows','deleted_cache_rows'))):
        raise ValueError('bounded public terminal result required')


def purge_public_terminal(*,operation,clients,phase):
    return execute_deletion_helper(operation=operation,clients=clients,purpose='terminal_expiry',
        policy_loader=lambda:_phase(phase),validate_result=lambda result,p:_validate(result,p,phase))


class PublicDailyRetentionBacklog(RuntimeError):
    """Committed bounded phases left due/closed data; alert without replay."""


def run_public_daily_retention(*,operation,clients):
    from .app_public_daily_records import policy as record_policy,purge_public_daily_records
    # Fail before any phase can commit if either complete binding is absent.
    policy();record_policy()
    history=purge_public_daily_records(operation=operation,clients=clients,phase='history')
    sessions=purge_public_daily_records(operation=operation,clients=clients,phase='sessions')
    service=purge_public_terminal(operation=operation,clients=clients,phase='service')
    identity=purge_public_terminal(operation=operation,clients=clients,phase='identity')
    remaining=dict(history=history['remaining_due_rows'],sessions=sessions['remaining_due_rows'],
        closed_accounts=identity['remaining_closed_accounts'])
    if any(remaining.values()):
        import json
        raise PublicDailyRetentionBacklog(json.dumps(dict(kind='PUBLIC_DAILY_RETENTION_BACKLOG',remaining=remaining,
            blocked_sessions=sessions['blocked_due_rows'],blocked_accounts=identity['blocked_closed_accounts'],COMMIT_ACKs=4,
            provider_acknowledged=False,whole_deletion_completed=False),sort_keys=True))
    return dict(completed=True,COMMIT_ACKs=4,provider_calls=0,provider_acknowledged=False,whole_deletion_completed=False,
        history=history,sessions=sessions,service=service,identity=identity)
