"""Public hourly material/reference expiry; never a provider-success receipt."""
import re
from .app_public_data_api import _fingerprint
from .app_public_deletion_helper import execute_deletion_helper
from .app_provider_material_deadline_review import stamp
from .config_loader import load


def policy(*,require_pins=True,source_review=False):
    if type(source_review) is not bool or source_review and require_pins:
        raise PermissionError('unregistered SQL review only; runtime needs original binding')
    p=load('app_public_provider_expiry_review')
    expected=dict(version='1.0.0-public-provider-expiry-review-20261020',
        scope='isolated_public_source_original_material_and_empty_references_only',
        reference_scope='unattached_empty_BOUND_or_closed_dangling_journal',
        owner='miray_public_provider_expiry_owner',caller='miray_public_provider_expiry_worker',
        functions=dict(material='service.purge_expired_public_app_provider_material()',reference='service.purge_expired_public_app_provider_reference()'),
        body_sha256=p.get('body_sha256'),maximum_seconds=86400,dispatch_quiescence_seconds=200,
        maximum_selected_rows=1,maximum_matching_cache_rows=25,lock_timeout_ms=1000,statement_timeout_ms=5000,
        legacy_TEST_dispatch_helpers_allowed=False,automatic_retry=False,provider_calls=0,whole_erasure_receipt=False)
    pins=p.get('body_sha256')
    if (p!=expected or _fingerprint(p)!=_fingerprint(expected) or type(pins) is not dict or set(pins)!={'material','reference'}
            or require_pins and any(type(v) is not str or re.fullmatch('[a-f0-9]{64}',v) is None for v in pins.values())
            or not require_pins and any(v is not None for v in pins.values())):
        raise PermissionError('exact public provider-expiry source review required')
    from .app_public_stored_provider_repository import _policy,_profile
    helper=_profile() if source_review else _policy()[0]
    if helper['original_deadline_seconds']!=p['maximum_seconds'] or helper['dispatch_quiescence_seconds']!=p['dispatch_quiescence_seconds']:
        raise PermissionError('same original dispatch deadline and expiry window required')
    return p


def _phase(phase):
    if phase not in ('material','reference'):raise ValueError('fixed public expiry phase required')
    p=policy()
    return dict(p,function=p['functions'][phase],body_sha256=p['body_sha256'][phase])


def _validate(result,p,phase):
    if phase=='material':
        counts={'deleted_material_or_fence_rows','due_rows_before','remaining_due_rows','blocked_due_rows','provider_calls'}
        extra={'scope','oldest_due_at'};deleted,due,remaining,blocked,oldest=('deleted_material_or_fence_rows','due_rows_before','remaining_due_rows','blocked_due_rows','oldest_due_at')
    else:
        counts={'deleted_reference_batches','overdue_rows_before','remaining_overdue_rows','blocked_overdue_rows','provider_calls'}
        extra={'oldest_overdue_at'};deleted,due,remaining,blocked,oldest=('deleted_reference_batches','overdue_rows_before','remaining_overdue_rows','blocked_overdue_rows','oldest_overdue_at')
    flags={'provider_acknowledged','whole_erasure_verified','COMMIT_ACK'}
    if (type(result) is not dict or set(result)!=counts|flags|extra
            or any(type(result[k]) is not int or result[k]<0 for k in counts)
            or any(result[k] is not False for k in flags) or result['provider_calls']!=0
            or result[deleted]>p['maximum_selected_rows'] or result[deleted]>result[due]
            or result[blocked]>result[remaining] or (result[oldest] is None)!=(result[remaining]==0)
            or phase=='material' and result['scope']!='original_login_material_and_matched_journals_only'):
        raise ValueError('bounded non-ACK public expiry result required')
    if result[oldest] is not None:stamp(result[oldest])


def purge_public_provider_expiry(*,operation,clients,phase):
    return execute_deletion_helper(operation=operation,clients=clients,purpose='provider_expiry',
        policy_loader=lambda:_phase(phase),validate_result=lambda result,p:_validate(result,p,phase))


class PublicHourlyExpiryBacklog(RuntimeError):
    """A committed bounded pass retains overdue rows; alarm without replay."""


def run_public_hourly_expiry(*,operation,clients):
    from .app_public_auth_ephemera import policy as auth_policy,purge_public_auth_ephemera
    # Validate every binding before the first phase can commit.
    policy();auth_policy()
    material=purge_public_provider_expiry(operation=operation,clients=clients,phase='material')
    auth=purge_public_auth_ephemera(operation=operation,clients=clients)
    reference=purge_public_provider_expiry(operation=operation,clients=clients,phase='reference')
    remaining=dict(material=material['remaining_due_rows'],nonce=auth['remaining_expired_nonce_rows'],
        counter=auth['remaining_expired_issue_counter_rows'],reference=reference['remaining_overdue_rows'])
    if any(remaining.values()):
        # Safe counts only, no account/subject/token/code/cipher metadata.
        import json
        raise PublicHourlyExpiryBacklog(json.dumps(dict(kind='PUBLIC_HOURLY_EXPIRY_BACKLOG',remaining=remaining,
            material_blocked=material['blocked_due_rows'],reference_blocked=reference['blocked_overdue_rows'],
            COMMIT_ACKs=3,provider_acknowledged=False,whole_deletion_completed=False),sort_keys=True))
    return dict(completed=True,COMMIT_ACKs=3,provider_acknowledged=False,provider_calls=0,whole_deletion_completed=False,
        material=material,auth=auth,reference=reference)
