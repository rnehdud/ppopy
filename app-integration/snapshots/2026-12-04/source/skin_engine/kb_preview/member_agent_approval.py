"""Validate an explicit routine patch against server state; one DB transaction.

Routine removal/pause never deletes an owned product. Existing weekly plans and
independent morning/evening ordering cannot be rewritten by the preview schema.
"""
from copy import deepcopy
import json

from ..app_routine_portfolio import validate_portfolio
from ..config_loader import load
from .app_bridge import canonical, digest
from . import member_agent
from .member_rounds import StaleReview

SCHEMA = 'ppopy-preview-routine-patch-v1'
ACTIONS = {'keep', 'update', 'pause', 'add', 'remove'}
SCHEDULES = {'morning': ('am',), 'evening': ('pm',), 'both': ('am', 'pm')}
FREQUENCIES = {str(n) for n in range(8)} | {'unknown', 'regular', 'occasional'}


def make_patch(proposal, changes, catalog):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 24:
        raise ValueError('Choose one or more changes')
    rows = {row['row_id']: row for row in proposal['routine']}
    seen, diff = set(), []
    product_ids = {row['product_id'] for row in rows.values()}
    for change in changes:
        if (not isinstance(change, dict) or set(change) - {'action', 'row_id', 'product_id', 'schedule', 'frequency'}
                or not {'action', 'row_id'} <= set(change) or change['action'] not in ACTIONS
                or not isinstance(change['row_id'], str) or not 1 <= len(change['row_id']) <= 120
                or change['row_id'] in seen):
            raise ValueError('Invalid routine change')
        seen.add(change['row_id'])
        action, old = change['action'], rows.get(change['row_id'])
        if action == 'add':
            product = catalog.get(change.get('product_id'))
            if old is not None or product is None or change.get('schedule') not in SCHEDULES or change.get('frequency') not in FREQUENCIES:
                raise ValueError('New catalog product and schedule required')
            if change['product_id'] in product_ids:
                raise ValueError('Duplicate routine product')
            product_ids.add(change['product_id'])
            new = dict(row_id=change['row_id'], product_id=change['product_id'], product_version=product['version'],
                       name=product['name'], schedule=change['schedule'], frequency=change['frequency'],
                       site='unknown', order=None, paused=False)
        else:
            if old is None or change.get('product_id', old['product_id']) != old['product_id']:
                raise ValueError('Original routine row required')
            new = deepcopy(old)
            if action == 'update':
                if 'schedule' in change:
                    if change['schedule'] not in SCHEDULES: raise ValueError('Invalid schedule')
                    new['schedule'] = change['schedule']
                if 'frequency' in change:
                    if change['frequency'] not in FREQUENCIES and change['frequency'] != old['frequency']: raise ValueError('Invalid frequency')
                    new['frequency'] = change['frequency']
                new['paused'] = False
            else:
                if any(k in change and change[k] != old[k] for k in ('schedule', 'frequency')):
                    raise ValueError('Only update changes schedule or frequency')
                if action == 'pause': new['paused'] = True
                if action == 'remove': new = None
        diff.append(dict(action=action, row_id=change['row_id'], before=deepcopy(old), after=new))
    return dict(schema=SCHEMA, request_id=proposal['request_id'],
                expected_revision=proposal['expected_revision'], explicit_user_approval=True, changes=diff)


def validate_handoff(payload, proposal, catalog):
    if (not isinstance(payload, dict) or set(payload) != {'schema', 'request_id', 'expected_revision', 'explicit_user_approval', 'changes'}
            or payload['schema'] != SCHEMA or payload['explicit_user_approval'] is not True
            or type(payload['expected_revision']) is not int or payload['expected_revision'] < 0
            or payload['request_id'] != proposal['request_id']):
        raise ValueError('Explicit approved handoff required')
    if payload['expected_revision'] != proposal['expected_revision']:
        raise StaleReview('루틴이 바뀌었어요.')
    if not isinstance(payload['changes'], list): raise ValueError('Invalid changes')
    choices = []
    for row in payload['changes']:
        if not isinstance(row, dict) or set(row) != {'action', 'row_id', 'before', 'after'}:
            raise ValueError('Invalid diff')
        choice = {'action': row['action'], 'row_id': row['row_id']}
        if row['action'] in ('update', 'add'):
            if not isinstance(row['after'], dict): raise ValueError('After required')
            choice.update({k: row['after'][k] for k in ('product_id', 'schedule', 'frequency')})
        choices.append(choice)
    expected = make_patch(proposal, choices, catalog)
    if expected != payload:
        raise ValueError('Diff differs from authenticated proposal')
    return expected


