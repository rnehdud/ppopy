"""Original Google grant capture and fixed-source revocation candidate.

Reuses account rotation, encrypted token storage, withdrawal authority and the
existing revoke journal. Only explicit synthetic or sealed TEST ports are accepted;
no ambient SDK, credential discovery, real HTTP or live DB defaults.
"""
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import secrets
from urllib.parse import urlencode

from .app_account_postgres import _rows
from .app_apple_identity import _unique_object
from .app_apple_login_token_local import _opaque, _transaction
from .app_apple_nonce import PostgresAppleLoginNonce
from .app_identity import _ref, require_server_identity_context
from .app_google_identity import GoogleIdTokenVerifier
from .app_provider_identity import ProviderIdentityNormalizer
from .app_withdrawal_restore import ServerWithdrawalRestoreEvidence, _check_withdrawal_freshness
from .config_loader import load

_ISSUER = object()


def policy():
    p = load("app_google_login_token_local")
    if (p.get("version") != "1.0.0-local-20261018"
            or p.get("scope") != "original_google_login_token_local_review"
            or any(p.get(k) is not False for k in ("runtime_registered", "public_enabled", "automatic_retry", "research_export_allowed"))
            or p.get("token_url") != "https://oauth2.googleapis.com/token"
            or p.get("revoke_url") != "https://oauth2.googleapis.com/revoke" or p.get("redirect_uri") != ""
            or p.get("allowed_scopes") != load("app_google_withdrawal_revoke_local")["allowed_exchange_scopes"]
            or any(type(p.get(k)) is not int or p[k] != v for k, v in {
                "http_timeout_seconds": 3, "maximum_response_bytes": 16384, "maximum_code_bytes": 1024,
                "maximum_token_bytes": 4096, "maximum_ciphertext_bytes": 8192,
                "maximum_identity_age_seconds": 30, "reservation_lifetime_seconds": 300}.items())):
        raise RuntimeError("local Google grant policy changed")
    return p


def aad(subject, client, revision):
    return json.dumps(["google-refresh-v1", "google", client, subject, revision], separators=(",", ":")).encode()


def _local_adapters(db, *, deployment_context, request, cipher, client_id):
    policy()
    context = google_source_context(deployment_context)
    if context is not None:
        from tools.p3_a05_app_auth_data_api import AppAuthDataApi
        from tools.app_withdrawal_reader_context_capture import SOURCE
        from .app_apple_token_kms_local import KmsAppleTokenCipherLocal
        from .app_stored_google_token_repository import StoredGoogleTokenRepository
        from .app_withdrawal_test_provider_bootstrap import binding_fields
        from .app_withdrawal_provider_http import WithdrawalProviderHTTP
        if type(db) is AppAuthDataApi:
            if db._binding()['resourceArn']!=SOURCE or db._binding()['database']!='skinanalysis':
                raise ValueError('same original Google auth source required')
        elif type(db) is StoredGoogleTokenRepository and db._context is context:db.check()
        else:raise ValueError('fixed Google source adapter required')
        if (type(cipher) is not KmsAppleTokenCipherLocal or cipher._request_context is not context
                or type(getattr(request,'__self__',None)) is not WithdrawalProviderHTTP
                or request.__self__._context is not context
                or client_id!=binding_fields()['google_client_id']):
            raise ValueError('same sealed Google HTTP/cipher/client required')
    if (not callable(request) or any(not callable(getattr(db, n, None)) for n in ("execute", "begin", "commit", "rollback"))
            or any(not callable(getattr(cipher, n, None)) for n in ("encrypt", "decrypt"))
            or type(getattr(cipher, "key_ref", None)) is not str or not 1 <= len(cipher.key_ref) <= 256
            or type(client_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client_id)):
        raise ValueError("explicit local Google adapters required")
    return context


def google_source_context(value):
    if type(value) is str and value=='synthetic_test':return None
    from .app_apple_login_token_local import require_token_context
    from .app_stored_google_token_repository import policy as source_policy
    context=require_token_context(value)
    p=load('app_google_login_handoff')
    if (type(p.get('selected')) is not bool
            or p!={'version':'1.0.0','scope':'explicit_TEST_original_google_login_handoff','selected':True}
            or not source_policy()['selected']):
        raise ValueError('Google source capability registration is not prepared')
    return context


