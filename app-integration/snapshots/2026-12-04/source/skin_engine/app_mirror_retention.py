"""Bounded private-worker candidate, never a public/member API operation.

The deployment must bind this to its verified scheduled retention actor before
enabling mirror routes. No scheduler, grants or runtime activation happen here.
Pairing metadata doubles as the source rate counter, so retain that one-hour
window even after the five-minute authorization expires. Access logs and their
separate retention policy are not touched.
"""
from .app_mirror_connection import MirrorConnectionRepository,policy
from .app_account_postgres import _rows


def purge_mirror_metadata(db):
    p=policy()
    if p['runtime_enabled'] is not True:
        raise PermissionError('Mirror retention requires the enabled deployment contract')
    repo=MirrorConnectionRepository(db)
    with repo._transaction() as execute:
        pairings=_rows(execute('''WITH due AS (
            SELECT device_code_digest FROM service.app_mirror_pairing
            WHERE expires_at<=clock_timestamp()
              AND created_at<=clock_timestamp()-make_interval(secs=>:window)
            ORDER BY expires_at,device_code_digest LIMIT :limit FOR UPDATE SKIP LOCKED
          ), removed AS (
            DELETE FROM service.app_mirror_pairing p USING due
            WHERE p.device_code_digest=due.device_code_digest RETURNING 1)
          SELECT count(*) AS deleted FROM removed''',
            {'window':p['source_rate_window_seconds'],'limit':p['metadata_cleanup_batch_size']},formatted=True))
        devices=_rows(execute('''WITH due AS (
            SELECT d.device_id FROM service.app_mirror_device d
            WHERE d.revoked_at IS NOT NULL OR d.expires_at<=clock_timestamp()
              OR NOT EXISTS(SELECT 1 FROM service.participant_session s
                JOIN service.app_account_participant m USING(participant_id)
                JOIN identity.app_account a USING(account_ref)
                WHERE s.participant_id=d.participant_id AND s.token_digest=d.parent_token_digest
                  AND s.expires_at>clock_timestamp() AND a.state='ACTIVE')
            ORDER BY d.expires_at,d.device_id LIMIT :limit FOR UPDATE OF d SKIP LOCKED
          ), removed AS (
            DELETE FROM service.app_mirror_device d USING due
            WHERE d.device_id=due.device_id RETURNING 1)
          SELECT count(*) AS deleted FROM removed''',
            {'limit':p['metadata_cleanup_batch_size']},formatted=True))
        counts=[]
        for rows in (pairings,devices):
            if len(rows)!=1 or type(rows[0].get('deleted')) is not int or not 0<=rows[0]['deleted']<=p['metadata_cleanup_batch_size']:
                raise RuntimeError('Mirror metadata cleanup result unconfirmed')
            counts.append(rows[0]['deleted'])
    return {'deleted_pairings':counts[0],'deleted_devices':counts[1]}