def project_portfolio(portfolio, patch, catalog, row_products):
    updated = deepcopy(portfolio)
    products = {p['id']: p for p in updated['products']}
    for change in patch['changes']:
        action, old, new = change['action'], change['before'], change['after']
        row = old or new
        product = catalog.get(row['product_id'])
        if product is None or product['version'] != row['product_version']:
            raise StaleReview('제품 정보가 바뀌었어요. 다시 점검해 주세요.')
        pid = row_products.get(change['row_id'])
        if action == 'add':
            pid = row['product_id']
            if pid not in products:
                item = dict(id=pid, name=product['name'], brand=product.get('brand', ''), option='',
                    evidence_status='review_required', match_source='catalog', frequency='unknown',
                    depletion_status='not_tracking', source_url=None, provenance_hash=None)
                if updated['version'] == '1.3.0': item['category'] = None
                updated['products'].append(item)
                products[pid] = item
        elif pid not in products:
            raise ValueError('Original owned product required')
        if action == 'keep': continue
        if action in ('pause', 'remove'):
            for period in ('am', 'pm'):
                updated['periods'][period] = [v for v in updated['periods'][period] if v != pid]
            updated.get('weekly_plans', {}).pop(pid, None)
            continue
        slots = SCHEDULES[new['schedule']]
        prior_slots = tuple(period for period in ('am', 'pm') if pid in updated['periods'][period])
        plan = updated.get('weekly_plans', {}).get(pid)
        # The handoff has no weekday fields. A frequency count cannot tell us
        # which weekdays to create or change. Require the existing plan editor.
        if plan and (slots != prior_slots or new['frequency'] != old['frequency']):
            raise ValueError('요일 계획이 있는 제품은 루틴 편집에서 요일을 함께 변경해 주세요.')
        frequency = new['frequency']
        changed = old is None or old['schedule'] != new['schedule'] or old['frequency'] != frequency
        if updated['version'] == '1.3.0' and not plan and changed:
            if frequency == '7':
                updated['weekly_plans'][pid] = {'mode':'daily',
                    'am':list(range(1,8)) if 'am' in slots else [],
                    'pm':list(range(1,8)) if 'pm' in slots else []}
            elif frequency == '0':
                slots = ()
            else:
                raise ValueError('주 사용 일수만으로 요일을 정할 수 없어요. 루틴 편집에서 요일을 함께 선택해 주세요.')
        if frequency in ('regular', 'occasional'):
            if old is None or old['frequency'] != frequency:
                raise ValueError('주 사용 일수를 직접 선택해 주세요.')
        else:
            products[pid]['frequency'] = frequency
        for period in ('am', 'pm'):
            values = updated['periods'][period]
            if period not in slots: updated['periods'][period] = [v for v in values if v != pid]
            elif pid not in values: values.append(pid)
    return validate_portfolio(updated)


def prepare(worker, domain, operation, bridge, changes=None, payload=None):
    capture = member_agent.capture(worker, domain, operation, bridge)
    record = capture['previous']
    if record is None or record['output']['response']['status'] != 'completed' or not record['output']['proposal']:
        raise StaleReview('완료된 안내에서만 루틴을 변경할 수 있어요.')
    if record.get('daily_check') is not None or (record.get('daily') is not None
            and record['daily']['recommendation']['status'] != 'completed'):
        raise StaleReview('오늘의 안내에 필요한 확인이 남아 있어 루틴 변경을 보류해요.')
    if record['source_sha256'] != capture['source_sha256'] or record['portfolio_sha256'] != capture['portfolio_sha256']:
        raise StaleReview('점검 기준이 바뀌었어요.')
    proposal = record['output']['proposal']
    catalog = bridge.engine.catalog
    patch = (make_patch(proposal, changes, catalog) if payload is None
             else validate_handoff(payload, proposal, catalog))
    from .member_completion import _portfolio
    envelope = _portfolio(domain.original)
    if envelope['revision'] != patch['expected_revision']:
        raise StaleReview('루틴이 바뀌었어요.')
    draft = bridge.from_portfolio(envelope, date_key=domain.original.now.date().isoformat())
    row_products = {row['id']: product['id'] for row, product in zip(draft['rows'], envelope['portfolio']['products'])}
    updated = project_portfolio(envelope['portfolio'], patch, catalog, row_products)
    return patch, updated, capture['expiry']


