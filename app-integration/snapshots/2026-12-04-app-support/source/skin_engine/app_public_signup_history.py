"""Bind explicit merged signup consent inside original public login commit.

Never infer consent from provider login or accept a client history flag. The
server-created protection receipt must contain the exact published age/notice
profile. Existing compatible grants are reused without changing any record;
older optional grants and pre-withdrawal receipts require reconciliation.
"""
import hashlib
import os

from .app_account_postgres import PostgresAccountRepository,_rows
from .app_public_data_api import PublicRequestDataApi
from .app_signup_notices import history_signup_binding,required_signup_versions,MEMBER_NOTICE_KEYS
from .miray_closed_loop import _json
from .config_loader import load


def _policy():
    privacy=load('beta_privacy');history=load('app_history_consent');plan=load('app_login_plan')
    keys=plan['protection_session']['required_notice_keys']
    required=required_signup_versions(privacy,keys)
    binding=history_signup_binding(history,privacy,keys)
    retention=load('app_sensitive_retention')
    if (keys!=list(MEMBER_NOTICE_KEYS) or binding!=('sensitive_information',required['sensitive_information'])
            or retention['launch_policy']!='launch_sensitive_service_v2'):
        raise PermissionError('original exact mandatory merged signup consent required')
    return dict(notices=required,age=privacy['age_gate']['allowed_value'],policy=retention['launch_policy']),_json([privacy,history,plan,retention])


class PublicSignupAccountRepository(PostgresAccountRepository):
    def __init__(self,database):
        if (type(database) is not PublicRequestDataApi or database._purpose!='account'
                or database._operation._operation!='new_login'):
            raise TypeError('original public login account database required')
        database._check();_,snapshot=_policy();self._database=database;self._snapshot=snapshot
        super().__init__(database.execute,database.begin,database.commit,database.rollback)

    def _check_signup(self):
        self._database._check();p,snapshot=_policy()
        if (snapshot!=self._snapshot or self.execute!=self._database.execute or self.begin!=self._database.begin
                or self.commit!=self._database.commit or self.rollback!=self._database.rollback):
            raise PermissionError('original public signup history authority changed')
        return p

    def _bind_member_history_in_transaction(self,*,account_ref,participant_id,transaction_id,new_token_digest_hex):
        p=self._check_signup()
        # Base login already locks account and rotates this participant's exact
        # digest. Take the same end-event lock used by storage/withdrawal, then
        # verify the actual locked receipt rather than any parsed HTTP field.
        self.execute('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))',
            dict(key='app-history-end:'+account_ref),transaction_id=transaction_id)
        receipt=_rows(self.execute('''SELECT p.age_gate,
            p.accepted_notice_versions->>'service_terms' AS service_terms,
            p.accepted_notice_versions->>'general_personal_information' AS general_personal_information,
            p.accepted_notice_versions->>'sensitive_information' AS sensitive_information,
            (p.created_at<=clock_timestamp()) AS effective,
            EXISTS(SELECT 1 FROM service.app_history_consent c WHERE c.account_ref=a.account_ref
                AND c.status='ENDED' AND c.ended_at>=p.created_at) AS ended_since_acceptance
            FROM identity.app_account a JOIN service.app_account_participant m USING(account_ref)
            JOIN service.participant_session p USING(participant_id)
            WHERE a.account_ref=:account AND a.state='ACTIVE' AND p.participant_id=CAST(:participant AS uuid)
              AND p.expires_at>clock_timestamp() AND encode(p.token_digest,'hex')=:digest
            FOR SHARE OF a,m,p''',dict(account=account_ref,participant=participant_id,digest=new_token_digest_hex),
            transaction_id=transaction_id,formatted=True))
        if (len(receipt)!=1 or receipt[0].get('age_gate')!=p['age'] or receipt[0].get('effective') is not True
                or receipt[0].get('ended_since_acceptance') is not False
                or any(receipt[0].get(k)!=v for k,v in p['notices'].items())):
            raise PermissionError('fresh original merged signup receipt required after withdrawal')
        self._check_signup()
        active=_rows(self.execute('''SELECT consent_ref,policy,notice_version,
            granted_at<=clock_timestamp() AS effective FROM service.app_history_consent
            WHERE account_ref=:account AND status='ACTIVE' LIMIT 2 FOR UPDATE''',dict(account=account_ref),
            transaction_id=transaction_id,formatted=True))
        if active:
            if (len(active)!=1 or active[0].get('policy')!=p['policy']
                    or active[0].get('notice_version')!=p['notices']['sensitive_information']
                    or active[0].get('effective') is not True):
                raise PermissionError('older history consent requires explicit reconciliation')
            self._check_signup()
            return  # Preserve original consent identity, grant time and record TTLs.
        self._database._operation._context.require_operation('history_grant')
        entropy=os.urandom(32)
        if type(entropy) is not bytes or len(entropy)!=32:raise RuntimeError('original consent entropy unavailable')
        reference='sha256:'+hashlib.sha256(entropy).hexdigest()
        inserted=_rows(self.execute('''INSERT INTO service.app_history_consent
            (account_ref,consent_ref,policy,notice_version,status,granted_at)
            VALUES(:account,:consent,:policy,:notice,'ACTIVE',clock_timestamp()) RETURNING consent_ref''',
            dict(account=account_ref,consent=reference,policy=p['policy'],notice=p['notices']['sensitive_information']),
            transaction_id=transaction_id,formatted=True))
        if inserted!=[{'consent_ref':reference}]:raise RuntimeError('original signup storage grant not acknowledged')
        self._check_signup()
