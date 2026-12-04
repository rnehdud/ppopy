from test_kb_atomic_code_policy import local_endpoint, scoped_case, review, worker, public_vault, public_member, postgres17
from test_kb_member_completion import body
from copy import deepcopy
import json
import pytest

pytestmark = pytest.mark.usefixtures('postgres17')


def enabled(local_endpoint, monkeypatch):
    from skin_engine import app_owner_review_allowance
    from skin_engine.kb_preview import member_agent, member_http, member_rounds, member_afa
    monkeypatch.setattr(app_owner_review_allowance, 'owner_review_access', lambda *args: True)
    original = member_http.load
    config = {**original('member_agent'), 'enabled': True}
    for mod in (member_http, member_agent):
        monkeypatch.setattr(mod, 'load', lambda name: config if name == 'member_agent' else original(name))
    monkeypatch.setattr(member_rounds, '_new_afa_version', lambda ctx: member_afa.CARE_ADAPTIVE_VERSION)
    h, bridge, p, request = local_endpoint
    from skin_engine.kb_preview import member_agent_approval
    approval_load = member_agent_approval.load
    monkeypatch.setattr(member_agent_approval,'load',lambda name:h.configs[name] if name in h.configs else approval_load(name))
    from pathlib import Path
    from tools.p3_a04_migration import split_sql_statements
    migration = (Path(__file__).resolve().parents[1]/'db/app/0105_app_agent_routine_patch_review.sql').read_text()
    for sql in split_sql_statements(migration):
        h.db.execute(sql)
    p.update(command='start_afa', context={'population':'adult','goal':'review','discomfort':'unknown','concern':'unknown'})
    turn = body(request('intake', p)); op = turn['operation_ref']
    for _ in range(35):
        if not turn['display']['questions']: break
        q = turn['display']['questions'][0]
        choice = 'ordinary' if 'ordinary' in q['options'] else 'skipped'
        turn = body(request('intake', dict(command='answer',operation_ref=op,step=turn['step'],path=q['path'],value=choice)))
    saved = body(request('intake', dict(command='finish', operation_ref=op, step=turn['step'])))
    assert saved['status'] == 'completed' and saved['agent_available'] is True
    return h, bridge, request, op


def stub(packet):
    rows = []
    for r in packet['payload']['field_context']['routine']:
        rows.append(dict(row_id=r['row_id'], product_id=r['product_id'], product_version=r['product_version'],
                         name=packet['catalog'][r['product_id']]['name'], schedule=r['schedule'],
                         site=r['site'], frequency=r['frequency']['raw_value'], order=None, paused=False))
    return {'response':dict(request_id=packet['request_id'],status='completed',message='합성 안내',questions=[]),
            'state':dict(request_id=packet['request_id']),
            'proposal':dict(request_id=packet['request_id'],expected_revision=packet['payload']['draft']['portfolio_revision'],routine=rows)}


