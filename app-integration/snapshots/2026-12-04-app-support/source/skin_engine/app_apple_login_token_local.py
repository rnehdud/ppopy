"""Original-login token capture and later no-reauth revoke, explicit TEST only.

No HTTP/KMS/key discovery defaults, credential logging, routes or activation.
The original verified login identity is checked again against the code response.
Only ciphertext enters the account transaction. Stored tokens are consumed only
under separately issued, fresh withdrawal evidence; service closure is separate.
"""
from datetime import datetime, timezone
import base64
import hashlib
import hmac
import json
import re
import secrets
from contextlib import nullcontext
from urllib.parse import urlencode

from .app_account_postgres import _rows
from .app_apple_identity import _unique_object
from .app_apple_nonce import PostgresAppleLoginNonce
from .app_identity import _ref, require_server_identity_context
from .app_withdrawal_restore import (
    ServerWithdrawalRestoreEvidence, _check_withdrawal_freshness, _time,
)
from .config_loader import load

_ISSUER = object()
_OPAQUE = re.compile(r"[A-Za-z0-9._~+/=-]+\Z")


def _policy():
    p = load("app_apple_login_token_local")
    kms = p.get('kms_transport', {})
    helpers=p.get('stored_token_helpers')
    handoff=load('app_apple_login_handoff')
    if (p.get("scope") != "explicit_TEST_original_login_token_candidate"
            or type(p.get('original_login_capture_selected')) is not bool
            or handoff!={'version':'1.0.0','scope':'explicit_TEST_original_apple_login_handoff',
                'selected':p.get('original_login_capture_selected'),'client_id':'com.miraylab.poppy'}
            or type(handoff.get('selected')) is not bool
            or type(p.get('maximum_revoke_tokens_per_run')) is not int or not 1<=p['maximum_revoke_tokens_per_run']<=10
            or type(p.get('maximum_job_sdk_calls')) is not int or not 1<=p['maximum_job_sdk_calls']<=200
            or type(helpers) is not dict or set(helpers)!={'pending','reserve','settle'}
            or any(type(v) is not str or not re.fullmatch('[0-9a-f]{64}',v) for v in helpers.values())
            or any(p.get(k) is not False for k in (
                "runtime_registered", "public_enabled", "provider_live_calls_authorized",
                "automatic_retry", "whole_erasure_receipt", "stored_plaintext", "research_export_allowed"))
            or p.get("token_url") != "https://appleid.apple.com/auth/token"
            or p.get("revoke_url") != "https://appleid.apple.com/auth/revoke"
            or any(type(p.get(k)) is not int or p[k] != v for k, v in {
                "http_timeout_seconds": 3, "maximum_response_bytes": 16384,
                "maximum_code_bytes": 1024, "maximum_token_bytes": 4096,
                "maximum_ciphertext_bytes": 8192, "maximum_verification_age_seconds": 30,
                "maximum_client_secret_lifetime_seconds":300}.items())
            or type(kms) is not dict or type(kms.get('maximum_attempts')) is not int or kms['maximum_attempts'] != 1
            or type(kms.get('reviewed_key_arn')) is not str or not re.fullmatch(
                r'arn:aws:kms:ap-northeast-2:000000000000:key/[0-9a-f-]{36}',kms['reviewed_key_arn'])
            or type(kms.get('timeout_seconds')) is not int or not 1 <= kms['timeout_seconds'] <= 3
            or type(kms.get('maximum_associated_data_bytes')) is not int or not 1 <= kms['maximum_associated_data_bytes'] <= 4096
            or kms.get('encryption_context') != {'project':'SkinAnalysis','purpose':'app-provider-revocation-token-v1'}):
        raise RuntimeError("local Apple token lifecycle policy unavailable")
    return p


def require_token_context(value, *, active=False):
    if type(value) is str and value=='synthetic_test':return None
    from .app_withdrawal_test_request_context import WithdrawalTestRequestContext
    if type(value) is not WithdrawalTestRequestContext:
        raise ValueError('synthetic test or existing sealed TEST provider context required')
    value.require_provider_admission()
    if active:value.require_active_request()
    return value


def _opaque(value, maximum):
    return type(value) is str and 16 <= len(value) <= maximum and _OPAQUE.fullmatch(value) is not None


