"""Opt-in authenticated agent continuation; existing vault owns all session state.

Model I/O runs outside DB locks. The host re-reads source/consent/portfolio and
performs session CAS before saving. Nothing trusts client-supplied field context.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

from ..config_loader import load
from ..miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding
from .app_bridge import canonical, digest
from .member_completion import _portfolio, read_in_transaction
from . import member_result

SCHEMA = 'ppopy-member-agent-v1'


class AgentUnavailable(RuntimeError):
    pass


def prepare_model(base_url, key, model, seconds):
    """Follow Modal's result redirects only on the same origin, within one deadline."""
    from time import monotonic
    from urllib.error import HTTPError
    from urllib.parse import urljoin, urlsplit
    from urllib.request import Request, HTTPRedirectHandler, build_opener
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    transport = build_opener(NoRedirect())
    url = base_url.rstrip('/') + '/models'
    origin = urlsplit(url)
    deadline = monotonic() + seconds
    try:
        for _ in range(6):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError()
            try:
                with transport.open(Request(url, headers={'Authorization': 'Bearer ' + key}), timeout=remaining) as response:
                    raw = response.read(1024 * 1024 + 1)
                if len(raw) > 1024 * 1024 or monotonic() > deadline:
                    raise ValueError('Preparation bound exceeded')
                models = json.loads(raw)
                if model not in {m['id'] for m in models['data']}:
                    raise ValueError('Pinned model missing')
                return
            except HTTPError as error:
                if error.code != 303:
                    raise
                target = urljoin(url, error.headers.get('Location', ''))
                other = urlsplit(target)
                if (other.scheme, other.netloc, other.path) != (origin.scheme, origin.netloc, origin.path):
                    raise ValueError('Unexpected model redirect')
                url = target
        raise TimeoutError()
    except Exception:
        raise AgentUnavailable('Model preparation unavailable') from None


def policy(ctx):
    from ..app_owner_review_allowance import owner_review_access
    config = load('member_agent')
    if (config.get('enabled') is not True or config.get('schema') != SCHEMA
            or not owner_review_access(ctx.account, 'routine_review', ctx.now)):
        raise PermissionError('Agent owner review is not enabled')
    return config


def binding(ctx, operation, step):
    ref = 'sha256:' + digest([SCHEMA, ctx.account, ctx.consent, operation.operation_ref, step])
    return _issue_server_loop_record_binding(scope='routine_result', record_ref=ref,
        kind=load('app_routine_result')['purpose'], references=(operation.operation_ref,))


def latest(ctx, operation):
    config = policy(ctx)
    bindings = [binding(ctx, operation, n) for n in range(config['maximum_turns'])]
    rows = ctx.query('''SELECT record_ref FROM care_sensitive.app_history_record
        WHERE account_ref=:account AND consent_ref=:consent
          AND record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb)))''',
        dict(account=ctx.account, consent=ctx.consent, refs=canonical([b.record_ref for b in bindings])))
    refs = {row['record_ref'] for row in rows}
    if not refs:
        return None
    if refs != {b.record_ref for b in bindings[:len(refs)]}:
        raise ValueError('Original contiguous agent history required')
    selected = bindings[len(refs)-1]
    record = json.loads(member_result.display_bytes(ctx.read_many([selected])[selected.record_ref]))
    if (record.get('schema') != SCHEMA or record.get('step') != len(refs)-1
            or record.get('operation_ref') != operation.operation_ref):
        raise ValueError('Original agent history required')
    return record


