"""Encrypted history projection with original source lifetime/integrity proofs.

An additive record in the existing personalized-result vault. Existing result
IDs, ciphertext, binding/crypto contracts and SQL grants do not change. The
projection is committed with the result, never written by a list request.
"""
import json
from ..app_quota_operation import require_server_quota_operation_context
from ..config_loader import load
from ..miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding
from .app_bridge import canonical, digest
from . import member_result, member_context

SCHEMA = 'poppy-kb-history-summary-v1'


def binding(ctx, operation):
    operation = require_server_quota_operation_context(operation)
    if operation.feature != 'routine_review':raise ValueError('Routine review required')
    ref = 'sha256:'+digest([SCHEMA,ctx.account,ctx.consent,operation.operation_ref])
    return _issue_server_loop_record_binding(scope='routine_result',record_ref=ref,
        kind=load('app_routine_result')['purpose'],references=(operation.operation_ref,))


def _summary(value):
    if value is not None and (type(value) is not dict or set(value)!={'concern','routine','result'}
            or any(type(v) is not str or len(v)>400 for v in value.values())):
        raise ValueError('Invalid saved history summary')
    return value


def save(ctx, operation, display, *, original_expiry):
    from .member_completion import _admission
    sources=display.get('context_sources',[])
    if type(sources) is not list or len(sources)>member_context.POLICY['max_sources']:
        raise ValueError('Bounded context sources required')
    bindings=[_admission(ctx,operation),member_result.binding(ctx,operation)]
    bindings.extend(b for source in sources for b in member_context.source_bindings(ctx,source))
    # De-duplicate shared source records, retaining their original AAD/expiry.
    bindings=list({b.record_ref:b for b in bindings}.values())
    proofs=ctx.record_proofs(bindings)
    from ..miray_closed_loop_envelope_store_test import _time
    expiries=[p['aad'][9] for p in proofs if p['aad'][9] is not None]
    if original_expiry is not None:expiries.append(original_expiry)
    expiry=min(expiries,key=_time) if expiries else None
    data=dict(schema=SCHEMA,operation_ref=operation.operation_ref,
              summary=_summary(display.get('review_summary')),sources=proofs)
    return ctx.append(binding=binding(ctx,operation),plaintext=canonical(data).encode(),existing_expires_at=expiry)


def read_page(ctx,operations):
    """One projection per result; source bodies never enter this read path."""
    if not operations:return {}
    bindings=[binding(ctx,op) for op in operations]
    stored=ctx.read_many(bindings,allow_missing=True)
    result={};proofs=[]
    for op,b in zip(operations,bindings):
        if b.record_ref not in stored:continue  # Legacy result: explicit fallback.
        data=json.loads(stored[b.record_ref])
        if set(data)!={'schema','operation_ref','summary','sources'} or data['schema']!=SCHEMA or data['operation_ref']!=op.operation_ref:
            raise ValueError('Original saved summary required')
        from .member_completion import _admission
        required={_admission(ctx,op).record_ref,member_result.binding(ctx,op).record_ref}
        if (type(data['sources']) is not list or not 2<=len(data['sources'])<=2+2*member_context.POLICY['max_sources']
                or not required.issubset({p['aad'][1] for p in data['sources']})):
            raise ValueError('Original summary dependencies required')
        proofs.extend(data['sources'])
        result[op.operation_ref]=_summary(data['summary'])
    if proofs:
        # Shared ancestors may occur on several rows. Reject conflicting proofs,
        # then one fresh authority check covers the whole bounded page.
        unique={}
        for proof in proofs:
            ref=proof['aad'][1]
            if ref in unique and unique[ref]!=proof:raise PermissionError('Conflicting summary sources')
            unique[ref]=proof
        ctx.validate_record_proofs(list(unique.values()))
    return result


def backfill_in_transaction(worker,domain,operation):
    """Explicit maintenance writer; idempotent, no extension/recomputation.

    Run in bounded batches through the existing authenticated write worker.
    Not exposed by member list/read routes. Old records remain readable while
    this optional migration has not yet been run.
    """
    from .member_completion import read_in_transaction
    ctx=domain.original
    if ctx.store.mode!='write':raise PermissionError('Authorized summary migration writer required')
    if ctx._metadata_many([binding(ctx,operation).record_ref]):
        read_page(ctx,[operation])
        return False
    saved=read_in_transaction(worker,domain,operation)
    if saved['status']!='completed':raise ValueError('Completed original result required')
    refs={member_result.binding(ctx,operation).record_ref}
    refs.update(b.record_ref for source in saved['result'].get('context_sources',[])
                for b in member_context.source_bindings(ctx,source))
    metadata=ctx._metadata_many(sorted(refs))
    if len(metadata)!=len(refs):raise PermissionError('Original result and sources required')
    from ..miray_closed_loop_envelope_store_test import _time
    expiries=[row['delete_after'] for row in metadata if row['delete_after'] is not None]
    save(ctx,operation,saved['result'],original_expiry=min(expiries,key=_time) if expiries else None)
    return True