_EXISTING_GRANT_SQL = """SELECT t.token_ref,t.account_ref
    FROM identity.app_provider_revocation_token t JOIN identity.app_account a USING(account_ref)
    JOIN identity.app_auth_binding b ON b.account_ref=t.account_ref AND b.provider=t.provider
      AND b.provider_subject_ref=t.provider_subject_ref
    WHERE a.state='ACTIVE' AND t.provider='google' AND t.provider_subject_ref=:subject AND t.client_id=:client
      AND NOT EXISTS(SELECT 1 FROM service.app_stored_token_revoke j WHERE j.token_ref=t.token_ref)"""


def _existing_grant(execute, *, subject, client, transaction_id=None, token=None):
    """Metadata only; never read/decrypt an earlier login's credential."""
    sql = _EXISTING_GRANT_SQL + (" AND t.token_ref=:token" if token is not None else "") + " ORDER BY t.token_ref LIMIT 1"
    rows = _rows(execute(sql, dict(subject=subject, client=client, **({"token": token} if token is not None else {})),
        transaction_id=transaction_id, formatted=True))
    if len(rows) != 1 or set(rows[0]) != {"token_ref", "account_ref"}:
        raise ValueError("same active Google grant reference required")
    for key in ("token_ref", "account_ref"): _ref(rows[0][key], key)
    return rows[0]


