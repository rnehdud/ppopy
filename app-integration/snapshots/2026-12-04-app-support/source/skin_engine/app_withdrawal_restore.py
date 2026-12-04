"""Local isolated restore seam with separately read authoritative evidence.

No HTTP entry point, runtime wiring, physical purge or source database mutation.
The source must be the preserved post-withdrawal authority, never the old restore.
"""
from dataclasses import dataclass
from datetime import datetime,timezone
import os
import re

from tools.p3_a05_retention import _guard_app_history_worker,_returned_rows
from .app_account_session_revocation import rotate_bound_account_sessions
from .config_loader import load

AUTHORITATIVE_QUERY = '''WITH observation AS MATERIALIZED (SELECT clock_timestamp() AS observed_at),
           withdrawals AS (SELECT a.account_ref,a.withdrawn_at,e.event_hash
           FROM identity.app_account a LEFT JOIN audit.access_event e
             ON e.subject_ref=a.account_ref AND e.actor_role='participant'
               AND e.action='app_account_withdrawal_requested'
               AND e.zone='app_account_history' AND e.outcome='allowed'
           WHERE a.state='WITHDRAWN' ORDER BY a.account_ref LIMIT :limit)
           SELECT w.account_ref,
             to_char(w.withdrawn_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS withdrawn_at,
             w.event_hash,
             to_char(o.observed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS observed_at
           FROM observation o LEFT JOIN withdrawals w ON true ORDER BY w.account_ref'''

_ISSUER=object()
_REF=re.compile(r"sha256:[0-9a-f]{64}\Z")
_HASH=re.compile(r"[0-9a-f]{64}\Z")


def _time(value):
    if not isinstance(value,str):raise RuntimeError("withdrawal evidence timestamp unavailable")
    try:result=datetime.fromisoformat(value.replace("Z","+00:00"))
    except ValueError as error:raise RuntimeError("withdrawal evidence timestamp unavailable") from error
    if result.tzinfo is None:raise RuntimeError("withdrawal evidence timestamp unavailable")
    return result.astimezone(timezone.utc)


@dataclass(frozen=True)
class _Withdrawal:
    account_ref:str
    withdrawn_at:str
    event_hash:str


