"""One-use, account-approved mirror credentials on PostgreSQL.

No runtime is enabled by this module. The composition must provide the existing
request-owned database adapter and a source-IP HMAC, never a client identity.
Device tokens are NOT member tokens; only the mirror read composer may resolve
them. Ordinary authentication therefore never accepts a mirror credential.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import re
import secrets
from urllib.parse import urlencode
from uuid import uuid4, UUID

from .app_account_postgres import PostgresAccountRepository, _rows
from .app_server_verifiers import PostgresBearerSessionVerifier, PostgresSensitiveConsentVerifier
from .app_participant_context import issue_server_participant_context
from .config_loader import load
from .app_signup_notices import required_signup_versions


class MirrorError(ValueError):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,200}', value):
        raise MirrorError('invalid_credential', 401)
    return hashlib.sha256(value.encode()).hexdigest()


def _device_id(value):
    try:
        if str(UUID(value)) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise MirrorError('invalid_device') from None
    return value


def policy():
    p = load('app_mirror_connection')
    if (p['version'] != 'poppy-mirror-connection-v1'
            or p['scopes'] != ['routine:read', 'result:read']
            or p['parent_session_logout_revokes_device'] is not True
            or p['renewal_requires_app_approval'] is not True
            or p['source_rate_window_seconds'] != 3600
            or type(p['metadata_cleanup_batch_size']) is not int
            or not 1 <= p['metadata_cleanup_batch_size'] <= 500):
        raise PermissionError('Exact mirror authorization contract required')
    return p


class MirrorConnectionRepository:
    def __init__(self, db):
        self.db = db

    @contextmanager
    def _transaction(self):
        tx = self.db.begin()
        committing = False
        try:
            def execute(sql, parameters=None, **kwargs):
                return self.db.execute(sql, parameters or {}, transaction_id=tx, **kwargs)
            yield execute
            committing = True
            self.db.commit(tx)
        except BaseException:
            # Never rollback/replay a commit whose acknowledgement was lost.
            if not committing and not getattr(self.db,'_poisoned',False) and not getattr(getattr(self.db,'_operation',None),'_uncertain',False):
                self.db.rollback(tx)
            raise

    @staticmethod
    def _owner(execute, token):
        digest = _digest(token)
        candidate = _rows(execute('''SELECT m.account_ref
            FROM service.participant_session p JOIN service.app_account_participant m USING(participant_id)
            WHERE p.token_digest=decode(:digest,'hex') AND p.expires_at>clock_timestamp()''',
            {'digest':digest}, formatted=True))
        if len(candidate) != 1:
            raise MirrorError('member_session_required', 401)
        account_hint = candidate[0]['account_ref']
        # Account lock BEFORE any parent row lock: another session of this
        # account must not hold a row needed by a concurrent device revocation.
        execute('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))', {'key':'mirror:' + account_hint})
        # All device mutation and delivery guards use this same parent lock.
        rows = _rows(execute('''SELECT participant_id::text AS participant_id
            FROM service.participant_session WHERE token_digest=decode(:digest,'hex')
            AND expires_at>clock_timestamp() FOR UPDATE''', {'digest': digest}, formatted=True))
        if len(rows) != 1:
            raise MirrorError('member_session_required', 401)
        verifier = PostgresBearerSessionVerifier(execute)
        try:
            participant = verifier.verify_for_member_login(token)
            accounts = PostgresAccountRepository(execute, None, None, None)
            sensitive = PostgresSensitiveConsentVerifier(accounts)
            sensitive.verify(participant)
            account = accounts.current_member_account(participant.participant_id, include_sensitive_notice=True)
        except (ValueError, PermissionError):
            raise MirrorError('member_session_required', 401) from None
        if account != account_hint:
            raise MirrorError('member_session_required', 401)
        return participant.participant_id, account, digest

    def start(self, *, source_key, device_name):
        p = policy()
        if not isinstance(source_key, str) or not re.fullmatch(r'[0-9a-f]{64}', source_key):
            raise ValueError('Trusted source-IP HMAC required')
        if (not isinstance(device_name, str) or not 1 <= len(device_name) <= p['max_device_name_characters']
                or device_name != device_name.strip() or any(ord(c)<32 or ord(c)==127 for c in device_name)):
            raise MirrorError('invalid_device_name')
        device_code, user_code = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        number = f'{secrets.randbelow(1000000):06d}'
        with self._transaction() as execute:
            execute('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))', {'key': 'mirror-source:' + source_key})
            counts = _rows(execute('''SELECT count(*) AS recent,
                count(*) FILTER(WHERE state='PENDING' AND expires_at>clock_timestamp()) AS pending
                FROM service.app_mirror_pairing WHERE source_key=:source
                AND created_at>clock_timestamp()-make_interval(secs=>:window)''',
                {'source': source_key,'window':p['source_rate_window_seconds']}, formatted=True))[0]
            if counts['recent'] >= p['max_starts_per_source_hour'] or counts['pending'] >= p['max_pending_per_source']:
                raise MirrorError('slow_down', 429)
            execute('''INSERT INTO service.app_mirror_pairing
                (device_code_digest,user_code_digest,source_key,device_id,device_name,verification_number,expires_at)
                VALUES(decode(:device,'hex'),decode(:user,'hex'),:source,CAST(:id AS uuid),:name,:number,
                clock_timestamp()+make_interval(secs=>:ttl))''',
                {'device': _digest(device_code), 'user': _digest(user_code), 'source': source_key,
                 'id': str(uuid4()), 'name': device_name, 'number': number, 'ttl': p['pairing_ttl_seconds']})
        return {'device_code': device_code, 'user_code': user_code, 'verification_number': number,
                'verification_uri': p['verification_uri'],
                'verification_uri_complete': p['verification_uri'] + '#' + urlencode({'code': user_code}),
                'expires_in': p['pairing_ttl_seconds'], 'interval': p['poll_interval_seconds']}

    def approval(self, *, member_token, user_code, decision):
        if decision not in ('preview', 'approve', 'deny'):
            raise MirrorError('invalid_decision')
        user_digest = _digest(user_code)
        with self._transaction() as execute:
            participant, account, parent = self._owner(execute, member_token)
            rows = _rows(execute('''SELECT device_id::text AS device_id,device_name,verification_number,state,
                participant_id::text AS participant_id,encode(parent_token_digest,'hex') AS parent
                FROM service.app_mirror_pairing WHERE user_code_digest=decode(:user,'hex')
                AND expires_at>clock_timestamp() FOR UPDATE''', {'user': user_digest}, formatted=True))
            if len(rows) != 1:
                raise MirrorError('expired_token')
            row = rows[0]
            # A second account cannot adopt or inspect another account's approval.
            if row['state'] != 'PENDING' and (row['participant_id'] != participant or row['parent'] != parent):
                raise MirrorError('access_denied', 403)
            if row['state'] in ('DENIED', 'CONSUMED'):
                raise MirrorError('access_denied', 403)
            if decision != 'preview':
                if decision == 'approve':
                    count = _rows(execute('''SELECT count(*) AS n FROM service.app_mirror_device d
                        JOIN service.app_account_participant m USING(participant_id)
                        JOIN service.participant_session s USING(participant_id)
                        WHERE m.account_ref=:account AND d.revoked_at IS NULL AND d.expires_at>clock_timestamp()
                        AND s.expires_at>clock_timestamp() AND s.token_digest=d.parent_token_digest''',
                        {'account': account}, formatted=True))[0]['n']
                    pending = _rows(execute('''SELECT count(*) AS n FROM service.app_mirror_pairing p
                        JOIN service.app_account_participant m USING(participant_id)
                        JOIN service.participant_session s USING(participant_id)
                        WHERE m.account_ref=:account AND p.state='APPROVED' AND p.expires_at>clock_timestamp()
                        AND s.expires_at>clock_timestamp() AND s.token_digest=p.parent_token_digest
                        AND p.user_code_digest<>decode(:user,'hex')''', {'account':account, 'user':user_digest}, formatted=True))[0]['n']
                    if count + pending >= policy()['max_devices_per_account']:
                        raise MirrorError('device_limit_reached', 409)
                state = 'APPROVED' if decision == 'approve' else 'DENIED'
                execute('''UPDATE service.app_mirror_pairing SET state=:state,
                    participant_id=CAST(:participant AS uuid),parent_token_digest=decode(:parent,'hex')
                    WHERE user_code_digest=decode(:user,'hex')''',
                    {'state':state, 'participant':participant, 'parent':parent, 'user':user_digest})
            else:
                state = row['state']
            return {'device_id':row['device_id'], 'device_name':row['device_name'],
                    'verification_number':row['verification_number'], 'state':state.lower(), 'scopes':policy()['scopes']}

    def poll(self, *, device_code):
        digest = _digest(device_code)
        error, result = None, None
        with self._transaction() as execute:
            rows = _rows(execute('''SELECT device_id::text AS device_id,device_name,state,
                participant_id::text AS participant_id,encode(parent_token_digest,'hex') AS parent,
                expires_at<=clock_timestamp() AS expired,
                last_poll_at>clock_timestamp()-make_interval(secs=>:interval) AS too_soon
                FROM service.app_mirror_pairing WHERE device_code_digest=decode(:digest,'hex') FOR UPDATE''',
                {'digest':digest, 'interval':policy()['poll_interval_seconds']}, formatted=True))
            if not rows:
                error = MirrorError('expired_token')
            else:
                row = rows[0]
                if row['expired']:
                    error = MirrorError('expired_token')
                elif row['state'] in ('DENIED', 'CONSUMED'):
                    error = MirrorError('access_denied')
                elif row['too_soon']:
                    error = MirrorError('slow_down', 429)
                else:
                    execute('UPDATE service.app_mirror_pairing SET last_poll_at=clock_timestamp() WHERE device_code_digest=decode(:digest,\'hex\')', {'digest':digest})
                    if row['state'] == 'PENDING':
                        error = MirrorError('authorization_pending')
                    else:
                        # Try the parent lock without waiting while holding pairing:
                        # approval uses parent->pairing order. A busy parent is retried.
                        parents = _rows(execute('''SELECT participant_id::text AS participant_id,
                            extract(epoch FROM least(expires_at,clock_timestamp()+make_interval(secs=>:ttl))-clock_timestamp())::integer AS ttl
                            ,expires_at::text AS parent_expires
                            FROM service.participant_session WHERE participant_id=CAST(:participant AS uuid)
                            AND token_digest=decode(:parent,'hex') AND expires_at>clock_timestamp()
                            FOR SHARE SKIP LOCKED''', {'participant':row['participant_id'], 'parent':row['parent'],
                                                      'ttl':policy()['device_ttl_seconds']}, formatted=True))
                        if not parents or parents[0]['ttl'] <= 0:
                            error = MirrorError('authorization_pending')
                        else:
                            participant = issue_server_participant_context(row['participant_id'])
                            accounts = PostgresAccountRepository(execute, None, None, None)
                            try:
                                accounts.current_member_account(participant.participant_id, include_sensitive_notice=True)
                                PostgresSensitiveConsentVerifier(accounts).verify(participant)
                            except (ValueError, PermissionError):
                                raise MirrorError('access_denied', 403) from None
                            token = secrets.token_urlsafe(32)
                            ttl = parents[0]['ttl']
                            execute('''INSERT INTO service.app_mirror_device
                                (device_id,participant_id,parent_token_digest,token_digest,device_name,scopes,expires_at)
                                VALUES(CAST(:id AS uuid),CAST(:participant AS uuid),decode(:parent,'hex'),decode(:token,'hex'),
                                :name,ARRAY[CAST(:routine_scope AS text),CAST(:result_scope AS text)],least(CAST(:parent_expires AS timestamptz),
                                clock_timestamp()+make_interval(secs=>:ttl)))''',
                                {'id':row['device_id'], 'participant':row['participant_id'], 'parent':row['parent'],
                                 'token':_digest(token), 'name':row['device_name'], 'ttl':ttl,
                                 'routine_scope':policy()['scopes'][0],'result_scope':policy()['scopes'][1],
                                 'parent_expires':parents[0]['parent_expires']})
                            execute('UPDATE service.app_mirror_pairing SET state=\'CONSUMED\' WHERE device_code_digest=decode(:digest,\'hex\')', {'digest':digest})
                            result = {'access_token':token, 'token_type':'Bearer', 'expires_in':ttl,
                                      'device_id':row['device_id'], 'scope':' '.join(policy()['scopes'])}
        # Persist the polling interval even when the result is pending.
        if error:
            raise error
        return result

    def devices(self, *, member_token):
        with self._transaction() as execute:
            _, account, _ = self._owner(execute, member_token)
            return {'devices':_rows(execute('''SELECT d.device_id::text AS device_id,d.device_name,
                d.created_at::text AS created_at,d.expires_at::text AS expires_at,
                (d.revoked_at IS NULL AND d.expires_at>clock_timestamp()
                 AND p.expires_at>clock_timestamp() AND d.parent_token_digest=p.token_digest) AS active
                FROM service.app_mirror_device d JOIN service.app_account_participant m USING(participant_id)
                JOIN service.participant_session p USING(participant_id)
                WHERE m.account_ref=:account ORDER BY d.created_at DESC LIMIT 100''', {'account':account}, formatted=True))}

    def revoke(self, *, member_token, device_id):
        device_id = _device_id(device_id)
        with self._transaction() as execute:
            _, account, _ = self._owner(execute, member_token)
            # Block release from an in-flight mirror transaction, even when
            # the approving phone logged in through a different session.
            locked = _rows(execute('''SELECT p.participant_id::text AS participant_id
                FROM service.participant_session p JOIN service.app_mirror_device d USING(participant_id)
                JOIN service.app_account_participant m USING(participant_id)
                WHERE m.account_ref=:account AND d.device_id=CAST(:id AS uuid) FOR UPDATE OF p''',
                {'account':account, 'id':device_id}, formatted=True))
            if len(locked) != 1:
                raise MirrorError('device_not_found', 404)
            rows = _rows(execute('''UPDATE service.app_mirror_device d SET revoked_at=coalesce(d.revoked_at,clock_timestamp())
                FROM service.app_account_participant m WHERE d.participant_id=m.participant_id
                AND m.account_ref=:account AND d.device_id=CAST(:id AS uuid) RETURNING d.device_id::text AS id''',
                {'account':account,'id':device_id}, formatted=True))
            if len(rows) != 1:
                raise MirrorError('device_not_found', 404)
            return {'revoked':True}

    def logout(self, *, device_token):
        digest = _digest(device_token)
        with self._transaction() as execute:
            participant = resolve_mirror_participant(execute, device_token, scope='routine:read')
            execute('''SELECT participant_id FROM service.participant_session
                WHERE participant_id=CAST(:participant AS uuid) FOR UPDATE''',
                {'participant':participant.participant_id}, formatted=True)
            resolve_mirror_participant(execute, device_token, scope='routine:read')
            rows = _rows(execute('''UPDATE service.app_mirror_device SET revoked_at=clock_timestamp()
                WHERE token_digest=decode(:digest,'hex') AND revoked_at IS NULL
                RETURNING device_id::text AS id''', {'digest':digest}, formatted=True))
            if len(rows) != 1:
                raise MirrorError('device_session_required',401)
            return {'revoked':True}


def resolve_mirror_participant(execute, token, *, scope):
    """Only for an explicitly composed mirror read route, never normal login."""
    if scope not in policy()['scopes']:
        raise PermissionError('Mirror scope not permitted')
    privacy = load('beta_privacy')
    notices = required_signup_versions(privacy, load('app_login_plan')['protection_session']['required_notice_keys'])
    rows = _rows(execute('''SELECT p.participant_id::text AS participant_id
        FROM service.app_mirror_device d JOIN service.participant_session p USING(participant_id)
        JOIN service.app_account_participant m USING(participant_id)
        JOIN identity.app_account a USING(account_ref)
        WHERE d.token_digest=decode(:digest,'hex') AND d.revoked_at IS NULL
        AND d.expires_at>clock_timestamp() AND p.expires_at>clock_timestamp()
        AND p.token_digest=d.parent_token_digest AND a.state='ACTIVE' AND :scope=ANY(d.scopes)
        AND p.age_gate=:age AND p.accepted_notice_versions @> CAST(:notices AS jsonb)''',
        {'digest':_digest(token), 'scope':scope, 'age':privacy['age_gate']['allowed_value'],
         'notices':json.dumps(notices)}, formatted=True))
    if len(rows) != 1:
        raise MirrorError('device_session_required', 401)
    return issue_server_participant_context(rows[0]['participant_id'])
