"""Deferring only the isolation SET proof never admits unverified data or commit."""
import pytest

from test_app_public_data_api import setup, Client
from skin_engine.app_public_data_api import PublicRequestDataApi, PublicDatabaseUnavailable, _PROBE


@pytest.mark.parametrize('isolation', [
    'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ',
    'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY',
])
@pytest.mark.parametrize('next_step', ['read', 'write', 'commit'])
def test_setup_proves_origin_before_first_business_action(monkeypatch, tmp_path, isolation, next_step):
    policy, _, lease = setup(monkeypatch, tmp_path)
    client = Client(policy)
    db = PublicRequestDataApi(client, operation=lease, purpose='account')
    tx = db.begin()
    db.execute(isolation, transaction_id=tx)
    assert [kwargs.get('sql') for _, kwargs in client.calls] == [None, isolation]
    client.bad_origin = True
    sql = 'SELECT sensitive_payload' if next_step == 'read' else 'UPDATE service.example SET value=1'
    with pytest.raises(PublicDatabaseUnavailable):
        if next_step == 'commit':
            db.commit(tx)
        else:
            db.execute(sql, transaction_id=tx)
    assert client.calls[-1][1]['sql'] == _PROBE
    assert not any(name == 'commit' or kwargs.get('sql') == sql for name, kwargs in client.calls)
    db.rollback(tx)
    assert client.calls[-1][0] == 'rollback'


def test_setup_is_first_only_and_does_not_cache_origin(monkeypatch, tmp_path):
    policy, _, lease = setup(monkeypatch, tmp_path)
    client = Client(policy)
    db = PublicRequestDataApi(client, operation=lease, purpose='account')
    tx = db.begin()
    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ', transaction_id=tx)
    db.execute('SELECT 1', transaction_id=tx)
    calls = len(client.calls)
    with pytest.raises(ValueError, match='first statement'):
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ', transaction_id=tx)
    assert len(client.calls) == calls
    client.bad_origin = True
    with pytest.raises(PublicDatabaseUnavailable):
        db.execute('SELECT sensitive_payload', transaction_id=tx)
    assert client.calls[-1][1]['sql'] == _PROBE
    db.rollback(tx)


def test_setup_failure_quarantines_without_followup(monkeypatch, tmp_path):
    policy, _, lease = setup(monkeypatch, tmp_path)
    client = Client(policy)
    db = PublicRequestDataApi(client, operation=lease, purpose='account')
    tx = db.begin()
    original = client.execute_statement
    def lost(**kwargs):
        original(**kwargs)
        raise TimeoutError('synthetic setup ACK loss')
    monkeypatch.setattr(client, 'execute_statement', lost)
    with pytest.raises(RuntimeError):
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ', transaction_id=tx)
    calls = len(client.calls)
    for action in (lambda: db.execute('SELECT 1', transaction_id=tx),
                   lambda: db.commit(tx), lambda: db.rollback(tx)):
        with pytest.raises(RuntimeError):
            action()
    assert len(client.calls) == calls
