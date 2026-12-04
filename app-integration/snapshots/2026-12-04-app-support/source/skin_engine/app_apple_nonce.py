"""Issue and check short-lived Apple nonces for an age/notice-gated bearer.

Only SHA-256 digests are persisted. The client must send the challenge back
with its ID token; the final account transaction consumes it exactly once.
This module does not expose a deployed route or enable Apple login.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any, Callable

from .app_account_postgres import _rows
from .app_participant_context import require_server_participant_context
from .config_loader import load


_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,200}\Z")
_NONCE = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")


class PostgresAppleLoginNonce:
    """Bind one current challenge to a verified protection session."""

    def __init__(self, execute: Callable[..., dict[str, Any]]):
        self.execute = execute

    @staticmethod
    def digest_nonce(nonce: str) -> str:
        if not isinstance(nonce, str) or not _NONCE.fullmatch(nonce):
            raise ValueError("valid Apple login nonce required")
        return hashlib.sha256(nonce.encode("ascii")).hexdigest()

    @staticmethod
    def _session(participant: object, current_token: str) -> tuple[str, str]:
        session = require_server_participant_context(participant)
        if not isinstance(current_token, str) or not _TOKEN.fullmatch(current_token):
            raise ValueError("valid current protection bearer required")
        return session.participant_id, hashlib.sha256(current_token.encode("ascii")).hexdigest()

    def issue(self, *, participant: object, current_token: str) -> dict[str, str]:
        participant_id, token_digest = self._session(participant, current_token)
        nonce = secrets.token_urlsafe(32)
        nonce_digest = self.digest_nonce(nonce)
        policy = load("beta_privacy")
        rows = _rows(self.execute(
            """INSERT INTO service.app_apple_login_nonce(
                   participant_id,session_token_digest,nonce_digest,expires_at)
               SELECT p.participant_id,p.token_digest,decode(:nonce_digest,'hex'),
                      LEAST(p.expires_at,now()+interval '5 minutes')
               FROM service.participant_session p
               WHERE p.participant_id=CAST(:participant_id AS uuid)
                 AND encode(p.token_digest,'hex')=:token_digest
                 AND p.expires_at>now()+interval '1 second'
                 AND p.age_gate=:age_gate
                 AND p.accepted_notice_versions->>'service_terms'=:service_terms
                 AND p.accepted_notice_versions->>'general_personal_information'=:general_privacy
               ON CONFLICT(participant_id) DO UPDATE
                   SET session_token_digest=EXCLUDED.session_token_digest,
                       nonce_digest=EXCLUDED.nonce_digest,
                       issued_at=now(),expires_at=EXCLUDED.expires_at
               RETURNING to_char(expires_at AT TIME ZONE 'UTC',
                   'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at""",
            {
                "participant_id": participant_id,
                "token_digest": token_digest,
                "nonce_digest": nonce_digest,
                "age_gate": policy["age_gate"]["allowed_value"],
                "service_terms": policy["notices"]["service_terms"]["version"],
                "general_privacy": policy["notices"]["general_personal_information"]["version"],
            }, formatted=True,
        ))
        if len(rows) != 1 or not isinstance(rows[0].get("expires_at"), str):
            raise ValueError("active age-confirmed member session required")
        return {"nonce": nonce, "expires_at": rows[0]["expires_at"]}

    def require(self, *, participant: object, current_token: str, nonce: str) -> str:
        participant_id, token_digest = self._session(participant, current_token)
        nonce_digest = self.digest_nonce(nonce)
        rows = _rows(self.execute(
            """SELECT 1 AS present
               FROM service.app_apple_login_nonce n
               JOIN service.participant_session p USING(participant_id)
               WHERE n.participant_id=CAST(:participant_id AS uuid)
                 AND encode(n.session_token_digest,'hex')=:token_digest
                 AND p.token_digest=n.session_token_digest
                 AND encode(n.nonce_digest,'hex')=:nonce_digest
                 AND n.expires_at>now() AND p.expires_at>now()""",
            {"participant_id": participant_id, "token_digest": token_digest,
             "nonce_digest": nonce_digest}, formatted=True,
        ))
        if len(rows) != 1:
            raise ValueError("current Apple login challenge required")
        return nonce
