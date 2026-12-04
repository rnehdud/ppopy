"""Quiesced account closure/history scheduling seam; not a deletion receipt.

No HTTP route or runtime composition activates this repository. Physical purge,
other data zones, backup replay and statutory transaction retention are separate.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
import re

from .app_account_postgres import PostgresAccountRepository, _rows
from .app_history_postgres import PostgresAppHistoryLifecycle, _utc
from .app_participant_context import require_server_participant_context
from .config_loader import load
from .app_account_session_revocation import rotate_bound_account_sessions


class PostgresAppAccountWithdrawalRepository:
    def __init__(self, execute, begin, commit, rollback, *, random_bytes=os.urandom, after_history_ended=None):
        self.execute=execute; self.begin=begin; self.commit=commit; self.rollback=rollback
        self.accounts=PostgresAccountRepository(execute,begin,commit,rollback)
        self.history=PostgresAppHistoryLifecycle(execute,begin,commit,rollback,accounts=self.accounts,after_history_ended=after_history_ended)
        self.random_bytes=random_bytes

    def _append_withdrawal_audit(self, account_ref, event_ref, transaction_id):
        # Share the established access-event chain lock with the session worker.
        # No personal payload, provider identity or claimed deletion is logged.
        self.execute("SELECT pg_advisory_xact_lock(734004)",transaction_id=transaction_id)
        result=self.execute(
            "SELECT event_hash FROM audit.access_event ORDER BY event_id DESC LIMIT 1",
            transaction_id=transaction_id,formatted=True,
        )
        try:
            rows=json.loads(result["formattedRecords"])
        except (KeyError,TypeError,ValueError) as error:
            raise RuntimeError("audit chain unavailable") from error
        if not isinstance(rows,list) or len(rows)>1 or any(
            not isinstance(row,dict) or set(row)!={"event_hash"} or
            not isinstance(row["event_hash"],str) or
            re.fullmatch(r"[0-9a-f]{64}",row["event_hash"]) is None for row in rows
        ):
            raise RuntimeError("audit chain unavailable")
        previous=rows[0]["event_hash"] if rows else "GENESIS"
        action="app_account_withdrawal_requested"
        zone="app_account_history"
        digest=hashlib.sha256(
            f"{previous}|participant|{action}|{zone}|{account_ref}|allowed|{event_ref}".encode()
        ).hexdigest()
        written=self.execute(
            """INSERT INTO audit.access_event
               (actor_role,action,zone,subject_ref,outcome,previous_hash,event_hash)
               VALUES ('participant',:action,:zone,:subject_ref,'allowed',:previous_hash,:event_hash)""",
            {"action":action,"zone":zone,"subject_ref":account_ref,
             "previous_hash":previous,"event_hash":digest},transaction_id=transaction_id,
        )
        if type(written.get("numberOfRecordsUpdated")) is not int or written["numberOfRecordsUpdated"]!=1:
            raise RuntimeError("withdrawal audit not confirmed")
        return digest

    def request_withdrawal(self, *, participant: object, provider_reauthentication=None,
                           withdrawal_status_guard=None) -> dict[str, bool]:
        """Close the authenticated account and schedule active history atomically.

        No current notice acceptance or sensitive capability is needed to leave.
        References and the end timestamp come exclusively from the server.
        """
        session=require_server_participant_context(participant)
        if provider_reauthentication is not None:
            from .app_provider_withdrawal_close_local import require_close_authority_local
            require_close_authority_local(provider_reauthentication, session)
        if withdrawal_status_guard is not None:
            from .app_withdrawal_status_lookup_local import require_lookup_close_guard
            require_lookup_close_guard(withdrawal_status_guard, provider_reauthentication)
        if "account_withdrawal" not in load("app_sensitive_retention")["service_history_end_events"]:
            raise ValueError("account withdrawal policy unavailable")
        account_ref=self.accounts.account_for_participant(participant_id=session.participant_id)
        entropy=self.random_bytes(32)
        if not isinstance(entropy,bytes) or len(entropy)!=32:
            raise ValueError("event reference entropy must be 32 bytes")
        event_ref="sha256:"+hashlib.sha256(entropy).hexdigest()
        transaction_id=self.begin()
        commit_started=False
        try:
            # Exclusive first: upgrading a shared account lock could deadlock
            # concurrent withdrawals. Writes hold share locks until commit.
            rows=_rows(self.execute(
                "SELECT account_ref FROM identity.app_account WHERE account_ref=:account_ref AND state='ACTIVE' FOR UPDATE",
                {"account_ref":account_ref},transaction_id=transaction_id,formatted=True,
            ))
            if len(rows)!=1:
                raise ValueError("active account required")
            self.history._lock_account_session(account_ref,session.participant_id,transaction_id)
            if provider_reauthentication is not None:
                provider_reauthentication.lock_before_close(
                    self.execute, account_ref=account_ref, transaction_id=transaction_id,
                )
            if withdrawal_status_guard is not None:
                withdrawal_status_guard.lock_before_close(self.execute, account_ref=account_ref,
                    transaction_id=transaction_id, authority=provider_reauthentication)
            # Data API formattedRecords omits timestamptz offsets. Project the
            # server clock to UTC text rather than inferring a missing zone.
            clock=_rows(self.execute("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') AS occurred_at",
                transaction_id=transaction_id,formatted=True))
            if len(clock)!=1 or not isinstance(clock[0].get("occurred_at"),str):
                raise RuntimeError("server clock unavailable")
            server_time=datetime.fromisoformat(clock[0]["occurred_at"].replace("Z","+00:00"))
            if server_time.tzinfo is None:
                raise RuntimeError("server clock must include timezone")
            occurred=_utc(server_time.astimezone(timezone.utc))
            ended=self.history._end_account_history_in_transaction(
                account_ref=account_ref,reason="account_withdrawal",occurred=occurred,
                event_ref=event_ref,transaction_id=transaction_id,
            )
            # Include legacy/previously ended history too, without extending
            # any earlier deadline or rewriting its original consent/event.
            scheduled=self.execute(
                """UPDATE care_sensitive.app_history_record SET
                   delete_after=CASE WHEN delete_after IS NULL OR delete_after>CAST(:occurred_at AS timestamptz)
                     THEN CAST(:occurred_at AS timestamptz) ELSE delete_after END,
                   state='PENDING_DELETE' WHERE account_ref=:account_ref""",
                {"account_ref":account_ref,"occurred_at":occurred},transaction_id=transaction_id,
            )
            count=scheduled.get("numberOfRecordsUpdated")
            if type(count) is not int or count<0:
                raise RuntimeError("history scheduling not confirmed")
            rotate_bound_account_sessions(self.execute,account_ref=account_ref,
                transaction_id=transaction_id,random_bytes=self.random_bytes,
                required_participant=session.participant_id)
            audit_hash=self._append_withdrawal_audit(account_ref,event_ref,transaction_id)
            # A waiting or long operation must not extend the session lifetime.
            self.history._lock_account_session(account_ref,session.participant_id,transaction_id)
            if provider_reauthentication is not None:
                # Recheck verifier age immediately before closure. The original
                # session digest has now been rotated by this transaction.
                provider_reauthentication.recheck_before_commit(
                    self.execute, account_ref=account_ref, transaction_id=transaction_id,
                )
            result=self.execute(
                "UPDATE identity.app_account SET state='WITHDRAWN',withdrawn_at=CAST(:occurred_at AS timestamptz) WHERE account_ref=:account_ref AND state='ACTIVE'",
                {"account_ref":account_ref,"occurred_at":occurred},transaction_id=transaction_id,
            )
            if type(result.get("numberOfRecordsUpdated")) is not int or result["numberOfRecordsUpdated"]!=1:
                raise RuntimeError("account closure failed")
            if withdrawal_status_guard is not None:
                withdrawal_status_guard.bind_closed_audit(self.execute, account_ref=account_ref,
                    transaction_id=transaction_id, event_hash=audit_hash, withdrawn_at=occurred)
            commit_started=True
            self.commit(transaction_id)
            return {"account_closed":True,"history_deletion_scheduled":ended or count>0}
        except Exception:
            if not commit_started:self.rollback(transaction_id)
            raise
