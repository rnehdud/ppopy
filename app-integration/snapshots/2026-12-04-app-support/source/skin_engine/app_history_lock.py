"""Reviewed, quiesced row-lock seam; no binding UPDATE authority for the caller."""

from .app_account_postgres import _rows


def lock_active_history_participant(execute, *, account_ref, participant_id, transaction_id):
    rows = _rows(execute(
        """SELECT service.lock_active_app_history_participant(
               :account_ref,CAST(:participant_id AS uuid)) AS locked""",
        {"account_ref": account_ref, "participant_id": participant_id},
        transaction_id=transaction_id, formatted=True,
    ))
    if len(rows) != 1 or rows[0].get("locked") is not True:
        raise PermissionError("active account-bound participant session required")
