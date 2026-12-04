from .app_withdrawal_test_request_context import guard_withdrawal_request_review
"""Read a closed Apple/Google binding using the reviewed metadata-only role.

This does not prove deployment/source origin or issue provider credentials.
It is shared by the OFF, explicitly injected local revocation compositions.
"""
from tools.p3_a05_retention import _returned_rows
from .app_identity import _ref
from .app_withdrawal_restore import read_authoritative_withdrawal_evidence, _time


def read_closed_provider_binding_local(execute, begin, commit, rollback, *, account_ref, provider):
    guard_withdrawal_request_review()
    _ref(account_ref, "account_ref")
    if provider not in ("apple", "google"):
        raise ValueError("reviewed local provider required")
    tx = begin()
    try:
        execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY", transaction_id=tx)
        def read(sql, parameters=None, *, formatted=False):
            return execute(sql, parameters, transaction_id=tx, formatted=formatted)
        evidence = read_authoritative_withdrawal_evidence(read)
        rows = _returned_rows(read("""SELECT a.account_ref,a.created_at,a.state,a.withdrawn_at,
            b.provider,b.provider_subject_ref,current_user AS reader_role
            FROM identity.app_account a JOIN identity.app_auth_binding b USING(account_ref)
            WHERE a.account_ref=:account_ref AND b.provider=:provider""",
            {"account_ref": account_ref, "provider": provider}, formatted=True))
        fields = {"account_ref", "created_at", "state", "withdrawn_at", "provider", "provider_subject_ref", "reader_role"}
        authority = [x for x in evidence._entries if x.account_ref == account_ref]
        if (len(authority) != 1 or len(rows) != 1 or set(rows[0]) != fields
                or rows[0]["account_ref"] != account_ref or rows[0]["state"] != "WITHDRAWN"
                or rows[0]["provider"] != provider or rows[0]["reader_role"] != "miray_app_provider_withdrawal_reader"
                or _time(rows[0]["withdrawn_at"]) != _time(authority[0].withdrawn_at)
                or _time(rows[0]["created_at"]) > _time(authority[0].withdrawn_at)):
            raise RuntimeError("withdrawal binding unconfirmed")
        result = (_ref(rows[0]["provider_subject_ref"], "provider_subject_ref"),
            authority[0].withdrawn_at, authority[0].event_hash)
        commit(tx)
        return result
    except Exception:
        try: rollback(tx)
        except Exception: pass
        raise RuntimeError("withdrawal binding unconfirmed") from None