def test_hold_never_calls_model_and_cannot_propose(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_agent, member_slm_request
    h, bridge, request, op = enabled(local_endpoint, monkeypatch)
    monkeypatch.setattr(member_slm_request, 'from_saved_result', lambda r: {'mode':'hold'})
    monkeypatch.setattr(member_agent, 'invoke', lambda packet: pytest.fail('Held source called a model'))
    start = dict(command='agent_turn', operation_ref=op, expected_step=-1, selection=None)
    value = body(request('intake', start))
    assert value['response']['status'] == 'held' and value['proposal'] is None
    assert body(request('read', dict(command='agent_result',operation_ref=op))) == value
    assert request('intake',dict(command='agent_proposal',operation_ref=op,approved_changes=[dict(action='pause',row_id='r1')]))['statusCode'] == 409


def test_approval_transaction_cas_audit_replay_and_rollback(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_agent, member_slm_request
    from skin_engine import miray_closed_loop_envelope_store_test as store
    h, bridge, request, op = enabled(local_endpoint, monkeypatch)
    # This test isolates the trusted generation boundary; guardrails are covered
    # by the real team runtime tests, and source HOLD has its own test above.
    monkeypatch.setattr(member_slm_request, 'from_saved_result', lambda r: {'mode':'solution'})
    monkeypatch.setattr(member_agent, 'invoke', stub)
    result = body(request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None)))
    assert result['step'] == 0 and result['response']['status'] == 'completed'
    assert body(request('read',dict(command='agent_result',operation_ref=op))) == result
    assert request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None))['statusCode'] == 409
    row = result['proposal']['routine'][0]
    proposed = body(request('intake',dict(command='agent_proposal',operation_ref=op,
        approved_changes=[dict(action='pause',row_id=row['row_id'])])))
    payload = proposed['aws_handoff_payload']
    cmd = dict(command='agent_approve',operation_ref=op,aws_handoff_payload=payload)
    bad = deepcopy(cmd); bad['aws_handoff_payload']['explicit_user_approval'] = 1
    assert request('intake',bad)['statusCode'] == 422
    before = h.db.execute('SELECT revision,payload FROM service.app_routine_portfolio').fetchone()
    # Audit failure must roll the portfolio back in the very same transaction.
    transaction_type = None
    for item in vars(store).values():
        if isinstance(item,type) and 'append' in item.__dict__: transaction_type=item;break
    assert transaction_type is not None
    with monkeypatch.context() as patch:
        patch.setattr(transaction_type,'append',lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('synthetic audit failure')))
        assert request('intake',cmd)['statusCode'] != 200
    assert h.db.execute('SELECT revision,payload FROM service.app_routine_portfolio').fetchone() == before
    receipt = body(request('intake',cmd))
    assert receipt == {'status':'routine_updated','revision':before['revision']+1,'saved':True}
    assert body(request('intake',cmd)) == receipt
    after = h.db.execute('SELECT revision,payload FROM service.app_routine_portfolio').fetchone()
    assert after['revision'] == before['revision']+1
    assert len(after['payload']['products']) == len(before['payload']['products'])
    assert all(row['product_id'] not in after['payload']['periods'][s] for s in ('am','pm'))
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_agent_routine_patch').fetchone()['n'] == 1
    assert h.db.execute("SELECT has_table_privilege('miray_app_loop_envelope_writer','service.app_routine_portfolio','UPDATE') AS allowed").fetchone()['allowed'] is False


def test_portfolio_change_during_model_call_discards_response(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_agent, member_slm_request
    h, bridge, request, op = enabled(local_endpoint, monkeypatch)
    monkeypatch.setattr(member_slm_request, 'from_saved_result', lambda r: {'mode':'solution'})
    def changed(packet):
        h.db.execute('UPDATE service.app_routine_portfolio SET revision=revision+1')
        return stub(packet)
    monkeypatch.setattr(member_agent, 'invoke', changed)
    result=request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None))
    assert result['statusCode'] == 409
    assert body(request('read',dict(command='agent_result',operation_ref=op))) == {'status':'not_started','step':-1}


def test_owner_grant_revoked_during_model_call_discards_response(local_endpoint, monkeypatch):
    from skin_engine.kb_preview import member_agent, member_slm_request
    from skin_engine import app_owner_review_allowance
    h, bridge, request, op = enabled(local_endpoint, monkeypatch)
    monkeypatch.setattr(member_slm_request, 'from_saved_result', lambda r: {'mode':'solution'})
    def revoked(packet):
        monkeypatch.setattr(app_owner_review_allowance, 'owner_review_access', lambda *args:False)
        return stub(packet)
    monkeypatch.setattr(member_agent, 'invoke', revoked)
    result=request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None))
    assert result['statusCode'] != 200 and '합성 안내' not in result['body']
    monkeypatch.setattr(app_owner_review_allowance, 'owner_review_access', lambda *args:True)
    assert body(request('read',dict(command='agent_result',operation_ref=op))) == {'status':'not_started','step':-1}
