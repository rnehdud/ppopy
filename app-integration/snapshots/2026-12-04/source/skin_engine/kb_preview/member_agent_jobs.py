"""Persisted, encrypted, single-claim agent jobs; no model I/O in HTTP requests.

Queued/claimed/failed records are immutable and inherit the source's expiry.
The Lambda queue carries only the original short-lived member credential and
command identifiers. It cannot extend login, consent, source or owner authority.
"""
from contextvars import ContextVar
from datetime import datetime
import json

from . import member_agent as agent, member_result
from .app_bridge import canonical
from .member_rounds import StaleReview

SOURCE = 'ppopy-member-agent-job-v1'
execution = ContextVar('member_agent_job', default=None)


def _bindings(ctx, op, step):
    return [(attempt, phase, agent.binding(ctx, op, f'job:{step}:{attempt}:{phase}'))
            for attempt in range(agent.policy(ctx)['async']['maximum_attempts'])
            for phase in ('queued', 'claimed', 'failed')]


def _read(ctx, op, step):
    bindings = _bindings(ctx, op, step)
    rows = ctx.query('''SELECT record_ref FROM care_sensitive.app_history_record
        WHERE account_ref=:account AND consent_ref=:consent
        AND record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb)))''',
        dict(account=ctx.account, consent=ctx.consent, refs=canonical([b.record_ref for _, _, b in bindings])))
    refs = {r['record_ref'] for r in rows}
    if not refs:
        return None
    selected = [(a, p, b) for a, p, b in bindings if b.record_ref in refs]
    attempt = max(a for a, _, _ in selected)
    selected = [(a, p, b) for a, p, b in selected if a == attempt]
    values = ctx.read_many([b for _, _, b in selected])
    records = {(a, p): json.loads(member_result.display_bytes(values[b.record_ref])) for a, p, b in selected}
    if (attempt, 'queued') not in records:
        raise ValueError('Original queued job required')
    job = records[attempt, 'queued']
    if job['step'] != step or job['attempt'] != attempt or job['schema'] != SOURCE:
        raise ValueError('Original job identity required')
    failed = (attempt, 'failed') in records
    claim = records.get((attempt, 'claimed'))
    config = agent.policy(ctx)['async']
    since = datetime.fromisoformat((claim or job)['created_at'])
    elapsed = (ctx.now - since).total_seconds()
    expired = elapsed >= config['worker_lease_seconds' if claim else 'queue_lease_seconds']
    return dict(job=job, failed=failed or expired, claimed=claim is not None,
                retryable=attempt + 1 < config['maximum_attempts'])


def _append(ctx, op, step, attempt, phase, value, expiry):
    b = agent.binding(ctx, op, f'job:{step}:{attempt}:{phase}')
    ctx.append(binding=b, plaintext=member_result.stored_bytes(canonical(value).encode()), existing_expires_at=expiry)
    return b.record_ref


def _view(previous, current):
    value = agent.view(previous)
    if current is None:
        return value
    return dict(status='agent_failed' if current['failed'] else 'agent_pending',
                step=value['step'], result=value, retryable=current['failed'] and current['retryable'])


def read(ctx, op):
    previous = agent.latest(ctx, op)
    return _view(previous, _read(ctx, op, previous['step'] if previous else -1))


def enqueue(worker, bound, op, bridge, body):
    def save(domain):
        first = agent.capture(worker, domain, op, bridge)
        ctx, old = domain.original, first['previous']
        step = old['step'] if old else -1
        if type(body['expected_step']) is not int or body['expected_step'] != step:
            raise StaleReview('안내가 바뀌었어요. 다시 불러와 주세요.')
        if step + 1 >= agent.policy(ctx)['maximum_turns']:
            raise ValueError('Turn limit reached')
        current = _read(ctx, op, step)
        if body['command'] == 'agent_retry':
            if not current or not current['failed'] or not current['retryable']:
                raise ValueError('No retryable job')
            command = current['job']['command']
        else:
            command = {k: body[k] for k in ('command', 'expected_step', 'selection') if k in body}
            if current and current['job']['command'] != command:
                raise StaleReview('진행 중인 답변을 먼저 확인해 주세요.')
            if current:
                return _view(old, current), None
        if command['command'] == 'agent_daily':
            if not old or old['output']['response']['status'] != 'completed' or first['must_hold']:
                raise ValueError('Completed solution required')
        elif old and old['output']['response']['status'] != 'awaiting_user':
            return agent.view(old), None
        elif old is None and command.get('selection') is not None:
            raise ValueError('No pending question')
        attempt = current['job']['attempt'] + 1 if current else 0
        job = dict(schema=SOURCE, step=step, attempt=attempt, command=command,
                   source_sha256=first['source_sha256'], portfolio_sha256=first['portfolio_sha256'],
                   created_at=ctx.now.isoformat())
        ref = _append(ctx, op, step, attempt, 'queued', job, first['expiry'])
        return _view(old, dict(failed=False, retryable=True)), ref
    return worker._tx(bound, save)


