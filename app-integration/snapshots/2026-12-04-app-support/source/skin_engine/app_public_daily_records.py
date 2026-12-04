"""Public daily record phases; terminal identity/service phases stay separate."""
import re
from .app_public_data_api import _fingerprint
from .app_public_deletion_helper import execute_deletion_helper
from .app_provider_material_deadline_review import stamp
from .config_loader import load


def policy(*,require_pins=True):
    p=load('app_public_daily_records_review')
    expected=dict(version='1.0.0-public-daily-records-review-20261020',
        scope='public_daily_due_history_and_expired_session_phases_not_terminal_account',
        functions=dict(history='service.purge_due_public_app_history()',sessions='service.purge_expired_public_app_sessions()'),
        body_sha256=p.get('body_sha256'),maximum_rows_per_phase=10,backup_retention_days=7,
        original_deadline_extension_allowed=False,live_purpose_child_deletion_allowed=False,payment_or_support_cascade_allowed=False,
        lock_timeout_ms=1000,statement_timeout_ms=5000,automatic_retry=False,provider_calls=0,whole_erasure_receipt=False)
    pins=p.get('body_sha256')
    if (p!=expected or _fingerprint(p)!=_fingerprint(expected) or type(pins) is not dict or set(pins)!={'history','sessions'}
            or require_pins and any(type(v) is not str or re.fullmatch('[a-f0-9]{64}',v) is None for v in pins.values())
            or not require_pins and any(v is not None for v in pins.values())
            or load('app_sensitive_retention')['backup_retention_days']!=p['backup_retention_days']
            or load('soft_launch_policy')['retention']['automatic_backup_retention_days']!=p['backup_retention_days']):
        raise PermissionError('exact original daily record retention review required')
    return p


def _phase(phase):
    if phase not in ('history','sessions'):raise ValueError('fixed daily record phase required')
    p=policy();kind='history' if phase=='history' else 'session'
    return dict(p,function=p['functions'][phase],body_sha256=p['body_sha256'][phase],
        owner=f'miray_public_{kind}_expiry_owner',caller=f'miray_public_{kind}_expiry_worker')


def _validate(result,p,phase):
    counts={'deleted_rows','remaining_due_rows','blocked_due_rows','provider_calls'}
    flags={'provider_acknowledged','whole_erasure_verified','COMMIT_ACK'}
    if (type(result) is not dict or set(result)!=counts|flags|{'phase','oldest_due_at'} or result['phase']!=phase
            or any(type(result[k]) is not int or result[k]<0 for k in counts)
            or any(result[k] is not False for k in flags) or result['provider_calls']!=0
            or result['deleted_rows']>p['maximum_rows_per_phase'] or result['blocked_due_rows']>result['remaining_due_rows']
            or (result['oldest_due_at'] is None)!=(result['remaining_due_rows']==0)):
        raise ValueError('bounded original daily record result required')
    if result['oldest_due_at'] is not None:stamp(result['oldest_due_at'])


def purge_public_daily_records(*,operation,clients,phase):
    purpose={'history':'history_expiry','sessions':'session_expiry'}
    if phase not in purpose:raise ValueError('fixed public daily record phase required')
    return execute_deletion_helper(operation=operation,clients=clients,purpose=purpose[phase],
        policy_loader=lambda:_phase(phase),validate_result=lambda result,p:_validate(result,p,phase))
