"""Authenticated freemium workflow boundary for a future disabled TEST runtime.

HTTP adapters must authenticate the protection session and create a server
workflow identity first. The client cannot select an account, operation
reference, quota allocation, entitlement, or subscription owner here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from .app_account_postgres import PostgresAccountRepository
from .app_account_access import AccountAccessService
from .app_freemium import _utc
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_participant_context import require_server_participant_context
from .app_quota_operation import require_server_quota_operation_context


_CLIENT_RESULT_FIELDS = (
    "policy_version",
    "feature",
    "plan",
    "allowed",
    "limit",
    "used",
    "remaining",
    "status",
    "reason",
    "dispatch",
)


def _server_now() -> datetime:
    return datetime.now(timezone.utc)


class AuthenticatedFreemiumService:
    """Reserve feature work for the account bound to an active app session.

    The service never accepts a subscription reference from its caller. The
    quota repository resolves persisted store streams already bound to the
    authenticated account and fails closed if multiple paid streams conflict.

    Settlement stays with the trusted asynchronous worker using the account
    context captured server-side when the operation is enqueued.  Requiring a
    still-active phone session at settlement time could strand valid work.
    """

    def __init__(
        self,
        accounts: PostgresAccountRepository,
        quotas: PostgresFreemiumQuotaRepository,
        *,
        clock: Callable[[], datetime] = _server_now,
    ):
        self.accounts = accounts
        self.quotas = quotas
        self.clock = clock

    def reserve_for_participant(
        self,
        *,
        participant: object,
        operation: object,
    ) -> dict[str, Any]:
        """Reserve one workflow without accepting a client account claim.

        Internal account, allocation, transaction-period, and participant
        references are deliberately excluded from the returned acknowledgement.
        """
        session = require_server_participant_context(participant)
        workflow = require_server_quota_operation_context(operation)
        account_ref = self.accounts.account_for_participant(
            participant_id=session.participant_id,
        )
        # A still-active session may have withdrawn or superseded notices after
        # sign-in. Recheck current member eligibility before allocating any unit.
        # This baseline check does not grant sensitive processing or storage.
        AccountAccessService(self.accounts).member_context(participant=session)
        result = self.quotas.reserve(
            account_ref=account_ref,
            operation_ref=workflow.operation_ref,
            feature=workflow.feature,
            now=self.clock(),
            resolve_bound_subscription=True,
            participant=session,
        )
        return {field: result[field] for field in _CLIENT_RESULT_FIELDS}

    def _display_account(self, session):
        AccountAccessService(self.accounts).member_context(participant=session)
        return self.accounts.account_for_participant(participant_id=session.participant_id)

    def read_for_participant(
        self, *, participant: object,
        after_read: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Account-bound display only; no client account, clock or operation."""
        if after_read is not None and not callable(after_read):
            raise TypeError("quota display guard must be callable")
        session = require_server_participant_context(participant)
        account_ref = self._display_account(session)
        result = self.quotas.read_status(account_ref=account_ref, participant=session, now=self.clock())
        if after_read is not None:
            after_read()
        if self._display_account(session) != account_ref:
            raise PermissionError("member access required")
        current_result = self.quotas.read_status(account_ref=account_ref, participant=session, now=self.clock())
        if current_result != result:
            # A renewal/revocation or settlement between the first snapshot and
            # final verifier can change this account's plan/period/counts. Only
            # compare two existing display snapshots; never allocate or retry.
            raise ValueError("quota display changed during read")
        if self._display_account(session) != account_ref:
            raise PermissionError("member access required")
        # A display snapshot whose free month or paid period ended during the
        # read must not carry its old counts into the next period. Withhold it;
        # only a new explicit request reads again, without reserving any work.
        current = _utc(self.clock())
        if any(current >= _utc(datetime.fromisoformat(item["period_ends_at"].replace("Z", "+00:00")))
               for item in result["features"]):
            raise ValueError("quota display period ended during read")
        return result