def wake(client_factory, context, token, op, step, ref):
    # One bounded call after COMMIT. An uncertain ACK is recovered via the
    # persisted lease, never an unbounded retry or a duplicate generation.
    request = dict(rawPath='/api/v1/app/kb/intake', rawQueryString='',
        requestContext={'http': {'method': 'POST'}}, headers={'authorization': 'Bearer ' + token, 'content-type': 'application/json'},
        body=canonical(dict(version='poppy-kb-member-v1', command='agent_execute', operation_ref=op.operation_ref, expected_step=step)))
    payload = canonical(dict(source=SOURCE, job_ref=ref, request=request)).encode()
    try:
        result = client_factory('lambda').invoke(FunctionName=context._function_arn,
            InvocationType='Event', LogType='None', Payload=payload)
        stream = result.get('Payload')
        if stream is not None:
            stream.close()
        return result.get('StatusCode') == 202 and not result.get('FunctionError')
    except Exception:
        return False


def dispatch(event, dispatch_request):
    """Only the direct Lambda event shape reaches the private execution context."""
    if (type(event) is not dict or set(event) != {'source', 'job_ref', 'request'}
            or event['source'] != SOURCE or not isinstance(event['job_ref'], str)):
        raise ValueError('Invalid internal job event')
    request = event['request']
    if (type(request) is not dict or request.get('rawPath') != '/api/v1/app/kb/intake'
            or json.loads(request.get('body', '{}')).get('command') != 'agent_execute'):
        raise ValueError('Fixed internal job command required')
    marker = execution.set(event['job_ref'])
    try:
        result = dispatch_request(request)
        # No answer, personal facts or credential in asynchronous responses/logs.
        return {'statusCode': result['statusCode'], 'body': '{"job":"processed"}'}
    finally:
        execution.reset(marker)


def execute(worker, bound, op, bridge, step):
    ref = execution.get()
    if ref is None:
        raise PermissionError('Internal job execution required')
    def claim(domain):
        first = agent.capture(worker, domain, op, bridge)
        ctx = domain.original
        old = first['previous']
        if (old['step'] if old else -1) != step:
            return None
        current = _read(ctx, op, step)
        if current is None or current['failed'] or current['claimed']:
            return None
        job = current['job']
        if agent.binding(ctx, op, f"job:{step}:{job['attempt']}:queued").record_ref != ref:
            return None
        if any(job[k] != first[k] for k in ('source_sha256', 'portfolio_sha256')):
            raise StaleReview('점검 또는 루틴이 바뀌었어요.')
        _append(ctx, op, step, job['attempt'], 'claimed', {'created_at': ctx.now.isoformat()}, first['expiry'])
        return job, first['expiry']
    claimed = worker._tx(bound, claim)
    if claimed is None:
        return {'status': 'job_already_handled'}
    job, expiry = claimed
    command = job['command']
    try:
        return agent.run(worker, bound, op, bridge, step, command.get('selection'),
                         daily=command['command'] == 'agent_daily', source=job)
    except Exception:
        # Failure records intentionally contain no provider exception or facts.
        def fail(domain):
            ctx = domain.original
            agent.policy(ctx)
            _append(ctx, op, step, job['attempt'], 'failed', {'created_at': ctx.now.isoformat()}, expiry)
        worker._tx(bound, fail)
        return {'status': 'job_failed'}