class CapturedGoogleLoginToken:
    __slots__ = ("_subject", "_client", "_revision", "_ciphertext", "_key", "_person", "_session", "_code", "_used", "_reused_account", "_policy_check")

    def __init__(self, *, subject, client, revision, ciphertext, key, person, session, code, reused_account=None, policy_check=policy, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("verified original Google grant required")
        for k, v in dict(subject=subject, client=client, revision=revision, ciphertext=ciphertext,
                         key=key, person=person, session=session, code=code, used=False, reused_account=reused_account, policy_check=policy_check).items():
            object.__setattr__(self, "_" + k, v)

    def __repr__(self):
        return "<CapturedGoogleLoginToken redacted>"

    def __setattr__(self, name, value):
        raise AttributeError("captured Google grant is immutable")

    def persist(self, execute, *, transaction_id, account_ref, identity, participant_id, old_token_digest_hex):
        self._policy_check(); _ref(account_ref, "account")
        if (self._used or identity["provider"] != "google" or identity["provider_subject_ref"] != self._subject
                or participant_id != self._person or old_token_digest_hex != self._session):
            raise ValueError("Google grant belongs to another original login")
        object.__setattr__(self, "_used", True)
        args = dict(token=self._revision, account=account_ref, subject=self._subject, client=self._client,
                    cipher=self._ciphertext.hex() if self._ciphertext is not None else None,
                    key=self._key, person=self._person, session=self._session, code=self._code)
        if self._reused_account is not None:
            original = _existing_grant(execute, subject=self._subject, client=self._client,
                transaction_id=transaction_id, token=self._revision)
            if account_ref != self._reused_account or original != {"token_ref": self._revision, "account_ref": account_ref}:
                raise ValueError("existing Google grant belongs to another account")
            moved = _rows(execute("""SELECT token_ref FROM service.app_google_code_dispatch WHERE encode(code_ref,'hex')=:code
                  AND participant_id=CAST(:person AS uuid) AND encode(session_digest,'hex')=:session
                  AND state='BOUND' AND token_ref=:token AND provider_subject_ref IS NULL AND client_id IS NULL
                  AND ciphertext IS NULL AND key_ref IS NULL AND expires_at>now()""",
                args, transaction_id=transaction_id, formatted=True))
            if moved != [{"token_ref": self._revision}]:
                raise RuntimeError("same reusable Google grant transfer unconfirmed")
            return
        rows = _rows(execute("""INSERT INTO identity.app_provider_revocation_token
            (token_ref,account_ref,provider,provider_subject_ref,client_id,ciphertext,key_ref)
            SELECT :token,a.account_ref,'google',b.provider_subject_ref,:client,decode(:cipher,'hex'),:key
            FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
            WHERE a.account_ref=:account AND a.state='ACTIVE' AND b.provider='google'
              AND b.provider_subject_ref=:subject RETURNING token_ref""", args, transaction_id=transaction_id, formatted=True))
        if rows != [{"token_ref": self._revision}]:
            raise RuntimeError("encrypted Google grant storage unconfirmed")
        moved = _rows(execute("""UPDATE service.app_google_code_dispatch SET state='BOUND',
            ciphertext=NULL,provider_subject_ref=NULL,client_id=NULL,key_ref=NULL
            WHERE encode(code_ref,'hex')=:code AND participant_id=CAST(:person AS uuid)
              AND encode(session_digest,'hex')=:session AND state='CAPTURED' AND token_ref=:token
              AND provider_subject_ref=:subject AND client_id=:client AND key_ref=:key
              AND encode(ciphertext,'hex')=:cipher AND expires_at>now() RETURNING token_ref""",
            args, transaction_id=transaction_id, formatted=True))
        if moved != [{"token_ref": self._revision}]:
            raise RuntimeError("same original Google capture transfer unconfirmed")


class _GoogleLoginTokenCapture:
    def __init__(self, db, *, request, cipher, client_id, client_secret, normalizer,
                 code_reference_key, deployment_context, clock=lambda: datetime.now(timezone.utc)):
        self._context = self._adapters(db, deployment_context=deployment_context, request=request, cipher=cipher, client_id=client_id)
        if (type(normalizer) is not ProviderIdentityNormalizer or normalizer._provider != "google"
                or type(normalizer._verify_credential) is not GoogleIdTokenVerifier
                or normalizer._verify_credential._audience != client_id
                or not (callable(client_secret) or _opaque(client_secret, self._capture_policy()["maximum_token_bytes"]))
                or type(code_reference_key) is not bytes or len(code_reference_key) < 32 or not callable(clock)):
            raise ValueError("verified Google client/identity/code binding required")
        self.execute, self.begin, self.commit, self.rollback = db.execute, db.begin, db.commit, db.rollback
        self.request, self.cipher, self.client_id, self.client_secret = request, cipher, client_id, client_secret
        self.normalizer, self.reference_key, self.clock = normalizer, code_reference_key, clock

    def __repr__(self):
        return "<GoogleLoginTokenCaptureLocal redacted>"

    def _adapters(self, db, **kwargs):
        return _local_adapters(db, **kwargs)

    def _capture_policy(self):
        return policy()

    def _check_capture_context(self):
        if self._context is not None:self._context.require_active_request()

    def request_scope(self):
        return self._context.request_scope() if self._context is not None else nullcontext()

    def _identity(self, identity):
        self._check_capture_context()
        value = require_server_identity_context(identity); now = self.clock()
        if (value.provider != "google" or not isinstance(now, datetime) or now.tzinfo is None
                or now.utcoffset().total_seconds() != 0
                or not 0 <= (now - value.verified_at).total_seconds() <= self._capture_policy()["maximum_identity_age_seconds"]):
            raise ValueError("current verified original Google identity required")
        return value._normalized_assertion()["provider_subject_ref"]

    def capture(self, *, identity, authorization_code, participant, current_token):
        p = self._capture_policy(); subject = self._identity(identity)
        if not _opaque(authorization_code, p["maximum_code_bytes"]):
            raise ValueError("original Google authorization code required")
        person, session = PostgresAppleLoginNonce._session(participant, current_token)
        code = hmac.new(self.reference_key, b"google-login-code\0" + authorization_code.encode(), hashlib.sha256).hexdigest()
        notices = load("beta_privacy")
        args = dict(code=code, person=person, session=session, subject=subject, client=self.client_id,
                    lifetime=p["reservation_lifetime_seconds"], age=notices["age_gate"]["allowed_value"],
                    terms=notices["notices"]["service_terms"]["version"], general=notices["notices"]["general_personal_information"]["version"])
        def reserve(tx):
            rows = _rows(self.execute("""INSERT INTO service.app_google_code_dispatch
                (code_ref,participant_id,session_digest,provider_subject_ref,client_id,expires_at)
                SELECT decode(:code,'hex'),s.participant_id,s.token_digest,:subject,:client,
                  LEAST(s.expires_at,now()+CAST(:lifetime AS integer)*interval '1 second')
                FROM service.participant_session s WHERE s.participant_id=CAST(:person AS uuid)
                  AND encode(s.token_digest,'hex')=:session AND s.expires_at>now()+interval '1 second'
                  AND s.age_gate=:age AND s.accepted_notice_versions->>'service_terms'=:terms
                  AND s.accepted_notice_versions->>'general_personal_information'=:general
                ON CONFLICT DO NOTHING RETURNING encode(code_ref,'hex') AS code_ref""", args, transaction_id=tx, formatted=True))
            if rows != [{"code_ref": code}]:
                raise RuntimeError("Google exchange already reserved or protection session changed")
        _transaction(self, reserve)
        try:
            client_secret = self.client_secret() if callable(self.client_secret) else self.client_secret
            if not _opaque(client_secret, p["maximum_token_bytes"]):raise ValueError("Google signing material unconfirmed")
            response = self.request(p["token_url"], headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                data=urlencode(dict(client_id=self.client_id, client_secret=client_secret, code=authorization_code,
                    grant_type="authorization_code", redirect_uri=p["redirect_uri"])).encode("ascii"),
                timeout=p["http_timeout_seconds"], allow_redirects=False)
            if type(response.status_code) is not int or response.status_code != 200 or type(response.content) is not bytes or len(response.content) > p["maximum_response_bytes"]:
                raise ValueError("Google exchange unconfirmed")
            body = json.loads(response.content, object_pairs_hook=_unique_object)
            fields = {"access_token", "id_token", "expires_in", "scope", "token_type"}
            if (type(body) is not dict or not fields <= body.keys() or not body.keys() <= fields | {"refresh_token", "refresh_token_expires_in"}
                    or type(body["token_type"]) is not str or body["token_type"].lower() != "bearer"
                    or type(body["expires_in"]) is not int or body["expires_in"] <= 0
                    or not _opaque(body["access_token"], p["maximum_token_bytes"])
                    or ("refresh_token" in body and not _opaque(body["refresh_token"], p["maximum_token_bytes"]))
                    or type(body["scope"]) is not str or "openid" not in body["scope"].split()
                    or not set(body["scope"].split()) <= set(p["allowed_scopes"])
                    or ("refresh_token_expires_in" in body and (type(body["refresh_token_expires_in"]) is not int or body["refresh_token_expires_in"] <= 0))):
                raise ValueError("bounded durable Google grant required")
            exchanged = self.normalizer.verify(body["id_token"])
            if self._identity(exchanged) != subject or self._identity(identity) != subject:
                raise ValueError("Google code subject mismatch")
            if "refresh_token" not in body:
                def reuse(tx):
                    original = _existing_grant(self.execute, subject=subject, client=self.client_id, transaction_id=tx)
                    # The grant already belongs to a verified active account.
                    # Bind this consumed code directly to that existing grant;
                    # failed session rotation leaves no additional secret or
                    # unresolved credential owner in the code cache.
                    rows = _rows(self.execute("""UPDATE service.app_google_code_dispatch SET state='BOUND',token_ref=:token,
                        provider_subject_ref=NULL,client_id=NULL
                        WHERE encode(code_ref,'hex')=:code AND participant_id=CAST(:person AS uuid)
                          AND encode(session_digest,'hex')=:session AND provider_subject_ref=:subject AND client_id=:client
                          AND state='RESERVED' AND expires_at>now() RETURNING token_ref""",
                        {**args, "token": original["token_ref"]}, transaction_id=tx, formatted=True))
                    if rows != [{"token_ref": original["token_ref"]}]:
                        raise RuntimeError("Google reusable grant staging unconfirmed")
                    return original
                original = _transaction(self, reuse)
                return CapturedGoogleLoginToken(subject=subject, client=self.client_id, revision=original["token_ref"],
                    ciphertext=None, key=None, person=person, session=session, code=code,
                    reused_account=original["account_ref"], policy_check=self._capture_policy, _issuer=_ISSUER)
            revision = "sha256:" + secrets.token_hex(32)
            cipher = self.cipher.encrypt(body["refresh_token"].encode("ascii"), aad(subject, self.client_id, revision))
            if type(cipher) is not bytes or not 29 <= len(cipher) <= p["maximum_ciphertext_bytes"]:
                raise ValueError("bounded encrypted Google grant required")
            def stage(tx):
                rows = _rows(self.execute("""UPDATE service.app_google_code_dispatch SET state='CAPTURED',
                    token_ref=:token,ciphertext=decode(:cipher,'hex'),key_ref=:key
                    WHERE encode(code_ref,'hex')=:code AND participant_id=CAST(:person AS uuid)
                      AND encode(session_digest,'hex')=:session AND provider_subject_ref=:subject AND client_id=:client
                      AND state='RESERVED' AND expires_at>now() RETURNING token_ref""",
                    {**args, "token": revision, "cipher": cipher.hex(), "key": self.cipher.key_ref}, transaction_id=tx, formatted=True))
                if rows != [{"token_ref": revision}]:
                    raise RuntimeError("Google encrypted capture staging unconfirmed")
            _transaction(self, stage)
            return CapturedGoogleLoginToken(subject=subject, client=self.client_id, revision=revision, ciphertext=cipher,
                key=self.cipher.key_ref, person=person, session=session, code=code, policy_check=self._capture_policy, _issuer=_ISSUER)
        except Exception:
            raise RuntimeError("Google original grant capture unconfirmed; do not replay code") from None

    def recover_captured(self, *, identity, authorization_code, participant, current_token):
        """Explicit same-code DB reconciliation; never another Google request."""
        p = self._capture_policy(); subject = self._identity(identity)
        if not _opaque(authorization_code, p["maximum_code_bytes"]):
            raise ValueError("original Google code reference required")
        person, session = PostgresAppleLoginNonce._session(participant, current_token)
        code = hmac.new(self.reference_key, b"google-login-code\0" + authorization_code.encode(), hashlib.sha256).hexdigest()
        rows = _rows(self.execute("""SELECT d.token_ref,encode(d.ciphertext,'hex') AS ciphertext,d.key_ref,d.state
            FROM service.app_google_code_dispatch d JOIN service.participant_session s USING(participant_id)
            WHERE encode(d.code_ref,'hex')=:code AND d.participant_id=CAST(:person AS uuid)
              AND encode(d.session_digest,'hex')=:session AND s.token_digest=d.session_digest
              AND ((d.state='CAPTURED' AND d.provider_subject_ref=:subject AND d.client_id=:client)
                OR (d.state='BOUND' AND d.provider_subject_ref IS NULL AND d.client_id IS NULL))
              AND d.expires_at>now() AND s.expires_at>now()""",
            dict(code=code, person=person, session=session, subject=subject, client=self.client_id), formatted=True))
        if len(rows) != 1:
            raise ValueError("same original unexpired staged Google capture required")
        row = rows[0]
        if row['state'] == 'BOUND':
            original = _existing_grant(self.execute, subject=subject, client=self.client_id, token=row['token_ref'])
            return CapturedGoogleLoginToken(subject=subject, client=self.client_id, revision=row['token_ref'],
                ciphertext=None, key=None, person=person, session=session, code=code,
                reused_account=original['account_ref'], policy_check=self._capture_policy, _issuer=_ISSUER)
        encrypted = bytes.fromhex(row["ciphertext"])
        plain = self.cipher.decrypt(encrypted, aad(subject, self.client_id, row["token_ref"]), key_ref=row["key_ref"])
        if type(plain) is not bytes or not _opaque(plain.decode("ascii"), p["maximum_token_bytes"]):
            raise ValueError("staged Google grant authentication failed")
        return CapturedGoogleLoginToken(subject=subject, client=self.client_id, revision=row["token_ref"], ciphertext=encrypted,
            key=row["key_ref"], person=person, session=session, code=code, policy_check=self._capture_policy, _issuer=_ISSUER)


class GoogleLoginTokenCaptureLocal(_GoogleLoginTokenCapture):
    """Existing local/TEST admission over the shared original-code algorithm."""


class GoogleStoredTokenRevokeLocal:
    def __init__(self, db, *, request, cipher, client_id, deployment_context, stored_repository=None):
        self._context = _local_adapters(db, deployment_context=deployment_context, request=request, cipher=cipher, client_id=client_id)
        self.execute, self.begin, self.commit, self.rollback = db.execute, db.begin, db.commit, db.rollback
        self.request, self.cipher, self.client_id = request, cipher, client_id
        if stored_repository is not None:
            from .app_stored_google_token_repository import StoredGoogleTokenRepository
            if type(stored_repository) is not StoredGoogleTokenRepository or db is not stored_repository:
                raise ValueError("same source-guarded Google repository required")
        self.stored_repository = stored_repository

    def revoke_one(self, *, account_ref, token_ref, evidence):
        if self._context is not None:raise ValueError("actual source must use fixed closed-token helpers")
        p = policy(); _ref(account_ref, "account"); _ref(token_ref, "token")
        if type(evidence) is not ServerWithdrawalRestoreEvidence:
            raise ValueError("separately read closure authority required")
        entries = [e for e in evidence._entries if e.account_ref == account_ref]
        if len(entries) != 1:
            raise ValueError("same closed Google account required")
        entry = entries[0]
        params = dict(account=account_ref, token=token_ref, event=entry.event_hash, withdrawn=entry.withdrawn_at, client=self.client_id)
        def reserve(tx):
            _check_withdrawal_freshness(self.execute, evidence, transaction_id=tx)
            rows = _rows(self.execute("""SELECT t.provider_subject_ref,encode(t.ciphertext,'hex') AS ciphertext,t.key_ref
                FROM identity.app_provider_revocation_token t JOIN identity.app_account a USING(account_ref)
                JOIN identity.app_auth_binding b ON b.account_ref=t.account_ref AND b.provider=t.provider
                  AND b.provider_subject_ref=t.provider_subject_ref
                WHERE t.account_ref=:account AND t.token_ref=:token AND t.provider='google' AND t.client_id=:client
                  AND a.state='WITHDRAWN' AND a.withdrawn_at=CAST(:withdrawn AS timestamptz)
                  AND EXISTS (SELECT 1 FROM audit.access_event WHERE subject_ref=:account AND event_hash=:event
                    AND actor_role='participant' AND zone='app_account_history' AND action='app_account_withdrawal_requested' AND outcome='allowed')
                FOR UPDATE OF t""", params, transaction_id=tx, formatted=True))
            adopting = not rows
            if adopting:
                # A failed account/session transaction may leave an encrypted
                # original grant staged. Only the same later closed binding,
                # original event and exact token reference may adopt it.
                rows = _rows(self.execute("""SELECT d.provider_subject_ref,encode(d.ciphertext,'hex') AS ciphertext,d.key_ref
                    FROM service.app_google_code_dispatch d JOIN identity.app_auth_binding b
                      ON b.provider='google' AND b.provider_subject_ref=d.provider_subject_ref
                    JOIN identity.app_account a ON a.account_ref=b.account_ref
                    WHERE d.token_ref=:token AND d.state='CAPTURED' AND d.client_id=:client
                      AND b.account_ref=:account AND a.state='WITHDRAWN' AND a.withdrawn_at=CAST(:withdrawn AS timestamptz)
                      AND EXISTS(SELECT 1 FROM audit.access_event WHERE subject_ref=:account AND event_hash=:event
                        AND actor_role='participant' AND zone='app_account_history' AND action='app_account_withdrawal_requested' AND outcome='allowed')
                    FOR UPDATE OF d""", params, transaction_id=tx, formatted=True))
            if len(rows) != 1:
                raise ValueError("same stored closed Google grant required")
            row = rows[0]
            token = self.cipher.decrypt(bytes.fromhex(row["ciphertext"]), aad(row["provider_subject_ref"], self.client_id, token_ref), key_ref=row["key_ref"])
            if type(token) is not bytes or not _opaque(token.decode("ascii"), p["maximum_token_bytes"]):
                raise ValueError("stored Google grant authentication failed")
            if adopting:
                args = {**params, "subject": row['provider_subject_ref'], "cipher": row['ciphertext'], "key": row['key_ref']}
                adopted = _rows(self.execute("""INSERT INTO identity.app_provider_revocation_token
                    (token_ref,account_ref,provider,provider_subject_ref,client_id,ciphertext,key_ref)
                    VALUES(:token,:account,'google',:subject,:client,decode(:cipher,'hex'),:key) RETURNING token_ref""",
                    args, transaction_id=tx, formatted=True))
                if adopted != [{"token_ref": token_ref}]:
                    raise RuntimeError("staged Google credential adoption unconfirmed")
                moved = _rows(self.execute("""UPDATE service.app_google_code_dispatch SET state='BOUND',
                    provider_subject_ref=NULL,client_id=NULL,ciphertext=NULL,key_ref=NULL
                    WHERE token_ref=:token AND state='CAPTURED' AND provider_subject_ref=:subject AND client_id=:client
                      AND key_ref=:key AND encode(ciphertext,'hex')=:cipher RETURNING token_ref""",
                    args, transaction_id=tx, formatted=True))
                if moved != [{"token_ref": token_ref}]:
                    raise RuntimeError("original staged Google credential transfer unconfirmed")
            reserved = _rows(self.execute("""INSERT INTO service.app_stored_token_revoke(token_ref,account_ref,withdrawal_event_hash,state)
                VALUES(:token,:account,:event,'RESERVED') ON CONFLICT DO NOTHING RETURNING token_ref""", params, transaction_id=tx, formatted=True))
            if reserved != [{"token_ref": token_ref}]:
                raise ValueError("Google revoke already reserved; do not replay")
            return token, row
        token, original = _transaction(self, reserve)
        try:
            response = self.request(p["revoke_url"], headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                data=urlencode({"token": token.decode("ascii")}).encode("ascii"), timeout=p["http_timeout_seconds"], allow_redirects=False)
            # Google defines successful revocation by HTTP 200, not an empty body.
            # https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke
            ack = (type(response.status_code) is int and response.status_code == 200
                and type(response.content) is bytes and len(response.content) <= p["maximum_response_bytes"])
        except Exception:
            ack = False
        if not ack:
            return dict(provider_acknowledged=False, credential_deleted=False, whole_deletion_completed=False)
        def settle(tx):
            args = {**params, "subject": original["provider_subject_ref"], "cipher": original["ciphertext"], "key": original["key_ref"]}
            acked = _rows(self.execute("""UPDATE service.app_stored_token_revoke j SET state='ACKNOWLEDGED'
                FROM identity.app_account a WHERE j.account_ref=:account AND j.token_ref=:token AND j.state='RESERVED'
                  AND j.withdrawal_event_hash=:event AND a.account_ref=j.account_ref AND a.state='WITHDRAWN'
                  AND a.withdrawn_at=CAST(:withdrawn AS timestamptz) RETURNING j.token_ref""", args, transaction_id=tx, formatted=True))
            if acked != [{"token_ref": token_ref}]:
                raise RuntimeError("same Google closure ACK unconfirmed")
            deleted = _rows(self.execute("""DELETE FROM identity.app_provider_revocation_token t
                WHERE t.account_ref=:account AND t.token_ref=:token AND t.provider='google' AND t.client_id=:client
                  AND t.provider_subject_ref=:subject AND encode(t.ciphertext,'hex')=:cipher AND t.key_ref=:key
                  AND EXISTS(SELECT 1 FROM identity.app_auth_binding b WHERE b.account_ref=t.account_ref
                    AND b.provider=t.provider AND b.provider_subject_ref=t.provider_subject_ref) RETURNING t.token_ref""",
                args, transaction_id=tx, formatted=True))
            if deleted != [{"token_ref": token_ref}]:
                raise RuntimeError("original Google grant deletion unconfirmed")
        _transaction(self, settle)
        return dict(provider_acknowledged=True, credential_deleted=True, whole_deletion_completed=False)

    def revoke_closed_token(self, *, account_ref, token_ref):
        """Fixed source helper authorizes one closed original grant, never raw SQL."""
        if self.stored_repository is None:
            raise ValueError('source-guarded Google repository required')
        original = self.stored_repository.reserve(account_ref=account_ref, token_ref=token_ref, client_id=self.client_id)
        try:
            token = self.cipher.decrypt(bytes.fromhex(original['ciphertext']),
                aad(original['provider_subject_ref'], self.client_id, token_ref), key_ref=original['key_ref'])
            if type(token) is not bytes or not _opaque(token.decode('ascii'), policy()['maximum_token_bytes']):
                raise ValueError()
        except Exception:
            raise ValueError('stored Google grant authentication failed') from None
        p = policy()
        try:
            response = self.request(p['revoke_url'],
                headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
                data=urlencode({'token': token.decode('ascii')}).encode('ascii'),
                timeout=p['http_timeout_seconds'], allow_redirects=False)
            ack = (type(response.status_code) is int and response.status_code == 200
                and type(response.content) is bytes and len(response.content) <= p['maximum_response_bytes'])
        except Exception:
            ack = False
        if not ack:
            return dict(provider_acknowledged=False, credential_deleted=False, whole_deletion_completed=False)
        _transaction(self, lambda tx: self.stored_repository.settle(tx,
            account_ref=account_ref, token_ref=token_ref, original=original))
        return dict(provider_acknowledged=True, credential_deleted=True, whole_deletion_completed=False)
