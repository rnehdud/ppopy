import pytest

from test_kb_atomic_code_policy import local_endpoint, postgres17, scoped_case, review, worker, public_member, public_vault
from test_kb_member_completion import body
from skin_engine.kb_preview import member_rounds


@pytest.mark.usefixtures('postgres17')
@pytest.mark.parametrize('version', ['member-whole-afa-v15', 'member-whole-afa-v16'])
def test_dryness_answers_retry_and_saved_result(local_endpoint, monkeypatch, version):
    _, _, payload, request = local_endpoint
    monkeypatch.setattr(member_rounds, '_new_afa_version', lambda ctx: version)
    payload.update(command='start_afa', context=dict(population='adult', goal='review', concern='dryness', discomfort='none'))
    turn = body(request('intake', payload))
    operation = turn['operation_ref']
    phase, = turn['display']['questions']
    period = next(key for key in phase['options'] if key.endswith('_wash'))
    for path, choice in [('skin.dryness_episode', period), ('method.' + period.split('_')[0] + '.wash_method', 'towel')]:
        assert turn['display']['questions'][0]['path'] == path
        command = dict(command='answer', operation_ref=operation, step=turn['step'], path=path, value=choice)
        turn = body(request('intake', command))
        assert body(request('intake', command)) == turn
    assert not turn['display']['questions']
    saved = body(request('intake', dict(command='finish', operation_ref=operation, step=turn['step'])))
    assert saved['status'] == 'completed'
    assert saved == body(request('read', dict(command='read', operation_ref=operation)))
    assert any(a['action_id'] == 'pat_dry' for a in saved['result']['behavior_guidance']['actions'])
    assert saved['result']['kb_version'] == '0.6.2-draft'
    assert all(a['kb_version'] == '0.6.2-draft' for a in saved['result']['behavior_guidance']['actions'])
