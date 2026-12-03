"""Actual isolated PostgreSQL transactions; no AWS or real user records."""
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

import pgserver
import psycopg
from psycopg.rows import dict_row
import pytest

from skin_engine.app_mirror_connection import MirrorConnectionRepository, MirrorError, resolve_mirror_participant
from skin_engine.app_server_verifiers import PostgresBearerSessionVerifier
from skin_engine.config_loader import load
from skin_engine.app_signup_notices import required_signup_versions

ROOT = Path(__file__).parents[1]
TOKEN = 'a'*43
OTHER = 'b'*43


class Database:
    def __init__(self, connection):
        self.connection = connection

    def begin(self):
        self.connection.execute('BEGIN')
        return 'isolated-test-transaction'

    def execute(self, sql, parameters=None, *, transaction_id=None, formatted=False):
        sql = re.sub(r"'(?:''|[^'])*'|(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)",
                     lambda match: '%(' + match[1] + ')s' if match[1] else match[0], sql)
        cursor = self.connection.execute(sql, parameters or {})
        if formatted:
            return {'formattedRecords':json.dumps(cursor.fetchall(), default=str)}
        return {'numberOfRecordsUpdated':cursor.rowcount}

    def commit(self, tx):
        self.connection.execute('COMMIT')

    def rollback(self, tx):
        self.connection.execute('ROLLBACK')


@pytest.fixture(scope='module')
def postgres(tmp_path_factory):
    server = pgserver.get_server(tmp_path_factory.mktemp('mirror-pg')/'data', cleanup_mode='stop')
    yield server
    server.cleanup()


@pytest.fixture
def case(postgres):
    database = 'mirror_' + uuid4().hex
    with psycopg.connect(postgres.get_uri(), autocommit=True) as admin:
        admin.execute('CREATE DATABASE ' + database)
    from psycopg.conninfo import make_conninfo
    connection = psycopg.connect(make_conninfo(postgres.get_uri(), dbname=database), autocommit=True, row_factory=dict_row)
    connection.execute('''CREATE SCHEMA service; CREATE SCHEMA identity;
        CREATE TABLE service.participant_session(participant_id uuid PRIMARY KEY,token_digest bytea UNIQUE,
            age_gate text,accepted_notice_versions jsonb,created_at timestamptz DEFAULT clock_timestamp(),expires_at timestamptz);
        CREATE TABLE identity.app_account(account_ref text PRIMARY KEY,state text);
        CREATE TABLE service.app_account_participant(account_ref text REFERENCES identity.app_account(account_ref),
            participant_id uuid UNIQUE REFERENCES service.participant_session(participant_id));''')
    connection.execute((ROOT/'db/app/0104_app_mirror_connection_review.sql').read_text())
    privacy = load('beta_privacy')
    notices = required_signup_versions(privacy,load('app_login_plan')['protection_session']['required_notice_keys'])
    participants = []
    for token in (TOKEN, OTHER):
        participant = str(uuid4()); participants.append(participant)
        account = 'sha256:' + hashlib.sha256(token.encode()).hexdigest()
        connection.execute("INSERT INTO identity.app_account VALUES(%s,'ACTIVE')", (account,))
        connection.execute('''INSERT INTO service.participant_session(participant_id,token_digest,age_gate,accepted_notice_versions,expires_at)
            VALUES(%s,%s,%s,%s,clock_timestamp()+interval '1 day')''',
            (participant,hashlib.sha256(token.encode()).digest(),privacy['age_gate']['allowed_value'],json.dumps(notices)))
        connection.execute('INSERT INTO service.app_account_participant VALUES(%s,%s)',(account,participant))
    db = Database(connection)
    yield MirrorConnectionRepository(db),db,participants
    connection.close()
    with psycopg.connect(postgres.get_uri(),autocommit=True) as admin:
        admin.execute('DROP DATABASE ' + database)


def start(repo, source='1'*64):
    return repo.start(source_key=source, device_name='테스트 미러')


def approve(repo, request, token=TOKEN):
    return repo.approval(member_token=token,user_code=request['user_code'],decision='approve')


def linked(repo):
    request=start(repo); approve(repo,request)
    return request,repo.poll(device_code=request['device_code'])


def test_pairing_credentials_are_separate_and_only_hashes_are_stored(case):
    repo,db,_ = case
    request = start(repo)
    assert request['device_code'] not in request['verification_uri_complete']
    assert request['user_code'] in request['verification_uri_complete']
    row=db.connection.execute('SELECT * FROM service.app_mirror_pairing').fetchone()
    assert request['device_code'] not in str(row) and request['user_code'] not in str(row)
    preview=repo.approval(member_token=TOKEN,user_code=request['user_code'],decision='preview')
    assert preview['verification_number']==request['verification_number']
    assert preview['state']=='pending'


def test_pending_poll_persists_rate_limit(case):
    repo,db,_ = case
    request=start(repo)
    with pytest.raises(MirrorError,match='authorization_pending'):
        repo.poll(device_code=request['device_code'])
    assert db.connection.execute('SELECT last_poll_at FROM service.app_mirror_pairing').fetchone()['last_poll_at']
    with pytest.raises(MirrorError,match='slow_down'):
        repo.poll(device_code=request['device_code'])


