"""Real PG17: local code policy is atomic; external selection remains separate."""
import json
import pytest
from test_kb_latency_profile import scoped_case, review, worker, public_vault, public_member
from test_kb_member_completion import body
from poppy_postgres17 import postgres17
from skin_engine.kb_preview import member_rounds as rounds, member_completion as completion
from skin_engine.kb_preview.dialogue import CodePolicyChoice

pytestmark = pytest.mark.usefixtures('postgres17')

@pytest.fixture
def local_endpoint(scoped_case):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers, event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.member_http import compose_kb_member_routes, KbMemberCandidateDispatcher
    h, bridge, _, _, payload, _ = scoped_case
    payload['context']['population'] = 'adult'
    runtime = issue(h.environment)
    app = KbMemberCandidateDispatcher(context=runtime, routes={**handlers(lambda *_: None),
        **compose_kb_member_routes(context=runtime,
            client_factory=lambda name: h.kms if name == 'kms' else h.rds,
            bridge=bridge, model=CodePolicyChoice())})
    def request(channel, data, *, accept=None):
        e = event('POST', '/api/v1/app/kb/' + channel,
                  json.dumps({'version': 'poppy-kb-member-v1', **data}))
        e['headers'] = {'content-type': 'application/json', 'authorization': 'Bearer ' + TOKEN}
        if accept is not None:
            e['headers']['accept'] = accept
        return app.dispatch(e)
    return h, bridge, payload, request

def test_local_replay_does_not_create_selection_or_duplicate_turn(local_endpoint, monkeypatch):
    h, _, p, request = local_endpoint
    original = rounds._append
    writes = []
    def capture(ctx, binding, data, expiry=None):
        writes.append(data)
        return original(ctx, binding, data, expiry)
    monkeypatch.setattr(rounds, '_append', capture)
    turn = body(request('intake', p))
    assert body(request('intake', p)) == turn
    q = turn['display']['questions'][0]
    answer = dict(command='answer', operation_ref=turn['operation_ref'], step=turn['step'],
                  path=q['path'], value='skipped')
    answered = body(request('intake', answer))
    assert body(request('intake', answer)) == answered
    assert len([w for w in writes if 'step' in w]) == 2
    assert not any('command' in w and 'input_hash' in w for w in writes)
    save = dict(command='finish', operation_ref=turn['operation_ref'], step=answered['step'])
    saved = body(request('intake', save))
    assert body(request('intake', save)) == saved
    assert saved['result'] == answered['display']
    assert h.db.execute("SELECT status FROM service.app_quota_usage").fetchall() == [{'status': 'completed'}]

def test_local_calculation_failure_leaves_no_partial_turn(local_endpoint, monkeypatch):
    _, _, p, request = local_endpoint
    original = rounds._save_turn
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('synthetic local failure after turn write')
    with monkeypatch.context() as patch:
        patch.setattr(rounds, '_save_turn', fail)
        assert request('intake', p)['statusCode'] != 200
    state = body(request('read', dict(command='lookup_start', request_id=p['request_id'])))
    assert state['status'] == 'start_unconfirmed'
    restored = body(request('intake', dict(command='recover_start', operation_ref=state['operation_ref'])))
    assert restored['step'] == 0

def test_failed_atomic_save_rolls_back_admission_and_result(local_endpoint, monkeypatch):
    h, _, p, request = local_endpoint
    turn = body(request('intake', p))
    q = turn['display']['questions'][0]
    turn = body(request('intake', dict(command='answer', operation_ref=turn['operation_ref'],
        step=turn['step'], path=q['path'], value='skipped')))
    before = h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    settle = completion.settle_in_transaction
    def fail(*args):
        settle(*args)
        raise RuntimeError('synthetic save failure before commit')
    with monkeypatch.context() as patch:
        patch.setattr(completion, 'settle_in_transaction', fail)
        assert request('intake', dict(command='finish', operation_ref=turn['operation_ref'], step=turn['step']))['statusCode'] != 200
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n'] == before
    assert h.db.execute('SELECT status FROM service.app_quota_usage').fetchone()['status'] == 'reserved'
    saved = body(request('intake', dict(command='finish', operation_ref=turn['operation_ref'], step=turn['step'])))
    assert saved['status'] == 'completed'

def test_atomic_answer_lost_commit_ack_stops_then_reads_committed_turn(local_endpoint, monkeypatch):
    h, _, p, request = local_endpoint
    turn = body(request('intake', p))
    q = turn['display']['questions'][0]
    answer = dict(command='answer', operation_ref=turn['operation_ref'], step=turn['step'], path=q['path'], value='skipped')
    commit = h.rds.commit_transaction
    def lose(**kwargs):
        commit(**kwargs)
        raise TimeoutError('synthetic lost ACK')
    offset = len(h.rds.calls)
    with monkeypatch.context() as patch:
        patch.setattr(h.rds, 'commit_transaction', lose)
        assert request('intake', answer)['statusCode'] != 200
    assert h.rds.calls[offset:][-1][0] == 'commit'
    current = body(request('read', dict(command='session', operation_ref=turn['operation_ref'])))
    assert current['step'] == turn['step'] + 1
    assert body(request('intake', answer)) == current