def _stored_token_bytes(value):
    try:
        if type(value) is not bytes or not _opaque(value.decode('ascii'),_policy()['maximum_token_bytes']):
            raise ValueError()
    except Exception:raise ValueError('stored token authentication failed') from None
    return value


def _aad(subject, client, revision):
    return json.dumps(["apple-refresh-v1", "apple", client, subject, revision], separators=(",", ":")).encode()


def _transaction(db, work):
    tx = db.begin()
    try:
        value = work(tx)
    except Exception:
        db.rollback(tx)
        raise
    # A COMMIT exception may hide success: no rollback, HTTP or replay follows.
    db.commit(tx)
    return value


class AppleLoginClientSecretLocal:
    """Short-lived Apple client JWT from an explicitly provided signing key.

    This signs a server client credential, not a user identity/session token.
    It never loads keys, issues consent, contacts Apple or records key material.
    """
    def __init__(self, *, signing_key, team_id, key_id, client_id,
                 clock=lambda:datetime.now(timezone.utc)):
        from cryptography.hazmat.primitives.asymmetric import ec
        _policy()
        if (not isinstance(signing_key,ec.EllipticCurvePrivateKey) or not isinstance(signing_key.curve,ec.SECP256R1)
                or any(type(v) is not str or not re.fullmatch(r'[A-Z0-9]{10}',v) for v in (team_id,key_id))
                or type(client_id) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{2,199}',client_id)
                or not callable(clock)):
            raise ValueError('explicit Apple P-256 key/team/client binding required')
        self._key,self._team,self._kid,self._client,self._clock=signing_key,team_id,key_id,client_id,clock

    def __repr__(self):return '<AppleLoginClientSecretLocal redacted>'

    def __call__(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec,utils
        p=_policy();now=self._clock()
        if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset().total_seconds()!=0:
            raise ValueError('trusted UTC signing clock required')
        at=int(now.timestamp())
        claims={'iss':self._team,'iat':at,'exp':at+p['maximum_client_secret_lifetime_seconds'],
            'aud':'https://appleid.apple.com','sub':self._client}
        encode=lambda raw:base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
        message='.'.join(encode(json.dumps(v,separators=(',',':')).encode()) for v in ({'alg':'ES256','kid':self._kid},claims))
        r,s=utils.decode_dss_signature(self._key.sign(message.encode(),ec.ECDSA(hashes.SHA256())))
        return message+'.'+encode(r.to_bytes(32,'big')+s.to_bytes(32,'big'))


class CapturedAppleLoginToken:
    """Non-JSON, original-session-bound encrypted grant; never a client receipt."""
    __slots__ = ("_subject", "_client", "_revision", "_ciphertext", "_key", "_participant",
                 "_session_digest", "_nonce_digest", "_code_ref", "_used", "_policy_check")

    def __init__(self, *, subject, client, revision, ciphertext, key, participant,
                 session_digest, nonce_digest, code_ref, policy_check=_policy, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("server-verified Apple code response required")
        for k, v in dict(subject=subject, client=client, revision=revision, ciphertext=ciphertext,
                         key=key, participant=participant, session_digest=session_digest,
                         nonce_digest=nonce_digest, code_ref=code_ref, used=False, policy_check=policy_check).items():
            object.__setattr__(self, "_" + k, v)

    def __repr__(self):
        return "<CapturedAppleLoginToken redacted>"

    def __setattr__(self, name, value):
        raise AttributeError("captured grant is immutable")

    def persist(self, execute, *, transaction_id, account_ref, identity, participant_id,
                old_token_digest_hex, apple_nonce_digest_hex):
        self._policy_check()
        _ref(account_ref, "account_ref")
        if (self._used or identity["provider"] != "apple"
                or identity["provider_subject_ref"] != self._subject
                or participant_id != self._participant or old_token_digest_hex != self._session_digest
                or apple_nonce_digest_hex != self._nonce_digest):
            raise ValueError("captured token belongs to another login")
        object.__setattr__(self, "_used", True)
        rows = _rows(execute("""INSERT INTO identity.app_provider_revocation_token
            (token_ref,account_ref,provider,provider_subject_ref,client_id,ciphertext,key_ref)
            SELECT :revision,a.account_ref,'apple',b.provider_subject_ref,:client,decode(:cipher,'hex'),:key
            FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
            WHERE a.account_ref=:account AND a.state='ACTIVE'
              AND b.provider='apple' AND b.provider_subject_ref=:subject
            RETURNING token_ref""", dict(revision=self._revision, account=account_ref,
                subject=self._subject, client=self._client, cipher=self._ciphertext.hex(), key=self._key),
            transaction_id=transaction_id, formatted=True))
        if rows != [{"token_ref": self._revision}]:
            raise RuntimeError("encrypted login token storage unconfirmed")
        moved = _rows(execute("""UPDATE service.app_apple_code_dispatch
            SET state='BOUND',ciphertext=NULL,provider_subject_ref=NULL,client_id=NULL,key_ref=NULL
            WHERE encode(code_ref,'hex')=:code AND encode(nonce_digest,'hex')=:nonce
              AND encode(session_digest,'hex')=:session AND state='CAPTURED' AND token_ref=:token
              AND provider_subject_ref=:subject AND client_id=:client AND key_ref=:key
              AND encode(ciphertext,'hex')=:cipher AND expires_at>now()
            RETURNING token_ref""", dict(code=self._code_ref, nonce=self._nonce_digest,
                session=self._session_digest, token=self._revision, subject=self._subject,
                client=self._client, key=self._key, cipher=self._ciphertext.hex()),
            transaction_id=transaction_id, formatted=True))
        if moved != [{"token_ref": self._revision}]:
            raise RuntimeError("same staged login token transfer unconfirmed")


class _AppleLoginTokenCapture:
    """Shared reserve/exchange/stage algorithm; concrete adapters own admission."""
    def _capture_policy(self):raise NotImplementedError
    def _capture_context(self,value):raise NotImplementedError
    def _check_capture_context(self):raise NotImplementedError

    def __init__(self, execute, begin, commit, rollback, *, request, client_secret,
                 client_id, normalizer_factory, cipher, code_reference_key,
                 clock=lambda: datetime.now(timezone.utc), deployment_context, apple_keys_loader=None):
        self._capture_policy()
        self._context=self._capture_context(deployment_context)
        if (not callable(request)
                or not callable(client_secret) or not callable(normalizer_factory)
                or any(not callable(getattr(cipher, k, None)) for k in ("encrypt", "decrypt"))
                or type(getattr(cipher, "key_ref", None)) is not str or not 1 <= len(cipher.key_ref) <= 256
                or type(code_reference_key) is not bytes or len(code_reference_key) < 32
                or type(client_id) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{2,199}", client_id)):
            raise ValueError("explicit synthetic server adapters required")
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback
        self.request, self.client_secret, self.client_id = request, client_secret, client_id
        self.normalizer_factory, self.cipher, self.reference_key = normalizer_factory, cipher, code_reference_key
        self.clock = clock
        self.apple_keys_loader=apple_keys_loader

    def request_scope(self):
        return self._context.request_scope() if self._context is not None else nullcontext()

    def capture(self, *, identity, authorization_code, nonce, participant, current_token):
        self._check_capture_context()
        p = self._capture_policy()
        verified = require_server_identity_context(identity)
        now = self.clock()
        if (verified.provider != "apple" or not isinstance(now, datetime) or now.tzinfo is None
                or now.utcoffset().total_seconds() != 0
                or not 0 <= (now - verified.verified_at).total_seconds() <= p["maximum_verification_age_seconds"]
                or not _opaque(authorization_code, p["maximum_code_bytes"])):
            raise ValueError("current verified original Apple login required")
        person, session = PostgresAppleLoginNonce._session(participant, current_token)
        digest = PostgresAppleLoginNonce.digest_nonce(nonce)
        subject = verified._normalized_assertion()["provider_subject_ref"]
        code_ref = hmac.new(self.reference_key, b"apple-login-code\0" + authorization_code.encode(), hashlib.sha256).hexdigest()

        def reserve(tx):
            rows = _rows(self.execute("""INSERT INTO service.app_apple_code_dispatch
                (code_ref,nonce_digest,session_digest,expires_at,provider_subject_ref,client_id)
                SELECT decode(:code,'hex'),n.nonce_digest,n.session_token_digest,n.expires_at,:subject,:client
                FROM service.app_apple_login_nonce n JOIN service.participant_session s USING(participant_id)
                WHERE n.participant_id=CAST(:person AS uuid)
                  AND encode(n.nonce_digest,'hex')=:nonce AND encode(n.session_token_digest,'hex')=:session
                  AND s.token_digest=n.session_token_digest AND n.expires_at>now() AND s.expires_at>now()
                ON CONFLICT DO NOTHING RETURNING encode(code_ref,'hex') AS code_ref""",
                dict(code=code_ref, person=person, nonce=digest, session=session,subject=subject,client=self.client_id), transaction_id=tx, formatted=True))
            if rows != [{"code_ref": code_ref}]:
                raise RuntimeError("Apple code exchange already reserved or challenge changed")
        _transaction(self, reserve)
        try:
            response = self.request(p["token_url"], headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                data=urlencode(dict(client_id=self.client_id, client_secret=self.client_secret(),
                    code=authorization_code, grant_type="authorization_code")).encode("ascii"),
                timeout=p["http_timeout_seconds"], allow_redirects=False)
            if type(response.status_code) is not int or response.status_code != 200 or type(response.content) is not bytes or len(response.content) > p["maximum_response_bytes"]:
                raise ValueError("unconfirmed token response")
            body = json.loads(response.content, object_pairs_hook=_unique_object)
            if (type(body) is not dict or set(body) != {"access_token", "refresh_token", "id_token", "token_type", "expires_in"}
                    or type(body["token_type"]) is not str or body["token_type"].lower() != "bearer"
                    or type(body["expires_in"]) is not int or body["expires_in"] <= 0
                    or any(not _opaque(body[k], p["maximum_token_bytes"]) for k in ("access_token", "refresh_token"))):
                raise ValueError("unconfirmed token response")
            exchanged = require_server_identity_context(self.normalizer_factory(nonce).verify(body["id_token"]))
            subject = verified._normalized_assertion()["provider_subject_ref"]
            if exchanged.provider != "apple" or exchanged._normalized_assertion()["provider_subject_ref"] != subject:
                raise ValueError("Apple code subject mismatch")
            if not 0 <= (self.clock() - verified.verified_at).total_seconds() <= p["maximum_verification_age_seconds"]:
                raise ValueError("original identity expired during exchange")
            revision = "sha256:" + secrets.token_hex(32)
            ciphertext = self.cipher.encrypt(body["refresh_token"].encode("ascii"), _aad(subject, self.client_id, revision))
            if type(ciphertext) is not bytes or not 29 <= len(ciphertext) <= p["maximum_ciphertext_bytes"]:
                raise ValueError("bounded encrypted token required")
            # Keep the verified encrypted grant durable if the subsequent
            # account/session transaction fails. No raw token/code enters SQL.
            def stage(tx):
                rows = _rows(self.execute("""UPDATE service.app_apple_code_dispatch
                    SET state='CAPTURED',token_ref=:token,provider_subject_ref=:subject,
                        client_id=:client,ciphertext=decode(:cipher,'hex'),key_ref=:key
                    WHERE encode(code_ref,'hex')=:code AND encode(nonce_digest,'hex')=:nonce
                      AND encode(session_digest,'hex')=:session AND state='RESERVED' AND expires_at>now()
                    RETURNING token_ref""", dict(token=revision, subject=subject, client=self.client_id,
                        cipher=ciphertext.hex(), key=self.cipher.key_ref, code=code_ref, nonce=digest, session=session),
                    transaction_id=tx, formatted=True))
                if rows != [{"token_ref": revision}]:
                    raise RuntimeError("encrypted capture staging unconfirmed")
            _transaction(self, stage)
            return CapturedAppleLoginToken(subject=subject, client=self.client_id, revision=revision,
                ciphertext=ciphertext, key=self.cipher.key_ref, participant=person,
                session_digest=session, nonce_digest=digest, code_ref=code_ref, policy_check=self._capture_policy, _issuer=_ISSUER)
        except Exception:
            raise RuntimeError("Apple login token capture unconfirmed; do not replay this code") from None

    def recover_captured(self, *, identity, nonce, participant, current_token):
        """Explicit same-login DB reconciliation; never resend a code to Apple.

        The original challenge/session deadline is retained. RESERVED, BOUND,
        expired and foreign rows cannot be transformed into a new login grant.
        This is not automatically invoked after any uncertain response.
        """
        self._check_capture_context()
        p = self._capture_policy()
        verified = require_server_identity_context(identity)
        now = self.clock()
        if (verified.provider != "apple" or not isinstance(now, datetime) or now.tzinfo is None
                or now.utcoffset().total_seconds() != 0
                or not 0 <= (now - verified.verified_at).total_seconds() <= p["maximum_verification_age_seconds"]):
            raise ValueError("current original Apple identity required for reconciliation")
        person, session = PostgresAppleLoginNonce._session(participant, current_token)
        digest = PostgresAppleLoginNonce.digest_nonce(nonce)
        subject = verified._normalized_assertion()["provider_subject_ref"]
        rows = _rows(self.execute("""SELECT encode(d.code_ref,'hex') AS code_ref,d.token_ref,
                encode(d.ciphertext,'hex') AS ciphertext,d.key_ref
            FROM service.app_apple_code_dispatch d
            JOIN service.app_apple_login_nonce n ON n.nonce_digest=d.nonce_digest
            JOIN service.participant_session s ON s.participant_id=n.participant_id
            WHERE n.participant_id=CAST(:person AS uuid) AND d.state='CAPTURED'
              AND encode(d.nonce_digest,'hex')=:nonce AND encode(d.session_digest,'hex')=:session
              AND d.session_digest=n.session_token_digest AND s.token_digest=d.session_digest
              AND d.expires_at>now() AND n.expires_at>now() AND s.expires_at>now()
              AND d.provider_subject_ref=:subject AND d.client_id=:client""",
            dict(person=person, nonce=digest, session=session, subject=subject, client=self.client_id), formatted=True))
        if len(rows) != 1:
            raise ValueError("same unexpired staged Apple capture required")
        row = rows[0]
        encrypted = bytes.fromhex(row["ciphertext"])
        plain = self.cipher.decrypt(encrypted, _aad(subject, self.client_id, row["token_ref"]), key_ref=row["key_ref"])
        if type(plain) is not bytes or not _opaque(plain.decode("ascii"), p["maximum_token_bytes"]):
            raise ValueError("staged token authentication failed")
        return CapturedAppleLoginToken(subject=subject, client=self.client_id, revision=row["token_ref"],
            ciphertext=encrypted, key=row["key_ref"], participant=person,
            session_digest=session, nonce_digest=digest, code_ref=row["code_ref"], policy_check=self._capture_policy, _issuer=_ISSUER)


class AppleLoginTokenCaptureLocal(_AppleLoginTokenCapture):
    """Existing TEST-only admission over the shared original capture algorithm."""
    def _capture_policy(self):return _policy()
    def _capture_context(self,value):return require_token_context(value)
    def _check_capture_context(self):
        if self._context is not None:require_token_context(self._context,active=True)


class AppleStoredTokenRevokeLocal:
    """One reserved refresh token; no fresh credential, auth UI or account closure."""
    def __init__(self, execute, begin, commit, rollback, *, request, client_secret,
                 client_id, cipher, deployment_context, stored_repository=None):
        _policy()
        self._context=require_token_context(deployment_context)
        if (not callable(request) or not callable(client_secret)
                or not callable(getattr(cipher, "decrypt", None))):
            raise ValueError("explicit revoke adapters required")
        if stored_repository is not None:
            from .app_stored_apple_token_repository import StoredAppleTokenRepository
            if (type(stored_repository) is not StoredAppleTokenRepository
                    or stored_repository._context is not self._context
                    or any(getattr(stored_repository,k)!=v for k,v in
                        zip(('execute','begin','commit','rollback'),(execute,begin,commit,rollback)))):
                raise ValueError('same source token repository required')
        elif self._context is not None:
            raise ValueError('source-guarded helper repository required')
        self.stored_repository=stored_repository
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback
        self.request, self.client_secret, self.client_id, self.cipher = request, client_secret, client_id, cipher

    def revoke_one(self, *, account_ref, token_ref, evidence):
        if self._context is not None:raise PermissionError('sealed source uses closed-token helper entry only')
        p = _policy()
        _ref(account_ref, "account_ref"); _ref(token_ref, "token_ref")
        if type(evidence) is not ServerWithdrawalRestoreEvidence:
            raise ValueError("separately read withdrawal authority required")
        entries = [e for e in evidence._entries if e.account_ref == account_ref]
        if len(entries) != 1:
            raise ValueError("same closed account authority required")
        authority = entries[0]

        def reserve(tx):
            _check_withdrawal_freshness(self.execute, evidence, transaction_id=tx)
            # Existing credential and reservation foreign keys keep the account
            # from disappearing. The revoker needs no account UPDATE privilege.
            # WITHDRAWN is terminal on the admitted source; settlement rechecks it.
            account = _rows(self.execute("""SELECT withdrawn_at FROM identity.app_account
                WHERE account_ref=:account AND state='WITHDRAWN'""",
                {"account": account_ref}, transaction_id=tx, formatted=True))
            if len(account) != 1 or _time(account[0]["withdrawn_at"]) != _time(authority.withdrawn_at):
                raise ValueError("closed account changed")
            rows = _rows(self.execute("""SELECT t.provider_subject_ref,t.client_id,
                    encode(t.ciphertext,'hex') AS ciphertext,t.key_ref
                FROM identity.app_provider_revocation_token t
                JOIN identity.app_auth_binding b ON b.account_ref=t.account_ref
                    AND b.provider=t.provider AND b.provider_subject_ref=t.provider_subject_ref
                WHERE t.token_ref=:token AND t.account_ref=:account AND t.provider='apple'
                  AND EXISTS (SELECT 1 FROM audit.access_event WHERE subject_ref=:account
                    AND actor_role='participant' AND zone='app_account_history'
                    AND action='app_account_withdrawal_requested' AND outcome='allowed' AND event_hash=:event)
                FOR UPDATE OF t""", dict(token=token_ref, account=account_ref, event=authority.event_hash),
                transaction_id=tx, formatted=True))
            if not rows:
                # A verified capture can outlive a failed account transaction.
                # The same account's later committed closure authorizes adopting
                # that ciphertext solely for revocation, never for a new login.
                pending = _rows(self.execute("""SELECT d.provider_subject_ref,d.client_id,
                    encode(d.ciphertext,'hex') AS ciphertext,d.key_ref
                    FROM service.app_apple_code_dispatch d JOIN identity.app_auth_binding b
                      ON b.provider='apple' AND b.provider_subject_ref=d.provider_subject_ref
                    WHERE d.token_ref=:token AND d.state='CAPTURED' AND b.account_ref=:account
                      AND EXISTS (SELECT 1 FROM audit.access_event WHERE subject_ref=:account
                        AND actor_role='participant' AND zone='app_account_history'
                        AND action='app_account_withdrawal_requested' AND outcome='allowed' AND event_hash=:event)
                    FOR UPDATE OF d""",dict(token=token_ref,account=account_ref,event=authority.event_hash),transaction_id=tx,formatted=True))
                if len(pending)==1 and pending[0]['client_id']==self.client_id:
                    value=pending[0]
                    adopted=_rows(self.execute("""INSERT INTO identity.app_provider_revocation_token
                        (token_ref,account_ref,provider,provider_subject_ref,client_id,ciphertext,key_ref)
                        VALUES(:token,:account,'apple',:subject,:client,decode(:cipher,'hex'),:key) RETURNING token_ref""",
                        dict(token=token_ref,account=account_ref,subject=value['provider_subject_ref'],client=self.client_id,
                            cipher=value['ciphertext'],key=value['key_ref']),transaction_id=tx,formatted=True))
                    if adopted != [{'token_ref':token_ref}]:raise RuntimeError('staged credential adoption unconfirmed')
                    moved=_rows(self.execute("""UPDATE service.app_apple_code_dispatch SET state='BOUND',
                        ciphertext=NULL,provider_subject_ref=NULL,client_id=NULL,key_ref=NULL
                        WHERE token_ref=:token AND state='CAPTURED' AND encode(ciphertext,'hex')=:cipher RETURNING token_ref""",
                        dict(token=token_ref,cipher=value['ciphertext']),transaction_id=tx,formatted=True))
                    if moved != [{'token_ref':token_ref}]:raise RuntimeError('staged credential transfer unconfirmed')
                    rows=pending
            if len(rows) != 1 or rows[0]["client_id"] != self.client_id:
                raise ValueError("same stored Apple binding required")
            row = rows[0]
            plain = self.cipher.decrypt(bytes.fromhex(row["ciphertext"]),
                _aad(row["provider_subject_ref"], self.client_id, token_ref), key_ref=row["key_ref"])
            _stored_token_bytes(plain)
            reserved = _rows(self.execute("""INSERT INTO service.app_stored_token_revoke
                (token_ref,account_ref,withdrawal_event_hash,state) VALUES(:token,:account,:event,'RESERVED')
                ON CONFLICT DO NOTHING RETURNING token_ref""", dict(token=token_ref, account=account_ref, event=authority.event_hash),
                transaction_id=tx, formatted=True))
            if reserved != [{"token_ref": token_ref}]:
                raise ValueError("stored token already reserved; reconciliation required")
            return plain, row
        token, original = _transaction(self, reserve)
        def settle(tx):
            # Closure and the token-to-event reservation remain immutable after
            # dispatch. Provider success alone cannot delete another credential.
            rows = _rows(self.execute("""UPDATE service.app_stored_token_revoke j SET state='ACKNOWLEDGED'
                FROM identity.app_account a WHERE j.token_ref=:token AND j.account_ref=:account
                  AND j.withdrawal_event_hash=:event AND j.state='RESERVED'
                  AND a.account_ref=j.account_ref AND a.state='WITHDRAWN'
                  AND a.withdrawn_at=CAST(:withdrawn AS timestamptz) RETURNING j.token_ref""",
                dict(token=token_ref, account=account_ref, event=authority.event_hash, withdrawn=authority.withdrawn_at),
                transaction_id=tx, formatted=True))
            if rows != [{"token_ref": token_ref}]:
                raise RuntimeError("same closure acknowledgement unconfirmed")
            deleted = _rows(self.execute("""DELETE FROM identity.app_provider_revocation_token
                WHERE token_ref=:token AND account_ref=:account
                  AND client_id=:client AND provider_subject_ref=:subject AND key_ref=:key
                  AND encode(ciphertext,'hex')=:cipher RETURNING token_ref""",
                dict(token=token_ref, account=account_ref, client=self.client_id,
                    subject=original["provider_subject_ref"], key=original["key_ref"], cipher=original["ciphertext"]),
                transaction_id=tx, formatted=True))
            if deleted != [{"token_ref": token_ref}]:
                raise RuntimeError("original stored credential deletion unconfirmed")
        return self._dispatch_reserved(token,settle)

    def revoke_closed_token(self, *, account_ref, token_ref):
        if self.stored_repository is None:raise ValueError('source-guarded stored-token repository required')
        if self._context is not None:require_token_context(self._context,active=True)
        original=self.stored_repository.reserve(account_ref=account_ref,token_ref=token_ref,client_id=self.client_id)
        token=self.cipher.decrypt(bytes.fromhex(original['ciphertext']),
            _aad(original['provider_subject_ref'],self.client_id,token_ref),key_ref=original['key_ref'])
        _stored_token_bytes(token)
        return self._dispatch_reserved(token,lambda tx:self.stored_repository.settle(tx,
            account_ref=account_ref,token_ref=token_ref,original=original))

    def _dispatch_reserved(self,token,settle):
        p=_policy()
        if self._context is not None:require_token_context(self._context,active=True)
        try:
            response = self.request(p["revoke_url"], headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                data=urlencode(dict(client_id=self.client_id, client_secret=self.client_secret(),
                    token=token.decode("ascii"), token_type_hint="refresh_token")).encode("ascii"),
                timeout=p["http_timeout_seconds"], allow_redirects=False)
            acknowledged = type(response.status_code) is int and response.status_code == 200 and response.content == b"" and type(response.content) is bytes
        except Exception:
            acknowledged = False
        if not acknowledged:
            return {"state": "unconfirmed", "provider_acknowledged": False, "credential_deleted": False, "whole_deletion_completed": False}
        _transaction(self,settle)
        return {"state": "acknowledged_local_only", "provider_acknowledged": True,
                "credential_deleted": True, "whole_deletion_completed": False}
