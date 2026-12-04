"""Optional Mac-generated explanation in the member's existing encrypted vault."""
import base64
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ..app_owner_review_allowance import owner_review_access
from ..config_loader import load
from ..miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding, _time
from . import member_result
from .app_bridge import canonical, digest
from .member_slm_request import for_member

SCHEMA = 'poppy-member-slm-result-v1'


def worker_policy(ctx):
    policy = load('member_slm_worker')
    if policy.get('enabled') is not True or not owner_review_access(ctx.account, 'routine_review', ctx.now):
        raise PermissionError('Current owner review window required')
    return policy


def _binding(ctx, operation):
    ref = 'sha256:' + digest([SCHEMA, ctx.account, ctx.consent, operation.operation_ref])
    return _issue_server_loop_record_binding(scope='routine_result', record_ref=ref,
        kind=load('app_routine_result')['purpose'], references=(operation.operation_ref,))


def read(ctx, operation):
    binding = _binding(ctx, operation)
    stored = ctx.read_many([binding], allow_missing=True)
    if binding.record_ref not in stored:
        return None
    data = json.loads(stored[binding.record_ref])
    if data['schema'] != SCHEMA or data['operation_ref'] != operation.operation_ref:
        raise ValueError('Original model result required')
    return data


def save(domain, operation, original, result, signature):
    ctx = domain.original
    policy = worker_policy(ctx)
    packet = for_member(domain, operation, original).get('request')
    if packet is None:
        raise PermissionError('Original completed review required')
    if not isinstance(result, dict) or set(result) != {'schema', 'operation_ref', 'request_sha256',
                                                        'model', 'mode', 'text'}:
        raise ValueError('Invalid model result')
    if (result['schema'] != SCHEMA or result['operation_ref'] != operation.operation_ref
            or result['mode'] != packet['mode'] or result['model'] != policy['model']
            or result['request_sha256'] != digest(packet) or not isinstance(result['text'], str)
            or not 1 <= len(result['text'].strip()) <= 4000):
        raise ValueError('Model result does not match the completed review')
    try:
        public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(policy['verification_key_hex']))
        public_key.verify(base64.b64decode(signature, validate=True), canonical(result).encode())
    except (TypeError, ValueError, InvalidSignature) as error:
        raise ValueError('Unverified model result') from error
    existing = read(ctx, operation)
    if existing is not None:
        if existing != result:
            raise ValueError('A different result is already stored for this review')
        return
    from . import member_context, member_completion
    bindings = [member_result.binding(ctx, operation), member_completion._admission(ctx, operation)]
    for source in original['result'].get('context_sources', []):
        bindings.extend(member_context.source_bindings(ctx, source))
    proofs = ctx.record_proofs(list({b.record_ref: b for b in bindings}.values()))
    expiry = min((p['aad'][9] for p in proofs if p['aad'][9] is not None), key=_time, default=None)
    ctx.append(binding=_binding(ctx, operation), plaintext=canonical(result).encode(), existing_expires_at=expiry)
