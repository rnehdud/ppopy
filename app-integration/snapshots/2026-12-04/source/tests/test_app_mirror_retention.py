"""Isolated PostgreSQL only. No production retention invocation or grants."""
import pytest
from test_app_mirror_connection import case,postgres,start,linked,TOKEN
from skin_engine.app_mirror_retention import purge_mirror_metadata
import skin_engine.app_mirror_connection as connection


def enable(monkeypatch,limit=100):
    original=connection.load;p={**connection.policy(),'runtime_enabled':True,'metadata_cleanup_batch_size':limit}
    monkeypatch.setattr(connection,'load',lambda key:p if key=='app_mirror_connection' else original(key))


def test_cleanup_disabled_means_no_deletion(case):
    repo,db,_=case;start(repo)
    with pytest.raises(PermissionError):purge_mirror_metadata(db)
    assert db.connection.execute('SELECT count(*) AS n FROM service.app_mirror_pairing').fetchone()['n']==1


def test_preserves_rate_window_and_live_device_then_purges_due_rows(case,monkeypatch):
    enable(monkeypatch);repo,db,_=case
    request,credential=linked(repo)
    # Authorization expired, but still needed for the source rate counter.
    db.connection.execute("UPDATE service.app_mirror_pairing SET created_at=clock_timestamp()-interval '10 minutes',expires_at=clock_timestamp()-interval '5 minutes'")
    assert purge_mirror_metadata(db)=={'deleted_pairings':0,'deleted_devices':0}
    db.connection.execute("UPDATE service.app_mirror_pairing SET created_at=clock_timestamp()-interval '2 hours'")
    assert purge_mirror_metadata(db)=={'deleted_pairings':1,'deleted_devices':0}
    assert repo.devices(member_token=TOKEN)['devices'][0]['active'] is True
    repo.revoke(member_token=TOKEN,device_id=credential['device_id'])
    assert purge_mirror_metadata(db)=={'deleted_pairings':0,'deleted_devices':1}
    assert repo.devices(member_token=TOKEN)=={'devices':[]}


@pytest.mark.parametrize('cause',['expired','rotated','closed'])
def test_purges_invalid_device_without_deleting_account_or_parent(case,monkeypatch,cause):
    enable(monkeypatch);repo,db,participants=case;linked(repo)
    if cause=='expired':
        db.connection.execute("UPDATE service.app_mirror_device SET created_at=clock_timestamp()-interval '2 hours',expires_at=clock_timestamp()-interval '1 hour'")
    elif cause=='rotated':
        db.connection.execute("UPDATE service.participant_session SET token_digest=decode(%s,'hex') WHERE participant_id=%s",('c'*64,participants[0]))
    else:db.connection.execute("UPDATE identity.app_account SET state='CLOSED'")
    assert purge_mirror_metadata(db)['deleted_devices']==1
    assert db.connection.execute('SELECT count(*) AS n FROM service.participant_session').fetchone()['n']==2
    assert db.connection.execute('SELECT count(*) AS n FROM identity.app_account').fetchone()['n']==2


def test_each_cleanup_transaction_is_bounded(case,monkeypatch):
    enable(monkeypatch,limit=2);repo,db,_=case
    for _ in range(5):start(repo)
    db.connection.execute("UPDATE service.app_mirror_pairing SET created_at=clock_timestamp()-interval '2 hours',expires_at=clock_timestamp()-interval '1 hour'")
    assert purge_mirror_metadata(db)=={'deleted_pairings':2,'deleted_devices':0}
    assert db.connection.execute('SELECT count(*) AS n FROM service.app_mirror_pairing').fetchone()['n']==3
