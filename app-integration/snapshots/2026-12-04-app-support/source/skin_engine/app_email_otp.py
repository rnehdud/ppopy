"""Disabled, session-bound email OTP challenge with no address/code persistence."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any, Callable

from .app_account_postgres import _rows
from .app_participant_context import require_server_participant_context
from .config_loader import load


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")
_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+\Z")
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z")
_PROOF_ISSUER = object()


def canonical_email(value: object) -> str:
    """Accept a conservative ASCII mailbox; preserve local-part case."""
    if not isinstance(value, str) or value != value.strip() or len(value) > 254:
        raise ValueError("valid email address required")
    if not value.isascii() or value.count("@") != 1:
        raise ValueError("valid email address required")
    local, domain = value.split("@", 1)
    labels = domain.split(".")
    if (not 1 <= len(local) <= 64 or not _LOCAL.fullmatch(local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or len(labels) < 2 or any(not _LABEL.fullmatch(label) for label in labels)
            or not labels[-1].isalpha() or len(labels[-1]) < 2):
        raise ValueError("valid email address required")
    return local + "@" + domain.lower()


class VerifiedEmailOtp:
    """Server-only proof returned after a challenge check; not request JSON."""

    __slots__ = ("email", "code_digest_hex")

    def __init__(self, email: str, code_digest_hex: str, *, _issuer: object = None):
        if _issuer is not _PROOF_ISSUER:
            raise TypeError("email OTP proof must be issued by the verifier")
        object.__setattr__(self, "email", email)
        object.__setattr__(self, "code_digest_hex", code_digest_hex)

    def __setattr__(self, _name: str, _value: object) -> None:
        raise AttributeError("email OTP proof is immutable")


def verified_email_subject(value: object) -> str:
    if type(value) is not VerifiedEmailOtp:
        raise ValueError("server-verified email OTP required")
    return value.email


class PostgresEmailOtpChallenges:
    def __init__(
        self, execute: Callable[..., dict[str, Any]], begin: Callable[[], str],
        commit: Callable[[str], None], rollback: Callable[[str], None],
        *, hmac_key: bytes, send_code: Callable[[str, str], None],
    ):
        if not isinstance(hmac_key, bytes) or len(hmac_key) < 32:
            raise ValueError("email OTP HMAC key must have at least 32 bytes")
        if not callable(send_code):
            raise ValueError("email sender required")
        self.execute, self.begin, self.commit, self.rollback = execute, begin, commit, rollback
        self.hmac_key, self.send_code = hmac_key, send_code

    def _session(self, participant: object, current_token: str) -> tuple[str, str]:
        session = require_server_participant_context(participant)
        if not isinstance(current_token, str) or not _TOKEN.fullmatch(current_token):
            raise ValueError("current protection bearer required")
        return session.participant_id, hashlib.sha256(current_token.encode("ascii")).hexdigest()

    def _email_ref(self, email: str) -> str:
        return hmac.new(self.hmac_key, b"email-ref\0" + email.encode("ascii"), hashlib.sha256).hexdigest()

    def _code_digest(self, participant_id: str, email_ref: str, code: str) -> str:
        material = f"email-code\0{participant_id}\0{email_ref}\0{code}".encode("ascii")
        return hmac.new(self.hmac_key, material, hashlib.sha256).hexdigest()

    def issue(self, *, participant: object, current_token: str, email: object) -> None:
        participant_id, token_digest = self._session(participant, current_token)
        mailbox = canonical_email(email)
        email_ref = self._email_ref(mailbox)
        # Rate-limit address case variants together without merging account identities.
        delivery_ref = self._email_ref(mailbox.lower())
        settings = load("app_login_plan")["email_login"]
        policy = load("beta_privacy")
        if (settings["code_digits"] != 6 or settings["code_ttl_seconds"] != 300
                or settings["max_verify_attempts"] != 5
                or settings["max_sends_per_email_hour"] != 5
                or settings["min_seconds_between_session_sends"] != 60):
            raise ValueError("unreviewed OTP code contract")
        code = f"{secrets.randbelow(10 ** settings['code_digits']):0{settings['code_digits']}d}"
        code_digest = self._code_digest(participant_id, email_ref, code)
        transaction_id = self.begin()
        try:
            bucket = _rows(self.execute(
                """INSERT INTO service.app_email_otp_send_bucket
                   (email_ref,hour_start,attempts,expires_at)
                   VALUES (decode(:email_ref,'hex'),date_trunc('hour',now()),1,
                           date_trunc('hour',now())+interval '2 hours')
                   ON CONFLICT(email_ref,hour_start) DO UPDATE
                   SET attempts=service.app_email_otp_send_bucket.attempts+1
                   WHERE service.app_email_otp_send_bucket.attempts<:max_sends
                   RETURNING attempts""",
                {"email_ref": delivery_ref,
                 "max_sends": settings["max_sends_per_email_hour"]},
                transaction_id=transaction_id, formatted=True,
            ))
            if len(bucket) != 1:
                raise PermissionError("email OTP issue limit reached")
            challenge = _rows(self.execute(
                """INSERT INTO service.app_email_login_challenge
                   (participant_id,session_token_digest,email_ref,code_digest,send_state,expires_at)
                   SELECT p.participant_id,p.token_digest,decode(:email_ref,'hex'),
                          decode(:code_digest,'hex'),'PENDING',
                          LEAST(p.expires_at,now()+CAST(:ttl AS interval))
                   FROM service.participant_session p
                   WHERE p.participant_id=CAST(:participant_id AS uuid)
                     AND encode(p.token_digest,'hex')=:token_digest
                     AND p.expires_at>now()+interval '1 second'
                     AND p.age_gate=:age_gate
                     AND p.accepted_notice_versions->>'service_terms'=:service_terms
                     AND p.accepted_notice_versions->>'general_personal_information'=:general_privacy
                   ON CONFLICT(participant_id) DO UPDATE SET
                     session_token_digest=EXCLUDED.session_token_digest,
                     email_ref=EXCLUDED.email_ref,code_digest=EXCLUDED.code_digest,
                     send_state='PENDING',attempts=0,issued_at=now(),
                     expires_at=EXCLUDED.expires_at
                   WHERE service.app_email_login_challenge.expires_at<=now()
                      OR (service.app_email_login_challenge.send_state<>'PENDING'
                          AND service.app_email_login_challenge.issued_at
                              <=now()-CAST(:min_gap AS interval))
                   RETURNING participant_id::text AS participant_id""",
                {"email_ref": email_ref, "code_digest": code_digest,
                 "participant_id": participant_id, "token_digest": token_digest,
                 "ttl": f"{settings['code_ttl_seconds']} seconds",
                 "min_gap": f"{settings['min_seconds_between_session_sends']} seconds",
                 "age_gate": policy["age_gate"]["allowed_value"],
                 "service_terms": policy["notices"]["service_terms"]["version"],
                 "general_privacy": policy["notices"]["general_personal_information"]["version"]},
                transaction_id=transaction_id, formatted=True,
            ))
            if len(challenge) != 1:
                raise PermissionError("current session or resend interval required")
            self.commit(transaction_id)
        except Exception:
            self.rollback(transaction_id)
            raise
        try:
            self.send_code(mailbox, code)
        except Exception:
            self.execute(
                """UPDATE service.app_email_login_challenge SET send_state='FAILED'
                   WHERE participant_id=CAST(:participant_id AS uuid)
                     AND encode(code_digest,'hex')=:code_digest AND send_state='PENDING'""",
                {"participant_id": participant_id, "code_digest": code_digest},
            )
            raise RuntimeError("email delivery unavailable") from None
        rows = _rows(self.execute(
            """UPDATE service.app_email_login_challenge SET send_state='SENT'
               WHERE participant_id=CAST(:participant_id AS uuid)
                 AND encode(code_digest,'hex')=:code_digest AND send_state='PENDING'
                 AND expires_at>now()
               RETURNING participant_id::text AS participant_id""",
            {"participant_id": participant_id, "code_digest": code_digest}, formatted=True,
        ))
        if len(rows) != 1:
            raise RuntimeError("email OTP challenge could not be activated")

    def check(self, *, participant: object, current_token: str,
              email: object, code: object) -> VerifiedEmailOtp:
        participant_id, token_digest = self._session(participant, current_token)
        mailbox = canonical_email(email)
        settings = load("app_login_plan")["email_login"]
        if (not isinstance(code, str) or len(code) != settings["code_digits"]
                or not code.isascii() or not code.isdecimal()):
            raise PermissionError("invalid email OTP")
        email_ref = self._email_ref(mailbox)
        expected_digest = self._code_digest(participant_id, email_ref, code)
        transaction_id = self.begin()
        bad_code = False
        try:
            rows = _rows(self.execute(
                """SELECT encode(c.code_digest,'hex') AS code_digest,
                          c.attempts
                   FROM service.app_email_login_challenge c
                   JOIN service.participant_session p USING(participant_id)
                   WHERE c.participant_id=CAST(:participant_id AS uuid)
                     AND encode(c.session_token_digest,'hex')=:token_digest
                     AND p.token_digest=c.session_token_digest
                     AND encode(c.email_ref,'hex')=:email_ref
                     AND c.send_state='SENT' AND c.expires_at>now()
                     AND p.expires_at>now() AND c.attempts<:max_attempts
                   FOR UPDATE OF c""",
                {"participant_id": participant_id, "token_digest": token_digest,
                 "email_ref": email_ref,
                 "max_attempts": settings["max_verify_attempts"]},
                transaction_id=transaction_id, formatted=True,
            ))
            if len(rows) != 1:
                raise PermissionError("invalid email OTP")
            if not hmac.compare_digest(rows[0]["code_digest"], expected_digest):
                self.execute(
                    """UPDATE service.app_email_login_challenge SET attempts=attempts+1
                       WHERE participant_id=CAST(:participant_id AS uuid)""",
                    {"participant_id": participant_id}, transaction_id=transaction_id,
                )
                bad_code = True
            self.commit(transaction_id)
        except Exception:
            self.rollback(transaction_id)
            raise
        if bad_code:
            raise PermissionError("invalid email OTP")
        return VerifiedEmailOtp(mailbox, expected_digest, _issuer=_PROOF_ISSUER)