def capture(worker, domain, operation, bridge):
    ctx = domain.original
    policy(ctx)
    original = read_in_transaction(worker, domain, operation)
    if original.get('status') != 'completed':
        raise ValueError('Completed review required')
    result = original['result']
    plan = result.get('recommendation_plan') or {}
    context = plan.get('context')
    if not context or context.get('schema') != 'poppy-context-v2' or plan['basis']['context_sha256'] != digest(context):
        raise ValueError('Saved fact context required')
    from . import member_rounds
    turn_index = member_rounds._latest(ctx, operation)
    if turn_index < 0:
        raise ValueError('Original completed turn required')
    turn = member_rounds._read(ctx, member_rounds._binding(ctx, operation, turn_index))
    admitted = turn['admitted']
    if admitted['result_digest'] != digest(result):
        raise ValueError('Original result receipt required')
    portfolio = _portfolio(ctx)
    if (portfolio['revision'] != admitted['portfolio_revision']
            or digest(portfolio['portfolio']) != admitted['portfolio_hash']):
        from .member_rounds import StaleReview
        raise StaleReview('루틴이 바뀌었어요. 현재 루틴으로 다시 점검해 주세요.')
    # Use only a matching server catalog version. The bridge represents missing
    # or stale products as unverified instead of borrowing today's formulation.
    catalog = {r['product_id']: deepcopy(bridge.engine.catalog[r['product_id']])
               for r in context['routine'] if r['product_id'] in bridge.engine.catalog
               and bridge.engine.catalog[r['product_id']]['version'] == r['product_version']}
    rid = 'member-' + digest([ctx.account, ctx.consent, operation.operation_ref])
    # Full context goes only to the pure factual adapter. Plan judgments never
    # enter the SLM wire; the source digest remains in the encrypted host record.
    payload = {'request_id': rid, 'context_as_of': ctx.now.isoformat(),
               'field_context': deepcopy(context),
               'draft': {'portfolio_revision': portfolio['revision']}}
    goal = admitted.get('replay', {}).get('input', {}).get('context', {}).get('goal')
    if goal in {'review', 'comfort', 'combination', 'detail'}:
        payload['goal'] = goal
    payload['field_context']['portfolio_revision'] = portfolio['revision']
    previous = latest(ctx, operation)
    from .member_slm_request import from_saved_result
    return {'payload': payload, 'catalog': catalog, 'source_sha256': digest(result),
            'portfolio_sha256': digest(portfolio), 'previous': previous,
            'must_hold': from_saved_result(result)['mode'] == 'hold',
            'expiry': ctx.original_deadline(member_result.binding(ctx, operation))}


def invoke(packet):
    config = load('member_agent')
    root = Path(os.environ.get('PPOPY_AGENT_ROOT',
        str(Path(__file__).resolve().parents[2] / 'ppopy_agent_runtime'))).resolve()
    script = root / 'tools/ios_lambda_runtime.py'
    if not script.is_file():
        raise AgentUnavailable('Agent runtime is not installed')
    env = dict(os.environ)
    env['PPOPY_INFERENCE_BACKEND'] = 'openai'
    env['PPOPY_SLM_MODEL'] = config['solution_model']
    env['PPOPY_DAILY_SLM_MODEL'] = config['daily_model']
    env.pop('PYTHONPATH', None)
    env.pop('PYTHONHOME', None)
    # A local private file is optional; Lambda uses server environment/secrets.
    if env.get('PPOPY_SERVING_CONFIG'):
        serving = json.loads(Path(env['PPOPY_SERVING_CONFIG']).read_text())
        for stage, prefix in [('solution', 'PPOPY_SLM_'), ('daily', 'PPOPY_DAILY_SLM_')]:
            if serving[stage]['model'] != env[prefix + 'MODEL']:
                raise ValueError('Pinned model mismatch')
            env[prefix + 'BASE_URL'] = serving[stage]['base_url']
            env[prefix + 'API_KEY'] = serving['api_key']
    for prefix in ('PPOPY_SLM_', 'PPOPY_DAILY_SLM_'):
        from urllib.parse import urlsplit
        url = urlsplit(env.get(prefix + 'BASE_URL', ''))
        if (url.scheme != 'https' or not url.hostname or url.username or url.password
                or url.query or url.fragment or not env.get(prefix + 'API_KEY')):
            raise ValueError('Private HTTPS model binding required')
    if config.get('async', {}).get('enabled'):
        env['PPOPY_AGENT_SLM_TIMEOUT_SECONDS'] = str(config['async']['generation_seconds'])
        env['PPOPY_AGENT_EXECUTION_TIMEOUT_SECONDS'] = str(config['async']['execution_seconds'])
        prefix = 'PPOPY_DAILY_SLM_' if packet['action'] == 'daily' else 'PPOPY_SLM_'
        prepare_model(env[prefix + 'BASE_URL'], env[prefix + 'API_KEY'], env[prefix + 'MODEL'], config['async']['cold_start_seconds'])
    try:
        result = subprocess.run([env.get('PPOPY_AGENT_PYTHON', sys.executable), str(script)],
            input=canonical(packet), text=True, capture_output=True, cwd=root, env=env,
            timeout=config['async']['process_seconds'] if config.get('async', {}).get('enabled') else config['timeout_seconds'], check=False)
        if result.returncode or len(result.stdout.encode()) > 2 * 1024 * 1024:
            raise AgentUnavailable('Agent unavailable')
        response = json.loads(result.stdout)
        if not isinstance(response, dict) or 'error' in response:
            raise AgentUnavailable('Agent unavailable')
        return response
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as error:
        raise AgentUnavailable('Agent unavailable') from error