def test_local_policy_cannot_publish_after_locked_bearer_deadline(local_endpoint, monkeypatch):
    import time
    from skin_engine.miray_closed_loop_envelope_store_test import LockBoundLoopBearerVerifier
    _, _, p, request = local_endpoint
    assess = rounds._assess
    verify = LockBoundLoopBearerVerifier.verify_for_member_login
    calculated = []
    def calculated_then_expired(*args, **kwargs):
        result = assess(*args, **kwargs)
        calculated.append(True)
        return result
    def expire(self, token):
        if calculated and self._locked is not None:
            ctx, original, participant, _ = self._locked
            self._locked = (ctx, original, participant, time.monotonic() - 1)
        return verify(self, token)
    with monkeypatch.context() as patch:
        patch.setattr(rounds, '_assess', calculated_then_expired)
        patch.setattr(LockBoundLoopBearerVerifier, 'verify_for_member_login', expire)
        response = request('intake', p)
        assert calculated and response['statusCode'] != 200
        assert 'display' not in response['body']
    restored = body(request('read', dict(command='lookup_start', request_id=p['request_id'])))
    assert restored['status'] == 'start_unconfirmed'


def test_candidate_corrected_result_reopened_through_member_http(local_endpoint, monkeypatch):
    # This is the pre-clarity v9 replay fixture; v11/v12 split safety questions
    # are independently exercised by test_kb_question_clarity.
    monkeypatch.setattr(rounds, '_new_afa_version', lambda ctx:'member-whole-afa-v9')
    _, _, payload, request = local_endpoint
    payload.update(command='start_afa')
    payload['context'].update(discomfort='current', concern='recent_breakout')
    turn = body(request('intake', payload))
    operation = turn['operation_ref']

    def answer(current, path, value):
        return body(request('intake', dict(command='answer', operation_ref=operation,
            step=current['step'], path=path, value=value)))

    assert turn['display']['questions'][0]['path'] == 'safety'
    turn = answer(turn, 'safety', 'ordinary')
    assert turn['display']['questions'][0]['path'] == 'breakout_focus'
    turn = answer(turn, 'breakout_focus', 'mismatch')
    assert 'edit_current_schedule' in [a['action_id'] for a in turn['display']['behavior_guidance']['actions']]
    revised = answer(turn, 'breakout_focus', 'done')
    actions = [a['action_id'] for a in revised['display']['behavior_guidance']['actions']]
    assert 'breakout_basic' in actions and 'edit_current_schedule' not in actions
    finish = dict(command='finish', operation_ref=operation, step=revised['step'])
    saved = body(request('intake', finish))
    assert saved == body(request('intake', finish))
    reopened = body(request('read', dict(command='read', operation_ref=operation)))
    assert reopened == saved and saved['result'] == revised['display']


@pytest.mark.parametrize('legacy', [False, True])
def test_afa_turn_storage_replays_original_answers_and_rejects_drift(local_endpoint, monkeypatch, legacy):
    monkeypatch.setattr(rounds, '_new_afa_version', lambda ctx:'member-whole-afa-v9')
    h, _, p, request = local_endpoint
    p.update(command='start_afa')
    p['context'].update(discomfort='current', concern='recent_breakout')
    append = rounds._append
    turns = []
    def capture(ctx, binding, data, expiry=None):
        if 'step' in data:
            turns.append(data)
        return append(ctx, binding, data, expiry)
    monkeypatch.setattr(rounds, '_append', capture)
    if legacy:
        from skin_engine.miray_closed_loop_envelope_store_test import _Transaction
        seal = _Transaction.seal_review_session
        def old_root(ctx, binding, plaintext, original_expiry):
            root = json.loads(plaintext)
            root.pop('portfolio_stamp')
            return seal(ctx, binding, json.dumps(root).encode(), original_expiry)
        monkeypatch.setattr(_Transaction, 'seal_review_session', old_root)
    turn = body(request('intake', p))
    answer = dict(command='answer', operation_ref=turn['operation_ref'], step=0, path='safety', value='ordinary')
    updated = body(request('intake', answer))
    assert body(request('read', dict(command='session', operation_ref=turn['operation_ref']))) == updated
    assert body(request('intake', answer)) == updated
    assert len(turns) == 2
    assert all(('input' in item['admitted']['replay']) == legacy for item in turns)
    if not legacy:
        assert turns[1]['afa_turn_v1']['history'] == [['safety', 'ordinary']]
    before = h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()
    h.db.execute("""UPDATE service.app_routine_portfolio SET payload =
        jsonb_set(payload, '{products,0,frequency}', to_jsonb('2'::text))""")
    stale = request('intake', dict(command='answer', operation_ref=turn['operation_ref'], step=1,
                                    path='breakout_focus', value='new'))
    assert stale['statusCode'] == 409
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone() == before