class ServerWithdrawalRestoreEvidence:
    __slots__=("_entries","_observed_at")
    def __init__(self,entries,*,observed_at=None,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError("authoritative withdrawal reader required")
        object.__setattr__(self,"_entries",tuple(entries))
        object.__setattr__(self,"_observed_at",_time(observed_at).isoformat())
    def __setattr__(self,name,value):raise AttributeError("withdrawal restore evidence is immutable")


def _check_withdrawal_freshness(execute,evidence,*,transaction_id,not_before=None):
    """Bound source observation age against target DB time; not source identity.

    A recent clock does not prove the adapter is the preserved authority or that
    a replica has caught up. Those operational contracts remain separately gated.
    """
    if type(evidence) is not ServerWithdrawalRestoreEvidence:
        raise ValueError("authoritative server withdrawal evidence required")
    policy=load("app_withdrawal_authority_review")
    if (policy.get("scope")!="isolated_local_review" or policy.get("runtime_enabled") is not False
            or policy.get("public_enabled") is not False
            or type(policy.get("max_observation_age_seconds")) is not int
            or policy["max_observation_age_seconds"]<=0):
        raise RuntimeError("withdrawal authority review policy unavailable")
    rows=_returned_rows(execute("SELECT clock_timestamp() AS authority_checked_at",
        transaction_id=transaction_id,formatted=True))
    if len(rows)!=1 or set(rows[0])!={"authority_checked_at"}:
        raise RuntimeError("withdrawal authority clock unconfirmed")
    checked=_time(rows[0]["authority_checked_at"])
    observed=_time(evidence._observed_at)
    age=(checked-observed).total_seconds()
    if age<0 or age>policy["max_observation_age_seconds"]:
        raise RuntimeError("withdrawal authority observation stale or future")
    if not_before is not None and checked<not_before:
        raise RuntimeError("withdrawal authority clock moved backwards")
    return checked


def _select_authoritative_withdrawals(evidence, account_refs):
    """Internal stage view of a complete issued snapshot, never new authority."""
    _guard_app_history_worker(restore_rehearsal=True)
    if type(evidence) is not ServerWithdrawalRestoreEvidence:
        raise ValueError("authoritative server withdrawal evidence required")
    if (type(account_refs) is not tuple or any(type(ref) is not str for ref in account_refs)
            or account_refs != tuple(sorted(set(account_refs)))):
        raise ValueError("exact sorted unique stage accounts required")
    entries = {item.account_ref: item for item in evidence._entries}
    if any(ref not in entries for ref in account_refs):
        raise ValueError("stage account outside authoritative snapshot")
    return ServerWithdrawalRestoreEvidence((entries[ref] for ref in account_refs),
        observed_at=evidence._observed_at,_issuer=_ISSUER)


def read_authoritative_withdrawal_evidence(execute,*,limit=100):
    """Read only the separately preserved authority via a trusted DB adapter.

    The returned opaque object is not an imported JSON assertion. The caller
    must prove source/target isolation before any future operational deployment.
    Overflow/incomplete evidence fails closed rather than approving a subset.
    """
    _guard_app_history_worker(restore_rehearsal=True)
    if type(limit) is not int or not 1<=limit<=500:raise ValueError("withdrawal evidence limit must be between 1 and 500")
    rows=_returned_rows(execute(
        AUTHORITATIVE_QUERY,
        {"limit":limit+1},formatted=True,
    ))
    return _parse_authoritative_withdrawals(rows,limit=limit)


def _parse_authoritative_withdrawals(rows,*,limit):
    """Same strict parser for separately authenticated reader entry points."""
    if type(limit) is not int or not 1<=limit<=500:raise ValueError('bounded authority snapshot required')
    if not rows:raise RuntimeError("withdrawal snapshot observation unavailable")
    if len(rows)>limit:raise RuntimeError("withdrawal evidence requires a complete bounded snapshot")
    entries=[];seen=set();hashes=set();observed=None;previous=None
    for row in rows:
        if set(row)!={"account_ref","withdrawn_at","event_hash","observed_at"}:
            raise RuntimeError("withdrawal evidence fields unavailable")
        current=_time(row["observed_at"])
        if observed is not None and observed!=current:
            raise RuntimeError("withdrawal snapshot observation inconsistent")
        observed=current
        if all(row[key] is None for key in ("account_ref","withdrawn_at","event_hash")):
            if len(rows)!=1:raise RuntimeError("withdrawal empty snapshot inconsistent")
            continue
        account=row["account_ref"];digest=row["event_hash"]
        if (not isinstance(account,str) or not _REF.fullmatch(account) or account in seen
                or (previous is not None and account<=previous)):
            raise RuntimeError("withdrawal evidence identity unavailable")
        if not isinstance(digest,str) or not _HASH.fullmatch(digest) or digest in hashes:
            raise RuntimeError("withdrawal audit evidence unavailable")
        withdrawn=_time(row["withdrawn_at"])
        if withdrawn>_time(row["observed_at"]):raise RuntimeError("withdrawal evidence is in the future")
        seen.add(account);hashes.add(digest);previous=account
        entries.append(_Withdrawal(account,withdrawn.isoformat(),digest))
    return ServerWithdrawalRestoreEvidence(entries,observed_at=observed.isoformat(),_issuer=_ISSUER)


class PostgresAccountRestoreReclosure:
    def __init__(self,execute,begin,commit,rollback,*,random_bytes=os.urandom):
        self.execute=execute;self.begin=begin;self.commit=commit;self.rollback=rollback
        self.random_bytes=random_bytes

    def _guard(self):
        _guard_app_history_worker(restore_rehearsal=True)

    def reclose(self,evidence):
        self._guard()
        if type(evidence) is not ServerWithdrawalRestoreEvidence:
            raise ValueError("authoritative server withdrawal evidence required")
        tx=self.begin();closed=rotated=scheduled=missing=0
        try:
            started=_check_withdrawal_freshness(self.execute,evidence,transaction_id=tx)
            for item in sorted(evidence._entries,key=lambda entry:entry.account_ref):
                args={"account_ref":item.account_ref,"withdrawn_at":item.withdrawn_at}
                rows=_returned_rows(self.execute(
                    "SELECT account_ref,created_at FROM identity.app_account WHERE account_ref=:account_ref FOR UPDATE",
                    {"account_ref":item.account_ref},transaction_id=tx,formatted=True,
                ))
                if not rows:missing+=1;continue
                if len(rows)!=1 or set(rows[0])!={"account_ref","created_at"} or rows[0]["account_ref"]!=item.account_ref:
                    raise RuntimeError("restored account identity unconfirmed")
                if _time(rows[0]["created_at"])>_time(item.withdrawn_at):
                    raise RuntimeError("restored account postdates withdrawal evidence")
                # Reopening a newer consent under the same withdrawn identity
                # is an identity conflict, not permission to backdate it.
                conflicts=_returned_rows(self.execute(
                    "SELECT consent_ref FROM service.app_history_consent WHERE account_ref=:account_ref AND granted_at>CAST(:withdrawn_at AS timestamptz)",
                    args,transaction_id=tx,formatted=True,
                ))
                if conflicts:raise RuntimeError("restored consent postdates withdrawal evidence")
                self._write_one(self.execute(
                    """UPDATE identity.app_account SET state='WITHDRAWN',
                       withdrawn_at=LEAST(COALESCE(withdrawn_at,CAST(:withdrawn_at AS timestamptz)),CAST(:withdrawn_at AS timestamptz))
                       WHERE account_ref=:account_ref""",args,transaction_id=tx,
                ))
                self._write_count(self.execute(
                    """UPDATE service.app_history_consent SET status='ENDED',ended_at=CAST(:withdrawn_at AS timestamptz),end_reason='account_withdrawal'
                       WHERE account_ref=:account_ref AND status='ACTIVE'""",args,transaction_id=tx,
                ))
                scheduled+=self._write_count(self.execute(
                    """UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',
                       delete_after=LEAST(COALESCE(delete_after,CAST(:withdrawn_at AS timestamptz)),CAST(:withdrawn_at AS timestamptz))
                       WHERE account_ref=:account_ref""",args,transaction_id=tx,
                ))
                rotated+=rotate_bound_account_sessions(self.execute,account_ref=item.account_ref,
                    transaction_id=tx,random_bytes=self.random_bytes)
                closed+=1
            _check_withdrawal_freshness(self.execute,evidence,transaction_id=tx,not_before=started)
            self.commit(tx)
        except Exception:
            self.rollback(tx);raise
        return {"confirmed_closed_accounts":closed,"rotated_bound_sessions":rotated,
                "scheduled_history_records":scheduled,"absent_accounts":missing}

    @staticmethod
    def _write_count(result,maximum=None):
        count=result.get("numberOfRecordsUpdated")
        if type(count) is not int or count<0 or (maximum is not None and count>maximum):
            raise RuntimeError("restore write unconfirmed")
        return count

    @classmethod
    def _write_one(cls,result):
        if cls._write_count(result,maximum=1)!=1:raise RuntimeError("restore write unconfirmed")
        return 1
