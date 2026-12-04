"""Age and explicitly accepted signup notices for a protected app login.

The issuer stores a token digest and the separately accepted sensitive version.
Provider authentication alone never grants sensitive-care consent.
It is deliberately separate from the legacy beta intake-session contract.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from typing import Any, Callable
from uuid import uuid4

from .app_account_postgres import _rows
from .config_loader import load
from .app_signup_notices import required_signup_versions


class PostgresAppProtectionSessionIssuer:
    def __init__(
        self,
        execute: Callable[..., dict[str, Any]],
        begin: Callable[[], str],
        commit: Callable[[str], None],
        rollback: Callable[[str], None],
    ) -> None:
        self.execute = execute
        self.begin = begin
        self.commit = commit
        self.rollback = rollback

    def issue(self, *, age_gate: str, accepted_notices: dict[str, str]) -> dict[str, str]:
        policy = load("beta_privacy")
        expected_notices = required_signup_versions(
            policy, load("app_login_plan")["protection_session"]["required_notice_keys"],
        )
        if age_gate != policy["age_gate"]["allowed_value"] or accepted_notices != expected_notices:
            raise ValueError("current age gate and member notices required")

        participant_id = str(uuid4())
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        retention = f"{int(policy['retention']['service_data_retention_days'])} days"
        transaction_id = self.begin()
        try:
            rows = _rows(self.execute(
                """INSERT INTO service.participant_session
                   (participant_id, token_digest, age_gate, accepted_notice_versions, expires_at)
                   VALUES (CAST(:participant_id AS uuid), decode(:digest,'hex'), :age_gate,
                           CAST(:accepted AS jsonb), now()+CAST(:retention AS interval))
                   RETURNING to_char(expires_at AT TIME ZONE 'UTC',
                       'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS expires_at""",
                {
                    "participant_id": participant_id,
                    "digest": digest,
                    "age_gate": age_gate,
                    "accepted": json.dumps(expected_notices, separators=(",", ":")),
                    "retention": retention,
                }, transaction_id=transaction_id, formatted=True,
            ))
            if len(rows) != 1 or not isinstance(rows[0].get("expires_at"), str):
                raise RuntimeError("protection session insert was not confirmed")

            # Preserve the existing payload-free audit chain in the same transaction.
            self.execute("SELECT pg_advisory_xact_lock(734004)", transaction_id=transaction_id)
            previous = _rows(self.execute(
                "SELECT event_hash FROM audit.access_event ORDER BY event_id DESC LIMIT 1",
                transaction_id=transaction_id, formatted=True,
            ))
            previous_hash = str(previous[0]["event_hash"]) if previous else "GENESIS"
            subject_ref = hashlib.sha256(
                ("skinanalysis-p3-a04:" + participant_id).encode("utf-8")
            ).hexdigest()
            event_hash = hashlib.sha256(
                f"{previous_hash}|participant|session_created|service|{subject_ref}|allowed|{uuid4()}".encode("utf-8")
            ).hexdigest()
            self.execute(
                """INSERT INTO audit.access_event
                   (actor_role, action, zone, subject_ref, outcome, previous_hash, event_hash)
                   VALUES ('participant','session_created','service',:subject_ref,'allowed',
                           :previous_hash,:event_hash)""",
                {"subject_ref": subject_ref, "previous_hash": previous_hash, "event_hash": event_hash},
                transaction_id=transaction_id,
            )
            self.commit(transaction_id)
            return {"session_token": token, "expires_at": rows[0]["expires_at"]}
        except Exception:
            self.rollback(transaction_id)
            raise