def view(record):
    if record is None:
        return {'status': 'not_started', 'step': -1}
    result = {'status': 'agent_result', 'step': record['step'],
              'response': record['output']['response'], 'proposal': record['output']['proposal']}
    if record.get('daily') is not None:
        result['daily'] = record['daily']
    if record.get('daily_check') is not None:
        result['daily_check'] = record['daily_check']
    return result


def run(worker, bound, operation, bridge, expected_step, selection=None, *, daily=False, source=None):
    from .member_rounds import StaleReview
    first = worker._tx(bound, lambda domain: capture(worker, domain, operation, bridge))
    if source is not None and any(first[k] != source[k] for k in ('source_sha256', 'portfolio_sha256')):
        raise StaleReview('점검 또는 루틴이 바뀌었어요.')
    old = first['previous']
    step = old['step'] if old else -1
    if type(expected_step) is not int or expected_step != step:
        raise StaleReview('점검 안내가 바뀌었어요. 다시 불러와 주세요.')
    if step + 1 >= load('member_agent')['maximum_turns']:
        raise ValueError('Agent turn limit reached')
    if daily and (old is None or old['output']['response']['status'] != 'completed'):
        raise ValueError('Completed solution required')
    if not daily and old is not None and old['output']['response']['status'] != 'awaiting_user':
        return view(old)  # Reopening/retry never regenerates a completed solution.
    packet = {'action': 'daily' if daily else 'turn', 'request_id': first['payload']['request_id']}
    if old is None:
        if selection is not None:
            raise ValueError('No pending question')
        packet.update(payload=first['payload'], catalog=first['catalog'])
    else:
        packet['state'] = old['output']['state']
        if not daily:
            packet['selection'] = selection
    if first['must_hold']:
        if daily:
            raise ValueError('Safety or unanswered review is held')
        output = {'response': {'request_id': packet['request_id'], 'status': 'held',
            'message': '안전 확인이나 아직 확인하지 않은 항목이 남아 있어요. 기존 점검 안내를 먼저 확인해 주세요.',
            'questions': [], 'evidence_refs': [], 'fallback_used': False},
            'state': {'request_id': packet['request_id']}, 'proposal': None}
    else:
        output = invoke(packet)  # No DB locks across RAG/model/network I/O.

    def save(domain):
        current = capture(worker, domain, operation, bridge)
        if (current['source_sha256'] != first['source_sha256']
                or current['portfolio_sha256'] != first['portfolio_sha256']
                or current['previous'] != old):
            raise StaleReview('점검 또는 루틴이 바뀌었어요.')
        if daily:
            stored_output = old['output']
            daily_output = output['daily']
        else:
            if (set(output) != {'response', 'state', 'proposal'}
                    or output['response']['request_id'] != packet['request_id']
                    or output['response']['status'] not in ('completed', 'held', 'awaiting_user')
                    or output['state']['request_id'] != packet['request_id']):
                raise ValueError('Invalid agent response')
            if output['response']['status'] != 'completed':
                output['proposal'] = None
            stored_output, daily_output = output, None
        record = {'schema': SCHEMA, 'operation_ref': operation.operation_ref, 'step': step + 1,
                  'source_sha256': first['source_sha256'], 'portfolio_sha256': first['portfolio_sha256'],
                  'output': stored_output, 'daily': daily_output}
        if old and old.get('daily_answers'):
            record['daily_answers'] = deepcopy(old['daily_answers'])
        domain.original.append(binding=binding(domain.original, operation, step + 1),
            plaintext=member_result.stored_bytes(canonical(record).encode()), existing_expires_at=current['expiry'])
        return view(record)
    return worker._tx(bound, save)
