"""Transactional PostgreSQL lifecycle for separately consented sensitive app history.

This is a quiesced server composition seam.  It schedules immediate deletion
at an approved service-history end event and never accepts a client account or
consent reference.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from typing import Any, Callable

from .app_account_postgres import PostgresAccountRepository, _rows
from .app_history_lock import lock_active_history_participant
from .app_participant_context import require_server_participant_context
from .config_loader import load
from .app_signup_notices import required_signup_versions, history_signup_binding


def _utc(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("occurred_at must be timezone-aware UTC")
    return value.astimezone(timezone.utc).isoformat()


class HistoryConsentChanged(ValueError):
    """The user's displayed choice no longer matches the locked consent state."""


class HistoryNoticeUnavailable(PermissionError):
    """The trusted route can no longer authorize the exact history notice."""


class PostgresAppHistoryLifecycle:
    def __init__(
        self,
        execute: Callable[..., dict[str, Any]],
        begin: Callable[[], str],
        commit: Callable[[str], None],
        rollback: Callable[[str], None],
        *,
        accounts: PostgresAccountRepository,
        random_bytes: Callable[[int], bytes] = os.urandom,
        history_notice_version: str | None = None,
        after_history_ended: Callable | None = None,
    ):
        self.execute=execute; self.begin=begin; self.commit=commit; self.rollback=rollback
        self.accounts=accounts; self.random_bytes=random_bytes
        # Must be bound by the reviewed server composition, never a request field.
        self.history_notice_version=history_notice_version
        self.after_history_ended=after_history_ended

    def grant_for_participant(
        self, *, participant: object, sensitive_consent: object,
        accepted_notice_version: str,
        expected_revision: str | None = None,
        verify_notice_authority: Callable[[], bool] | None = None,
    ) -> dict[str, bool]:
        """Record an explicit, versioned history choice, never inferred from login.

        No route is deployed by this seam. The future handler must receive a
        separate affirmative choice and bind the displayed notice to the exact
        trusted version configured here. Collection time is always server time.
        A four-notice signup profile additionally requires that exact history
        acceptance in the locked server session; legacy three-notice profiles
        retain their separate optional choice.
        HTTP routes supply their trusted notice checker, never a client flag.
        The unregistered local contract can still exercise a fixed draft notice.
        """
        from .app_account_access import _require_server_sensitive_consent_context

        def require_notice_authority():
            if verify_notice_authority is None:
                return
            try:
                verified=callable(verify_notice_authority) and verify_notice_authority() is True
            except Exception:
                verified=False
            if not verified:
                raise HistoryNoticeUnavailable("current exact history notice required")

        require_notice_authority()
        expected=self.history_notice_version
        if not isinstance(expected,str) or not expected.strip() or accepted_notice_version!=expected:
            raise ValueError("current separate history notice required")
        session=require_server_participant_context(participant)
        capability=_require_server_sensitive_consent_context(sensitive_consent)
        capability.require_participant(session.participant_id)
        account_ref=self.accounts.account_for_participant(participant_id=session.participant_id)
        config=load("app_sensitive_retention")
        privacy=load("beta_privacy")
        keys=load("app_login_plan")["protection_session"]["required_notice_keys"]
        required=required_signup_versions(privacy,keys)
        binding=history_signup_binding(load("app_history_consent"),privacy,keys)
        if binding is not None and binding[1]!=expected:
            raise ValueError("signup and history notice versions must match")
        transaction_id=self.begin()
        try:
            self._lock_account_session(account_ref,session.participant_id,transaction_id)
            self.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
                {"lock_key":f"app-history-end:{account_ref}"},transaction_id=transaction_id,
            )
            require_notice_authority()
            self._check_revision(account_ref,transaction_id,expected_revision)
            rows=_rows(self.execute(
                """SELECT p.accepted_notice_versions->>'service_terms' AS service_terms,
                          p.accepted_notice_versions->>'general_personal_information' AS general_personal_information,
                          p.accepted_notice_versions->>'sensitive_information' AS sensitive_information,
                          p.accepted_notice_versions->>'history_storage' AS history_storage,
                          p.age_gate
                   FROM service.participant_session p
                   WHERE p.participant_id=CAST(:participant_id AS uuid)""",
                {"participant_id":session.participant_id},transaction_id=transaction_id,formatted=True,
            ))
            expected_age=load("beta_privacy")["age_gate"]["allowed_value"]
            # Data API represents JSONB columns as strings in formattedRecords.
            # Project only the required scalar versions, as the session verifier
            # does, while retaining the exact locked notice and age checks.
            if len(rows)!=1 or rows[0].get("age_gate")!=expected_age or any(rows[0].get(key)!=version for key,version in required.items()):
                raise ValueError("current versioned member and sensitive notices required")
            active=_rows(self.execute(
                """SELECT policy,notice_version,granted_at<=clock_timestamp() AS effective
                   FROM service.app_history_consent WHERE account_ref=:account_ref
                     AND status='ACTIVE' FOR UPDATE""",
                {"account_ref":account_ref},transaction_id=transaction_id,formatted=True,
            ))
            if active:
                if len(active)!=1 or active[0].get("policy")!=config["launch_policy"] or active[0].get("notice_version")!=expected or active[0].get("effective") is not True:
                    raise ValueError("existing history consent requires explicit reconciliation")
                require_notice_authority()
                self.commit(transaction_id)
                return {"granted":False}
            entropy=self.random_bytes(32)
            if not isinstance(entropy,bytes) or len(entropy)!=32:
                raise ValueError("consent reference entropy must be 32 bytes")
            require_notice_authority()
            self.execute(
                """INSERT INTO service.app_history_consent(
                       account_ref,consent_ref,policy,notice_version,status,granted_at)
                   VALUES(:account_ref,:consent_ref,:policy,:notice_version,'ACTIVE',clock_timestamp())""",
                {"account_ref":account_ref,"consent_ref":"sha256:"+hashlib.sha256(entropy).hexdigest(),
                 "policy":config["launch_policy"],"notice_version":expected},transaction_id=transaction_id,
            )
            require_notice_authority()
            self.commit(transaction_id)
            return {"granted":True}
        except Exception:
            self.rollback(transaction_id)
            raise

    def _status_in_transaction(self,account_ref: str,transaction_id: str) -> dict[str,str]:
        expected=self.history_notice_version
        if not isinstance(expected,str) or not expected.strip():
            raise ValueError("current separate history notice required")
        rows=_rows(self.execute(
            """SELECT consent_ref,policy,notice_version,status,granted_at::text AS granted_at,ended_at::text AS ended_at,
                      granted_at<=clock_timestamp() AS effective
               FROM service.app_history_consent WHERE account_ref=:account_ref
               ORDER BY granted_at,consent_ref FOR UPDATE""",
            {"account_ref":account_ref},transaction_id=transaction_id,formatted=True,
        ))
        active=[row for row in rows if row.get("status")=="ACTIVE"]
        if len(active)>1 or any(row.get("status") not in ("ACTIVE","ENDED") for row in rows):
            raise RuntimeError("history consent integrity failure")
        state="not_consented"
        if active:
            row=active[0]
            state="consented" if (row.get("policy")==load("app_sensitive_retention")["launch_policy"]
                and row.get("notice_version")==expected and row.get("effective") is True) else "review_required"
        # An opaque, account-bound revision prevents a delayed grant from undoing
        # a more recent withdrawal. No account/consent identifiers leave the server.
        revision=hashlib.sha256(json.dumps([account_ref,expected,rows],
            sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()
        return {"state":state,"notice_version":expected,"revision":revision}

    def _check_revision(self,account_ref: str,transaction_id: str,expected: str | None) -> None:
        if expected is not None and self._status_in_transaction(account_ref,transaction_id)["revision"]!=expected:
            raise HistoryConsentChanged("history consent changed; read before choosing")

    def read_for_participant(self, *, participant: object,
                             before_projection: Callable[[], None] | None = None) -> dict[str,str]:
        if before_projection is not None and not callable(before_projection):
            raise ValueError("trusted projection guard required")
        session=require_server_participant_context(participant)
        account_ref=self.accounts.account_for_participant(participant_id=session.participant_id)
        value=self._read_for_account(account_ref,session.participant_id)
        if before_projection is not None:
            # Release the first transaction before the final verifier. It may
            # observe a concurrent choice; never hold DB locks across that call.
            before_projection()
            if self.accounts.account_for_participant(participant_id=session.participant_id)!=account_ref:
                raise PermissionError("current account binding required")
            current=self._read_for_account(account_ref,session.participant_id)
            if current!=value:
                raise HistoryConsentChanged("history consent changed; read before choosing")
            if self.accounts.account_for_participant(participant_id=session.participant_id)!=account_ref:
                raise PermissionError("current account binding required")
        return value

    def _read_for_account(self,account_ref: str,participant_id: str) -> dict[str,str]:
        transaction_id=self.begin()
        try:
            self._lock_account_session(account_ref,participant_id,transaction_id)
            self.execute("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
                {"lock_key":f"app-history-end:{account_ref}"},transaction_id=transaction_id)
            value=self._status_in_transaction(account_ref,transaction_id)
            self.commit(transaction_id)
            return value
        except Exception:
            self.rollback(transaction_id)
            raise

    def _lock_account_session(self,account_ref: str,participant_id: str,transaction_id: str) -> None:
        lock_active_history_participant(self.execute,account_ref=account_ref,
            participant_id=participant_id,transaction_id=transaction_id)

    def end_for_participant(
        self,
        *,
        participant: object,
        reason: str,
        occurred_at: datetime,
        expected_revision: str | None = None,
    ) -> dict[str, bool]:
        config=load("app_sensitive_retention")
        if reason == "paid_subscription_end" or reason not in config["service_history_end_events"]:
            raise ValueError("unsupported service-history end reason")
        occurred=_utc(occurred_at)
        session=require_server_participant_context(participant)
        account_ref=self.accounts.account_for_participant(participant_id=session.participant_id)
        entropy=self.random_bytes(32)
        if not isinstance(entropy,bytes) or len(entropy)!=32:
            raise ValueError("event reference entropy must be 32 bytes")
        event_ref="sha256:"+hashlib.sha256(entropy).hexdigest()
        transaction_id=self.begin()
        try:
            self._lock_account_session(account_ref,session.participant_id,transaction_id)
            if expected_revision is not None:
                self.execute("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
                    {"lock_key":f"app-history-end:{account_ref}"},transaction_id=transaction_id)
                self._check_revision(account_ref,transaction_id,expected_revision)
            ended=self._end_account_history_in_transaction(
                account_ref=account_ref,reason=reason,occurred=occurred,
                event_ref=event_ref,transaction_id=transaction_id,
            )
            self.commit(transaction_id)
            return {"ended":ended}
        except Exception:
            self.rollback(transaction_id)
            raise

    def _end_account_history_in_transaction(
        self, *, account_ref: str, reason: str, occurred: str,
        event_ref: str, transaction_id: str,
    ) -> bool:
        """Internal composition only: caller owns authorization, locks and commit."""
        self.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
            {"lock_key":f"app-history-end:{account_ref}"},transaction_id=transaction_id,
        )
        rows=_rows(self.execute(
            """SELECT consent_ref,status FROM service.app_history_consent
               WHERE account_ref=:account_ref ORDER BY granted_at DESC FOR UPDATE""",
            {"account_ref":account_ref},transaction_id=transaction_id,formatted=True,
        ))
        active=[row for row in rows if row.get("status")=="ACTIVE"]
        if not active:
            return False
        if len(active)!=1:
            raise RuntimeError("history consent integrity failure")
        consent_ref=active[0]["consent_ref"]
        self.execute(
            """INSERT INTO service.app_history_end_event(
                   event_ref,account_ref,consent_ref,reason,occurred_at)
               VALUES(:event_ref,:account_ref,:consent_ref,:reason,CAST(:occurred_at AS timestamptz))""",
            {"event_ref":event_ref,"account_ref":account_ref,"consent_ref":consent_ref,
             "reason":reason,"occurred_at":occurred},transaction_id=transaction_id,
        )
        self.execute(
            """UPDATE service.app_history_consent
               SET status='ENDED',ended_at=CAST(:occurred_at AS timestamptz),end_reason=:reason
               WHERE account_ref=:account_ref AND consent_ref=:consent_ref AND status='ACTIVE'""",
            {"account_ref":account_ref,"consent_ref":consent_ref,"reason":reason,
             "occurred_at":occurred},transaction_id=transaction_id,
        )
        self.execute(
            """UPDATE care_sensitive.app_history_record
               SET delete_after=CASE
                     WHEN delete_after IS NULL OR delete_after>CAST(:occurred_at AS timestamptz)
                     THEN CAST(:occurred_at AS timestamptz) ELSE delete_after END,
                   state='PENDING_DELETE'
               WHERE account_ref=:account_ref AND consent_ref=:consent_ref""",
            {"account_ref":account_ref,"consent_ref":consent_ref,"occurred_at":occurred},
            transaction_id=transaction_id,
        )
        if self.after_history_ended is not None:
            self.after_history_ended(self.execute,account_ref,consent_ref,event_ref,transaction_id)
        return True
