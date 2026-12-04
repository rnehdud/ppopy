"""OFF original Kakao identity capture for server-side unlink after withdrawal.

Capture accepts disposable adapters or the exact sealed source/KMS/HTTP pair.
Admin unlink requires a pinned typed material loader in the sealed context.
No ambient SDK, grants or runtime registration defaults are provided.
"""
from datetime import datetime,timezone
from contextlib import nullcontext
from threading import Lock
import hashlib,hmac,json,re,secrets

from .app_account_postgres import _rows
from .app_apple_login_token_local import _transaction
from .app_identity import _ref
from .app_kakao_identity import KakaoAccessTokenVerifier,_unique_object
from .app_participant_context import require_server_participant_context
from .app_provider_identity import ProviderIdentityNormalizer
from .app_withdrawal_restore import ServerWithdrawalRestoreEvidence,_check_withdrawal_freshness
from .config_loader import load

_ISSUER=object()


def policy():
    p=load('app_kakao_admin_target_local')
    expected=dict(version='1.0.0-local-20261019',scope='original_kakao_login_admin_target_local_review',
        runtime_registered=False,public_enabled=False,automatic_retry=False,whole_erasure_receipt=False,
        unlink_url='https://kapi.kakao.com/v1/user/unlink',admin_key_allowed_API='kakao_login_unlink_only',
        persisted_OAuth_tokens=False,cipher_purpose='kakao-admin-target-v1',maximum_plaintext_bytes=256,
        maximum_ciphertext_bytes=8192,maximum_identity_age_seconds=30,http_timeout_seconds=3,
        maximum_response_bytes=4096,maximum_targets_per_run=1)
    if p!=expected or any(type(p[k]) is not type(v) for k,v in expected.items()):
        raise ValueError('exact local Kakao target policy required')
    return p


def _local(context,cipher):
    policy()
    from .app_kakao_source_context import kakao_source_context
    try:ctx=kakao_source_context(context)
    except ValueError:raise ValueError('explicit synthetic Kakao target review only or sealed source required') from None
    if ctx is not None:
        from .app_apple_token_kms_local import KmsAppleTokenCipherLocal
        if type(cipher) is not KmsAppleTokenCipherLocal or cipher._request_context is not ctx:
            raise ValueError('same sealed Kakao cipher required')
    if (not callable(getattr(cipher,'encrypt',None)) or not callable(getattr(cipher,'decrypt',None))
            or type(getattr(cipher,'key_ref',None)) is not str or not 1<=len(cipher.key_ref)<=256):
        raise ValueError('explicit synthetic Kakao target review only')
    return ctx


def _app():return load('app_login_plan')['kakao_login']['expected_app_id']


def _now(clock):
    now=clock()
    if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset().total_seconds()!=0:
        raise ValueError('server UTC clock required')
    return now


def _aad(subject,revision,*,p=None):
    _ref(subject,'subject');_ref(revision,'target')
    return json.dumps([(policy() if p is None else p)['cipher_purpose'],'kakao',str(_app()),subject,revision],separators=(',',':')).encode()


