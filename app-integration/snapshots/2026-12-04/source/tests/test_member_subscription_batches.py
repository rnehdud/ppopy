"""Quota batches preserve paid ownership, live guards and unknown-ACK handling."""
import json

import pytest

from poppy_postgres17 import postgres17
from test_app_account_postgres import (
    postgres_contract, bind_paid_stream, create_account, quota_operation, NOW,
)
from test_app_quota_status import setup
from test_kb_atomic_code_policy import local_endpoint, scoped_case
from test_kb_member_population_scope import review, worker, public_vault, public_member
from test_kb_member_completion import body
from skin_engine.app_member_quota_queries import MEMBER_SUBSCRIPTIONS_SQL, ACCOUNT_SUBSCRIPTIONS_SQL
from skin_engine.app_public_data_api import PublicRequestDataApi

pytestmark = pytest.mark.usefixtures('postgres17')


@pytest.mark.parametrize('case', ['free', 'paid', 'other_account', 'revoked', 'conflicting'])
def test_batched_status_matches_original_and_reservation_uses_same_plan(postgres_contract, case):
    admin, make, participant, accounts, account, quotas, service = setup(postgres_contract)
    if case == 'other_account':
        other_accounts, other = create_account(make, 'batch-other')
        bind_paid_stream(make, other_accounts, other, 'batch-other-paid')
    elif case != 'free':
        sub = bind_paid_stream(make, accounts, account, 'batch-paid')
        if case == 'revoked':
            admin.execute("UPDATE service.app_subscription_head SET entitlement=jsonb_set(entitlement,'{state}','\"REVOKED\"') WHERE subscription_ref=%s", (sub,))
        elif case == 'conflicting':
            bind_paid_stream(make, accounts, account, 'batch-conflicting-paid')
    args = dict(account_ref=account, participant=participant, now=NOW)
    if case == 'conflicting':
        for batches in (False, True):
            quotas._batch_reads = batches
            with pytest.raises(ValueError, match='multiple active paid subscriptions'):
                quotas.read_status(**args)
        assert admin.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n'] == 0
        return
    before = quotas.read_status(**args)
    quotas._batch_reads = True
    assert quotas.read_status(**args) == before
    reserved = service.reserve_for_participant(participant=participant,
        operation=quota_operation('batch-reserve', 'routine_review'))
    assert reserved['plan'] == before['plan']
    assert reserved['dispatch'] is True
    after = quotas.read_status(**args)
    assert after['features'][1]['used'] == 1
    assert after['features'][1]['pending'] == 1


def test_public_start_uses_both_batches_without_changing_replay(local_endpoint):
    h, _, payload, request = local_endpoint
    started = body(request('intake', payload))
    sql = [kw['sql'] for method, kw in h.rds.calls if method == 'execute']
    assert any(MEMBER_SUBSCRIPTIONS_SQL in query for query in sql)
    assert any(ACCOUNT_SUBSCRIPTIONS_SQL in query for query in sql)
    assert body(request('intake', payload)) == started
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n'] == 1


@pytest.mark.parametrize('query', [MEMBER_SUBSCRIPTIONS_SQL, ACCOUNT_SUBSCRIPTIONS_SQL])
@pytest.mark.parametrize('fault', ['origin', 'missing_member', 'bad_shape', 'lost_ack'])
def test_public_snapshot_fault_cannot_reserve_or_release_turn(local_endpoint, monkeypatch, query, fault):
    h, _, payload, request = local_endpoint
    seen = []
    if fault == 'origin':
        original = PublicRequestDataApi._member_read_snapshot
        def changed(db, sql, parameters):
            if sql != query:
                return original(db, sql, parameters)
            seen.append(True)
            expected = db._expected_probe
            db._expected_probe = lambda: {**expected(), 'role': 'miray_wrong_role'}
            try:
                return original(db, sql, parameters)
            finally:
                db._expected_probe = expected
        monkeypatch.setattr(PublicRequestDataApi, '_member_read_snapshot', changed)
    else:
        execute = h.rds.execute_statement
        def changed(**kwargs):
            result = execute(**kwargs)
            if query not in kwargs['sql']:
                return result
            seen.append(len(h.rds.calls))
            if fault == 'lost_ack':
                raise TimeoutError('synthetic quota snapshot ACK loss')
            rows = json.loads(result['formattedRecords'])
            if fault == 'missing_member':
                rows = [row for row in rows if row['snapshot_kind'] != 'member']
            else:
                for row in rows:
                    if row['snapshot_kind'] == 'member':
                        row['snapshot_row'] = '{"unexpected":true}'
            return {**result, 'formattedRecords': json.dumps(rows)}
        monkeypatch.setattr(h.rds, 'execute_statement', changed)
    response = request('intake', payload)
    assert seen and response['statusCode'] != 200 and 'display' not in response['body']
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n'] == 0
    if fault == 'lost_ack':
        assert seen == [len(h.rds.calls)]


def test_review_final_guard_still_blocks_change_after_subscription_snapshot(local_endpoint, monkeypatch):
    from skin_engine.kb_preview.member_completion import _ReviewQuota
    h, _, payload, request = local_endpoint
    original = _ReviewQuota._subscription_snapshot
    seen = []
    def changed(repository, *args, **kwargs):
        result = original(repository, *args, **kwargs)
        repository.guard_parameters = {**repository.guard_parameters, 'terms': 'ended-notice'}
        seen.append(True)
        return result
    monkeypatch.setattr(_ReviewQuota, '_subscription_snapshot', changed)
    assert request('intake', payload)['statusCode'] != 200 and seen
    assert h.db.execute('SELECT count(*) AS n FROM service.app_quota_usage').fetchone()['n'] == 0