def approve(worker, bound, operation, bridge, payload):
    phase = {"value":"read_audit"}
    def transaction(domain):
        ctx = domain.original
        member_agent.policy(ctx)
        audit = member_agent.binding(ctx, operation, 'approval')
        previous = ctx.read_many([audit], allow_missing=True)
        if audit.record_ref in previous:
            receipt = json.loads(previous[audit.record_ref])
            if receipt['payload_sha256'] != digest(payload):
                raise StaleReview('이미 다른 변경을 저장한 점검이에요.')
            return receipt['response']
        phase["value"] = "prepare"
        patch, updated, expiry = prepare(worker, domain, operation, bridge, payload=payload)
        from .member_completion import _portfolio
        from . import member_result
        before = _portfolio(ctx)
        phase["value"] = "read_original"
        original_rows = ctx.query('SELECT payload FROM service.app_routine_portfolio WHERE account_ref=:account', {'account':ctx.account})
        if len(original_rows) != 1:
            raise StaleReview('원래 루틴을 확인하지 못했어요.')
        original_payload = original_rows[0]['payload']
        if isinstance(original_payload,str): original_payload=json.loads(original_payload)
        if validate_portfolio(original_payload) != before['portfolio']:
            raise StaleReview('원래 루틴이 바뀌었어요.')
        response = {'status': 'routine_updated', 'revision': patch['expected_revision'] + 1, 'saved': True}
        receipt = {'payload_sha256': digest(payload), 'patch': patch, 'response': response}
        phase["value"] = "append_audit"
        ctx.append(binding=audit, plaintext=canonical(receipt).encode(), existing_expires_at=expiry)
        notices = load('beta_privacy')['notices']
        phase["value"] = "apply_patch"
        applied = ctx.query('''SELECT service.apply_app_agent_routine_patch(
            :account,CAST(:participant AS uuid),:consent,:audit,:original,:operation,:revision,
            CAST(:before AS jsonb),CAST(:after AS jsonb),:store_hash,:notice,:terms,:general,:sensitive) AS applied''',
            dict(account=ctx.account,participant=ctx.participant,consent=ctx.consent,audit=audit.record_ref,
                 original=member_result.binding(ctx,operation).record_ref,operation=operation.operation_ref,
                 revision=patch['expected_revision'],before=canonical(original_payload),after=canonical(updated),
                 store_hash=ctx.store.digest,notice=load('app_history_consent')['notice']['version'],
                 terms=notices['service_terms']['version'],general=notices['general_personal_information']['version'],
                 sensitive=notices['sensitive_information']['version']))
        phase["value"] = "verify_patch"
        if applied != [{'applied':True}] or _portfolio(ctx) != {'revision':response['revision'],'portfolio':updated}:
            raise StaleReview('루틴 저장 충돌이 발생했어요.')
        phase["value"] = "commit"
        return response
    try:
        return worker._tx(bound, transaction)
    except Exception as error:
        # Finite operational diagnostics only: no account, payload, SQL or error message.
        from ..app_public_data_api import PublicDatabaseOutcomeUnconfirmed
        label = type(error).__name__ if type(error).__name__ in (
            'StaleReview','ValueError','TypeError','KeyError','PermissionError',
            'RuntimeError','PublicDatabaseUnavailable','PublicDatabaseOutcomeUnconfirmed') else 'other'
        event = {'event':'agent_approval_failure','phase':phase['value'],'error':label}
        if isinstance(error, PublicDatabaseOutcomeUnconfirmed):
            event.update(http_status=error.http_status,service_error_code=error.service_error_code,sqlstate=error.sqlstate)
        import logging
        logging.getLogger(__name__).error(json.dumps(event,sort_keys=True))
        raise