class CapturedKakaoAdminTarget:
    __slots__=('identity','_ciphertext','_key','_revision','_person','_session','_access_digest','_clock','_used','_persisted','_owner_prepared',
        '_context','_source_db','_source_binding','_source_checker','_policy_checker')
    def __init__(self,*,identity,ciphertext,key,revision,person,session,access_digest,clock,context=None,source_db=None,source_checker=None,policy_checker=policy,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('verified original Kakao target required')
        for k,v in dict(identity=identity,_ciphertext=ciphertext,_key=key,_revision=revision,
                _person=person,_session=session,_access_digest=access_digest,_clock=clock,_used=False,_persisted=False,_owner_prepared=False,
                _context=context,_source_db=source_db,_source_checker=source_checker,_policy_checker=policy_checker,_source_binding=None if source_db is None else source_db._binding()).items():
            object.__setattr__(self,k,v)
    def __setattr__(self,name,value):raise AttributeError('captured Kakao target is immutable')
    def __repr__(self):return '<CapturedKakaoAdminTarget redacted>'

    def persist(self,execute,*,transaction_id,account_ref,identity,participant_id,old_token_digest_hex):
        p=self._policy_checker();_ref(account_ref,'account')
        self._source_check(execute)
        if (self._used or identity!=self.identity._normalized_assertion() or identity['provider']!='kakao'
                or participant_id!=self._person or old_token_digest_hex!=self._session
                or not 0<=(_now(self._clock)-self.identity.verified_at).total_seconds()<=p['maximum_identity_age_seconds']):
            raise ValueError('same fresh original Kakao login required')
        object.__setattr__(self,'_used',True)
        rows=_rows(execute("""INSERT INTO identity.app_provider_revocation_token
            (token_ref,account_ref,provider,provider_subject_ref,client_id,ciphertext,key_ref)
            SELECT :target,a.account_ref,'kakao',b.provider_subject_ref,:client,decode(:cipher,'hex'),:key
            FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
            WHERE a.account_ref=:account AND a.state='ACTIVE' AND b.provider='kakao'
              AND b.provider_subject_ref=:subject AND EXISTS(SELECT 1 FROM service.app_account_participant t
                WHERE t.account_ref=a.account_ref AND t.participant_id=CAST(:person AS uuid))
            ON CONFLICT(account_ref) WHERE provider='kakao' DO NOTHING
            RETURNING token_ref""",dict(target=self._revision,account=account_ref,
                subject=identity['provider_subject_ref'],client=str(_app()),cipher=self._ciphertext.hex(),
                key=self._key,person=self._person),transaction_id=transaction_id,formatted=True))
        self._source_check(execute)
        if rows==[dict(token_ref=self._revision)]:
            object.__setattr__(self,'_persisted',True);return
        # Repeated logins retain the first encrypted verified target. Do not
        # overwrite ciphertext or turn one app user into repeated admin unlinks.
        reused=_rows(execute("""SELECT t.token_ref FROM identity.app_provider_revocation_token t
            JOIN identity.app_account a USING(account_ref) JOIN identity.app_auth_binding b USING(account_ref)
            WHERE a.account_ref=:account AND a.state='ACTIVE' AND t.provider='kakao'
              AND b.provider=t.provider AND b.provider_subject_ref=t.provider_subject_ref
              AND t.provider_subject_ref=:subject AND t.client_id=:client
              AND NOT EXISTS(SELECT 1 FROM service.app_stored_token_revoke j WHERE j.token_ref=t.token_ref)""",
            dict(account=account_ref,subject=identity['provider_subject_ref'],client=str(_app())),
            transaction_id=transaction_id,formatted=True))
        if rows or len(reused)!=1 or set(reused[0])!={'token_ref'}:
            raise RuntimeError('encrypted Kakao target storage unconfirmed')
        _ref(reused[0]['token_ref'],'original target')
        self._source_check(execute)
        object.__setattr__(self,'_persisted',True)

    def _source_check(self,execute):
        if self._source_checker is not None:
            self._source_checker(active=True)
            if self._source_db._binding()!=self._source_binding or execute!=self._source_db.execute:
                raise ValueError('same original Kakao login database required')
            return
        if self._context is not None:
            from .app_kakao_source_context import kakao_source_context
            kakao_source_context(self._context);self._context.require_active_request()
            if self._source_db._binding()!=self._source_binding or execute!=self._source_db.execute:
                raise ValueError('same original Kakao login source required')


class _KakaoAdminTargetCapture:
    def __init__(self,*,verifier,reference_key,cipher,deployment_context,clock=lambda:datetime.now(timezone.utc),random_bytes=secrets.token_bytes,source_db=None):
        self._context=_local(deployment_context,cipher)
        if self._context is not None:
            from tools.p3_a05_app_auth_data_api import AppAuthDataApi
            from tools.app_withdrawal_reader_context_capture import SOURCE
            from .app_withdrawal_provider_http import WithdrawalProviderHTTP
            request=getattr(verifier,'_request',None)
            if (type(source_db) is not AppAuthDataApi or source_db._binding()['resourceArn']!=SOURCE
                    or source_db._binding()['database']!='skinanalysis'
                    or type(getattr(request,'__self__',None)) is not WithdrawalProviderHTTP
                    or request.__self__._context is not self._context
                    or getattr(request,'__func__',None) is not WithdrawalProviderHTTP.kakao_verify):
                raise ValueError('same original Kakao source/verifier HTTP required')
        elif source_db is not None:raise ValueError('synthetic Kakao review has no operating source DB')
        if (type(verifier) is not KakaoAccessTokenVerifier or verifier._app_id!=_app()
                or type(reference_key) is not bytes or len(reference_key)<32
                or not callable(clock) or not callable(random_bytes)):
            raise ValueError('existing Kakao verifier/identity key and explicit local cipher required')
        self.verifier,self.reference_key,self.cipher=verifier,reference_key,cipher
        self.clock,self.random=clock,random_bytes
        self._source_db=source_db;self._source_binding=None if source_db is None else source_db._binding()
    def __repr__(self):return '<KakaoAdminTargetCaptureLocal redacted>'

    def _capture_policy(self):return policy()

    def _encrypt(self,plain,aad,identity):return self.cipher.encrypt(plain,aad)

    def _captured_source_checker(self):return None

    def capture(self,*,access_token,participant,current_token):
        self.check(active=True)
        person=require_server_participant_context(participant).participant_id
        if type(current_token) is not str or not re.fullmatch('[A-Za-z0-9_-]{32,200}',current_token):
            raise ValueError('original protection session required')
        try:subject=self.verifier(access_token)
        except PermissionError:raise PermissionError('Kakao login credential rejected') from None
        except Exception:raise RuntimeError('Kakao login identity unconfirmed') from None
        self.check(active=True)
        if not subject.isdecimal() or not 0<int(subject)<2**63:raise ValueError('verified Kakao Long ID required')
        identity=ProviderIdentityNormalizer('kakao',verify_credential=lambda _:subject,
            reference_key=self.reference_key,clock=self.clock).verify(access_token)
        nonce=self.random(32)
        if type(nonce) is not bytes or len(nonce)!=32:raise ValueError('fresh target revision required')
        revision='sha256:'+hashlib.sha256(nonce).hexdigest();binding=identity._normalized_assertion()['provider_subject_ref']
        plain=json.dumps(dict(version=1,app_id=_app(),user_id=subject),sort_keys=True,separators=(',',':')).encode()
        if len(plain)>self._capture_policy()['maximum_plaintext_bytes']:raise ValueError('bounded Kakao target required')
        try:encrypted=self._encrypt(plain,_aad(binding,revision,p=self._capture_policy()),identity)
        except Exception:raise RuntimeError('Kakao target encryption unconfirmed') from None
        if type(encrypted) is not bytes or not 29<=len(encrypted)<=self._capture_policy()['maximum_ciphertext_bytes']:
            raise RuntimeError('Kakao target encryption unconfirmed')
        return CapturedKakaoAdminTarget(identity=identity,ciphertext=encrypted,key=self.cipher.key_ref,
            revision=revision,person=person,session=hashlib.sha256(current_token.encode()).hexdigest(),
            access_digest=hashlib.sha256(access_token.encode()).hexdigest(),clock=self.clock,
            context=self._context,source_db=self._source_db,source_checker=self._captured_source_checker(),
            policy_checker=self._capture_policy,_issuer=_ISSUER)

    def check(self,*,active=False):
        if self._context is not None:
            from .app_kakao_source_context import kakao_source_context
            kakao_source_context(self._context)
            if active:self._context.require_active_request()
            if self._source_db._binding()!=self._source_binding:raise ValueError('same original Kakao source required')

    def request_scope(self):
        return self._context.request_scope() if self._context is not None else nullcontext()


class KakaoAdminTargetCaptureLocal(_KakaoAdminTargetCapture):
    """Existing exact TEST/local admission for the shared capture algorithm."""


class KakaoAdminTargetUnlinkLocal:
    """One synthetic closed target, durable no-replay admission, then exact ACK."""
    def __init__(self,db,*,request,cipher,reference_key,admin_key_loader,deployment_context,stored_repository=None):
        self._context=_local(deployment_context,cipher)
        if self._context is not None:
            from .app_kakao_admin_material_local import KakaoAdminMaterialLoader
            from .app_stored_kakao_target_repository import StoredKakaoTargetRepository
            from .app_withdrawal_provider_http import WithdrawalProviderHTTP
            if (type(admin_key_loader) is not KakaoAdminMaterialLoader or admin_key_loader._context is not self._context
                    or type(stored_repository) is not StoredKakaoTargetRepository or db is not stored_repository
                    or stored_repository._context is not self._context
                    or type(getattr(request,'__self__',None)) is not WithdrawalProviderHTTP
                    or request.__self__._context is not self._context
                    or getattr(request,'__func__',None) is not WithdrawalProviderHTTP.kakao_admin_unlink):
                raise ValueError('pinned Kakao admin material bootstrap is not prepared')
            admin_key_loader.check_prepared();stored_repository.check()
        if (not callable(request) or not callable(admin_key_loader)
                or type(reference_key) is not bytes or len(reference_key)<32
                or any(not callable(getattr(db,n,None)) for n in ('execute','begin','commit','rollback'))):
            raise ValueError('explicit synthetic closed-target adapters required')
        self.execute,self.begin,self.commit,self.rollback=db.execute,db.begin,db.commit,db.rollback
        self.request,self.cipher,self.reference_key,self.loader=request,cipher,reference_key,admin_key_loader
        if stored_repository is not None:
            from .app_stored_kakao_target_repository import StoredKakaoTargetRepository
            if type(stored_repository) is not StoredKakaoTargetRepository or db is not stored_repository:
                raise ValueError('same fixed Kakao target repository required')
        self.stored_repository=stored_repository
        self._admission=Lock()
    def __repr__(self):return '<KakaoAdminTargetUnlinkLocal redacted>'

    def _target(self,row,revision):
        try:plain=self.cipher.decrypt(bytes.fromhex(row['ciphertext']),_aad(row['provider_subject_ref'],revision),key_ref=row['key_ref'])
        except Exception:raise ValueError('Kakao target authentication unconfirmed') from None
        if type(plain) is not bytes or not 1<=len(plain)<=policy()['maximum_plaintext_bytes']:
            raise ValueError('bounded authenticated Kakao target required')
        try:value=json.loads(plain,object_pairs_hook=_unique_object)
        except Exception:raise ValueError('authenticated Kakao target unconfirmed') from None
        if (type(value) is not dict or set(value)!={'version','app_id','user_id'}
                or type(value['version']) is not int or value['version']!=1
                or type(value['app_id']) is not int or value['app_id']!=_app()
                or type(value['user_id']) is not str or not re.fullmatch('[1-9][0-9]{0,18}',value['user_id'])
                or int(value['user_id'])>=2**63):raise ValueError('same Kakao app target required')
        subject=ProviderIdentityNormalizer('kakao',verify_credential=lambda _:value['user_id'],
            reference_key=self.reference_key).verify('local-decrypted-target')._normalized_assertion()['provider_subject_ref']
        if not hmac.compare_digest(subject,row['provider_subject_ref']):raise ValueError('same bound Kakao target required')
        return value['user_id']

    def revoke_one(self,*,account_ref,token_ref,evidence):
        if self.stored_repository is not None:raise ValueError('fixed Kakao helpers required')
        p=policy();_ref(account_ref,'account');_ref(token_ref,'target')
        if not self._admission.acquire(blocking=False):raise RuntimeError('one local target invocation only')
        if type(evidence) is not ServerWithdrawalRestoreEvidence:raise ValueError('authoritative closure evidence required')
        entries=[e for e in evidence._entries if e.account_ref==account_ref]
        if len(entries)!=1:raise ValueError('same closed Kakao account required')
        entry=entries[0];args=dict(account=account_ref,target=token_ref,event=entry.event_hash,
            withdrawn=entry.withdrawn_at,client=str(_app()))
        def reserve(tx):
            _check_withdrawal_freshness(self.execute,evidence,transaction_id=tx)
            rows=_rows(self.execute("""SELECT b.provider_subject_ref,encode(t.ciphertext,'hex') AS ciphertext,t.key_ref
                FROM identity.app_provider_revocation_token t JOIN identity.app_account a USING(account_ref)
                JOIN identity.app_auth_binding b ON b.account_ref=t.account_ref AND b.provider=t.provider
                  AND b.provider_subject_ref=t.provider_subject_ref
                WHERE a.account_ref=:account AND t.token_ref=:target AND t.provider='kakao' AND t.client_id=:client
                  AND a.state='WITHDRAWN' AND a.withdrawn_at=CAST(:withdrawn AS timestamptz)
                  AND EXISTS(SELECT 1 FROM audit.access_event WHERE subject_ref=:account AND event_hash=:event
                    AND actor_role='participant' AND action='app_account_withdrawal_requested'
                    AND zone='app_account_history' AND outcome='allowed') FOR UPDATE OF t,a,b""",
                args,transaction_id=tx,formatted=True))
            if len(rows)!=1:raise ValueError('same stored withdrawn Kakao target required')
            row=rows[0];subject=self._target(row,token_ref)
            receipt=_rows(self.execute("""INSERT INTO service.app_stored_token_revoke(token_ref,account_ref,withdrawal_event_hash,state)
                VALUES(:target,:account,:event,'RESERVED') ON CONFLICT DO NOTHING RETURNING token_ref""",
                args,transaction_id=tx,formatted=True))
            if receipt!=[dict(token_ref=token_ref)]:raise ValueError('Kakao unlink reserved; no replay')
            return subject,row
        subject,original=_transaction(self,reserve)
        if not self._dispatch_target(subject):return dict(provider_acknowledged=False,target_deleted=False,whole_deletion_completed=False)
        def settle(tx):
            _check_withdrawal_freshness(self.execute,evidence,transaction_id=tx)
            bound={**args,**original}
            rows=_rows(self.execute("""UPDATE service.app_stored_token_revoke j SET state='ACKNOWLEDGED'
                FROM identity.app_account a WHERE j.token_ref=:target AND j.account_ref=:account
                  AND j.withdrawal_event_hash=:event AND j.state='RESERVED' AND a.account_ref=j.account_ref
                  AND a.state='WITHDRAWN' AND a.withdrawn_at=CAST(:withdrawn AS timestamptz) RETURNING j.token_ref""",
                bound,transaction_id=tx,formatted=True))
            if rows!=[dict(token_ref=token_ref)]:raise RuntimeError('same Kakao closure ACK unconfirmed')
            rows=_rows(self.execute("""DELETE FROM identity.app_provider_revocation_token t
                WHERE t.token_ref=:target AND t.account_ref=:account AND t.provider='kakao' AND t.client_id=:client
                  AND t.provider_subject_ref=:provider_subject_ref AND encode(t.ciphertext,'hex')=:ciphertext AND t.key_ref=:key_ref
                  AND EXISTS(SELECT 1 FROM identity.app_auth_binding b WHERE b.account_ref=t.account_ref
                    AND b.provider='kakao' AND b.provider_subject_ref=t.provider_subject_ref) RETURNING t.token_ref""",
                bound,transaction_id=tx,formatted=True))
            if rows!=[dict(token_ref=token_ref)]:raise RuntimeError('original Kakao target deletion unconfirmed')
        _transaction(self,settle)
        return dict(provider_acknowledged=True,target_deleted=True,whole_deletion_completed=False)

    def _dispatch_target(self,subject):
        from urllib.parse import urlencode
        p=policy()
        try:key=self.loader()
        except Exception:raise RuntimeError('Kakao admin material unconfirmed') from None
        if self._context is not None:
            from .app_kakao_admin_material_local import KakaoAdminMaterial
            if type(key) is not KakaoAdminMaterial:raise ValueError('same pinned Kakao material required')
            key.check(self._context);secret=key._key
        else:
            if (type(key) is not dict or set(key)!={'app_id','allowed_API','key'} or type(key['app_id']) is not int
                    or key['app_id']!=_app() or key['allowed_API']!=p['admin_key_allowed_API']
                    or type(key['key']) is not str or not re.fullmatch('[A-Za-z0-9_-]{16,256}',key['key'])):
                raise ValueError('same app unlink-only admin material required')
            secret=key['key']
        ack=False
        try:
            response=self.request(p['unlink_url'],headers={'Authorization':'KakaoAK '+secret,
                'Content-Type':'application/x-www-form-urlencoded;charset=utf-8','Accept':'application/json'},
                data=urlencode(dict(target_id_type='user_id',target_id=subject)).encode(),
                timeout=p['http_timeout_seconds'],allow_redirects=False)
            if (type(response.status_code) is int and response.status_code==200
                    and type(response.content) is bytes and len(response.content)<=p['maximum_response_bytes']):
                value=json.loads(response.content,object_pairs_hook=_unique_object)
                ack=type(value) is dict and set(value)=={'id'} and type(value['id']) is int and str(value['id'])==subject
        except Exception:pass
        return ack

    def revoke_closed_target(self,*,account_ref,token_ref):
        if self.stored_repository is None:raise ValueError('fixed Kakao target repository required')
        if not self._admission.acquire(blocking=False):raise RuntimeError('one local target invocation only')
        original=self.stored_repository.reserve(account_ref=account_ref,token_ref=token_ref,client_id=str(_app()))
        subject=self._target(original,token_ref)
        if not self._dispatch_target(subject):return dict(provider_acknowledged=False,target_deleted=False,whole_deletion_completed=False)
        _transaction(self,lambda tx:self.stored_repository.settle(tx,account_ref=account_ref,token_ref=token_ref,original=original))
        return dict(provider_acknowledged=True,target_deleted=True,whole_deletion_completed=False)