def test_exact_owner_approval_one_use_and_member_api_rejects_device_token(case):
    repo,db,participants=case
    request,credential=linked(repo)
    assert resolve_mirror_participant(db.execute,credential['access_token'],scope='routine:read').participant_id==participants[0]
    with pytest.raises(ValueError,match='active age-confirmed'):
        PostgresBearerSessionVerifier(db.execute).verify_for_member_login(credential['access_token'])
    with pytest.raises(MirrorError,match='access_denied'):
        repo.poll(device_code=request['device_code'])
    assert db.connection.execute('SELECT count(*) AS n FROM service.app_mirror_device').fetchone()['n']==1
    assert 'token' not in json.dumps(repo.devices(member_token=TOKEN))


def test_second_account_cannot_take_approval_or_revoke(case):
    repo,_,_=case
    request=start(repo); approved=approve(repo,request)
    with pytest.raises(MirrorError,match='access_denied'):
        approve(repo,request,OTHER)
    credential=repo.poll(device_code=request['device_code'])
    assert repo.devices(member_token=OTHER)=={'devices':[]}
    with pytest.raises(MirrorError,match='device_not_found'):
        repo.revoke(member_token=OTHER,device_id=approved['device_id'])
    assert credential['device_id']==approved['device_id']


def test_rotated_parent_devices_do_not_block_fresh_approval(case):
    repo,db,participants=case
    credentials=[linked(repo)[1] for _ in range(3)]
    fresh='c'*43
    db.connection.execute('UPDATE service.participant_session SET token_digest=%s WHERE participant_id=%s',
        (hashlib.sha256(fresh.encode()).digest(),participants[0]))
    for receipt in credentials:
        with pytest.raises(MirrorError):resolve_mirror_participant(db.execute,receipt['access_token'],scope='routine:read')
    request=start(repo)
    assert approve(repo,request,fresh)['state']=='approved'


def test_device_logout_revokes_only_the_device_and_rejects_later_reads(case):
    repo,db,_=case
    _,credential=linked(repo)
    assert repo.logout(device_token=credential['access_token'])=={'revoked':True}
    with pytest.raises(MirrorError):resolve_mirror_participant(db.execute,credential['access_token'],scope='routine:read')
    assert PostgresBearerSessionVerifier(db.execute).verify_for_member_login(TOKEN)


@pytest.mark.parametrize('kind',['device','phone_logout','phone_expiry','device_expiry','notice','account'])
def test_revocation_expiry_notice_and_account_closure_deny_access(case,kind):
    repo,db,participants=case
    _,credential=linked(repo)
    if kind=='device':
        assert repo.revoke(member_token=TOKEN,device_id=credential['device_id'])=={'revoked':True}
    elif kind=='phone_logout':
        db.connection.execute('UPDATE service.participant_session SET token_digest=%s WHERE participant_id=%s',
                              (hashlib.sha256(b'rotated').digest(),participants[0]))
    elif kind=='phone_expiry':
        db.connection.execute("UPDATE service.participant_session SET expires_at=clock_timestamp()-interval '1 second'")
    elif kind=='device_expiry':
        db.connection.execute("UPDATE service.app_mirror_device SET created_at=clock_timestamp()-interval '2 seconds',expires_at=clock_timestamp()-interval '1 second'")
    elif kind=='notice':
        db.connection.execute("UPDATE service.participant_session SET accepted_notice_versions='{}'")
    else:
        db.connection.execute("UPDATE identity.app_account SET state='CLOSED'")
    with pytest.raises(MirrorError,match='device_session_required'):
        resolve_mirror_participant(db.execute,credential['access_token'],scope='result:read')


def test_pairing_expiry_denial_and_unknown_codes(case):
    repo,db,_=case
    request=start(repo)
    repo.approval(member_token=TOKEN,user_code=request['user_code'],decision='deny')
    with pytest.raises(MirrorError,match='access_denied'):
        repo.poll(device_code=request['device_code'])
    with pytest.raises(MirrorError,match='expired_token'):
        repo.poll(device_code='z'*43)
    second=start(repo)
    db.connection.execute("UPDATE service.app_mirror_pairing SET created_at=clock_timestamp()-interval '2 seconds',expires_at=clock_timestamp()-interval '1 second'")
    with pytest.raises(MirrorError,match='expired_token'):
        approve(repo,second)


def test_source_and_account_limits(case):
    repo,_,_=case
    for _ in range(load('app_mirror_connection')['max_pending_per_source']):
        start(repo)
    with pytest.raises(MirrorError,match='slow_down'):
        start(repo)
    for i in range(load('app_mirror_connection')['max_devices_per_account']):
        request=start(repo,source=f'{i+2:064x}')
        approve(repo,request)
    with pytest.raises(MirrorError,match='device_limit_reached'):
        approve(repo,start(repo,source='f'*64))


def test_device_scope_cannot_be_elevated(case):
    repo,db,_=case
    _,credential=linked(repo)
    with pytest.raises(PermissionError,match='scope'):
        resolve_mirror_participant(db.execute,credential['access_token'],scope='questionnaire:write')


def test_lost_commit_ack_is_not_rolled_back_or_replayed(case,monkeypatch):
    repo,db,_=case
    request=start(repo);approve(repo,request)
    commit=db.commit
    def lose_ack(tx):
        commit(tx)
        raise TimeoutError('synthetic lost acknowledgement')
    monkeypatch.setattr(db,'commit',lose_ack)
    monkeypatch.setattr(db,'rollback',lambda _:pytest.fail('Rollback after unknown commit'))
    with pytest.raises(TimeoutError):
        repo.poll(device_code=request['device_code'])
    assert db.connection.execute('SELECT state FROM service.app_mirror_pairing').fetchone()['state']=='CONSUMED'
    assert db.connection.execute('SELECT count(*) AS n FROM service.app_mirror_device').fetchone()['n']==1
