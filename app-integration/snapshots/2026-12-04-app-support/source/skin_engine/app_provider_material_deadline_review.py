"""Pure, unregistered original-purpose deadline proposal; no IO or authority.

Periods are deliberately unset in the workspace policy. A planning result is
neither an owner decision nor permission to delete or call a provider. The SQL
predicate re-evaluates database time rather than trusting a displayed snapshot.
"""
from datetime import datetime,timedelta,timezone
import re

KINDS={'closed_unresolved','unmapped_capture','empty_exchange_fence'}
CAP_KEYS={'closed_unresolved':'closed_unknown_maximum_seconds',
          'unmapped_capture':'unmapped_capture_maximum_seconds',
          'empty_exchange_fence':'empty_exchange_fence_maximum_seconds'}
TIME=re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z')


def policy(value):
    expected=dict(version='1.0.0-review-20261019',scope='unregistered_original_provider_material_deadline_design',
        selected=False,runtime_registered=False,apply_authorized=False,automatic_provider_retry=False,
        original_deadline_extension_allowed=False,provider_ACK_fabricated=False,research_use_allowed=False,
        owner_policy_decision_ref=None,**{k:value.get(k) for k in CAP_KEYS.values()}) if type(value) is dict else None
    if (expected is None or value!=expected or any(type(value[k]) is not type(v) for k,v in expected.items())
            or any(v is not None and (type(v) is not int or not 0<v<=2147483647)
                   for v in (value[k] for k in CAP_KEYS.values()))):
        raise ValueError('unregistered finite original-purpose policy required')
    return value


def cap(value,kind):
    p=policy(value)
    if kind not in KINDS:raise ValueError('one explicit material lifecycle required')
    v=p[CAP_KEYS[kind]]
    if v is None:raise ValueError('maximum period has not been decided; no deadline or authorization inferred')
    return v


def stamp(value):
    if type(value) is not str or TIME.fullmatch(value) is None:raise ValueError('explicit original UTC timestamp required')
    try:return datetime.fromisoformat(value[:-1]+'+00:00')
    except ValueError:raise ValueError('valid original UTC timestamp required') from None


def plan(snapshot,value):
    if (type(snapshot) is not dict or set(snapshot)!={'kind','original_anchor_at','original_expires_at','authority_checked_at'}):
        raise ValueError('only original purpose times and authority observation accepted')
    kind=snapshot['kind'];seconds=cap(value,kind)
    anchor=stamp(snapshot['original_anchor_at']);observed=stamp(snapshot['authority_checked_at'])
    if anchor>observed:raise ValueError('original purpose cannot begin after authority observation')
    deadline=anchor+timedelta(seconds=seconds)
    if kind=='closed_unresolved':
        if snapshot['original_expires_at'] is not None:raise ValueError('closed purpose is anchored to original withdrawal only')
    else:
        expiry=stamp(snapshot['original_expires_at'])
        if not anchor<expiry<=deadline:raise ValueError('original protocol expiry must fit the finite cap; cap is never extended')
    return dict(kind='ORIGINAL_PURPOSE_DEADLINE_ADVISORY_NOT_AUTHORITY',case=kind,
        original_anchor_at=snapshot['original_anchor_at'],maximum_seconds=seconds,
        absolute_deadline=deadline.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z'),
        due_as_of_observation=observed>=deadline,observed_at=snapshot['authority_checked_at'],
        provider_status='unconfirmed',provider_ACK=False,apply_authorized=False,
        runtime_registered=False,whole_erasure_verified=False)


def temporal_guard(value,kind):
    """A predicate only. Original source/account/cipher/event locks stay required."""
    seconds=cap(value,kind)
    interval='make_interval(secs=>CAST(:cap_seconds AS double precision))'
    if kind=='closed_unresolved':
        sql="a.state='WITHDRAWN' AND a.created_at<=a.withdrawn_at AND a.withdrawn_at<=clock_timestamp() AND a.withdrawn_at+"+interval+'<=clock_timestamp()'
    else:
        sql='d.created_at<d.expires_at AND d.expires_at<=d.created_at+'+interval+' AND d.expires_at<=clock_timestamp() AND d.created_at+'+interval+'<=clock_timestamp()'
    return dict(predicate_SQL='('+sql+')',parameters={'cap_seconds':seconds},
        original_anchor_column='a.withdrawn_at' if kind=='closed_unresolved' else 'd.created_at',
        uses_database_clock=True,provider_calls=0,SDK_calls=0,apply_authorized=False,
        insufficient_without_original_source_cipher_event_CAS_and_operator_or_runtime_authority=True)


def dispatch_temporal_guard(value,kind):
    """Time admission only, never permission to retry an uncertain operation.

    A maximum material-retention deadline is not a fresh code-exchange window.
    Capture/fence rows keep their original, possibly shorter protocol expiry.
    State, original source/account, event, cipher CAS and single-dispatch locks
    must still be checked by the real provider adapter before any HTTP call.
    """
    seconds=cap(value,kind)
    interval='make_interval(secs=>CAST(:cap_seconds AS double precision))'
    if kind=='closed_unresolved':
        sql="a.state='WITHDRAWN' AND a.created_at<=a.withdrawn_at AND a.withdrawn_at<=clock_timestamp() AND clock_timestamp()<a.withdrawn_at+"+interval
    else:
        sql='d.created_at<=clock_timestamp() AND d.created_at<d.expires_at AND d.expires_at<=d.created_at+'+interval+' AND clock_timestamp()<d.expires_at AND clock_timestamp()<d.created_at+'+interval
    return dict(predicate_SQL='('+sql+')',parameters={'cap_seconds':seconds},
        original_anchor_column='a.withdrawn_at' if kind=='closed_unresolved' else 'd.created_at',
        original_protocol_expiry_required=kind!='closed_unresolved',uses_database_clock=True,
        original_deadline_extension_allowed=False,automatic_provider_retry=False,
        provider_calls=0,SDK_calls=0,apply_authorized=False,
        insufficient_without_original_source_cipher_event_CAS_and_operator_or_runtime_authority=True)
