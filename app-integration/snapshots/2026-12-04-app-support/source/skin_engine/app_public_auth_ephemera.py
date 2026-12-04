"""One public hourly phase: original expired authentication metadata only."""
import json
import re

from .app_public_data_api import _fingerprint
from .config_loader import load


def policy(*,require_pin=True):
    p=load('app_public_auth_ephemera_review')
    expected=dict(version='1.0.0-public-auth-ephemera-review-20261020',scope='public_original_expired_nonce_and_issue_counter_only',
        function='service.purge_expired_public_app_auth_ephemera()',owner='miray_public_auth_expiry_owner',
        caller='miray_public_auth_expiry_worker',body_sha256=p.get('body_sha256'),maximum_rows_per_table=25,
        lock_timeout_ms=1000,statement_timeout_ms=5000,deadline='original_expires_at_only_never_rebased',
        automatic_retry=False,provider_calls=0,whole_erasure_receipt=False)
    pin=p.get('body_sha256')
    if (p!=expected or _fingerprint(p)!=_fingerprint(expected)
            or require_pin and (type(pin) is not str or re.fullmatch('[a-f0-9]{64}',pin) is None)
            or not require_pin and pin is not None):raise PermissionError('exact public ephemeral cleanup binding required')
    return p


def _validate_result(result,p):
    counts={'deleted_nonce_rows','deleted_issue_counter_rows','remaining_expired_nonce_rows','remaining_expired_issue_counter_rows','provider_calls'}
    flags={'provider_acknowledged','whole_erasure_verified','COMMIT_ACK'}
    if (type(result) is not dict or set(result)!=counts|flags|{'scope','oldest_remaining_expiry'}
            or result['scope']!='original_expired_nonce_and_issue_counter_only'
            or any(type(result[k]) is not int or result[k]<0 for k in counts)
            or any(result[k] is not False for k in flags) or result['provider_calls']!=0
            or any(result[k]>p['maximum_rows_per_table'] for k in ('deleted_nonce_rows','deleted_issue_counter_rows'))
            or (result['oldest_remaining_expiry'] is None)!=(result['remaining_expired_nonce_rows']+result['remaining_expired_issue_counter_rows']==0)):
        raise ValueError('bounded original expiry result required')
    if result['oldest_remaining_expiry'] is not None:
        from .app_provider_material_deadline_review import stamp
        stamp(result['oldest_remaining_expiry'])


def purge_public_auth_ephemera(*,operation,clients):
    from .app_public_deletion_helper import execute_deletion_helper
    result=execute_deletion_helper(operation=operation,clients=clients,purpose='auth_expiry',
        policy_loader=policy,validate_result=_validate_result)
    return dict(result,more_may_remain=bool(result['remaining_expired_nonce_rows']+result['remaining_expired_issue_counter_rows']))
