"""Transaction-owned account bearer rotation; never reads existing tokens."""
import hashlib
import json
import os

from .app_participant_context import _canonical_participant_id


def rotate_bound_account_sessions(execute,*,account_ref,transaction_id,
                                  random_bytes=os.urandom,required_participant=None):
    """Caller holds an exclusive account lock until all rotations commit.

    Lock sessions in stable UUID order and recheck their account binding in the
    UPDATE. No token/expiry/payload is returned, created or deleted here.
    """
    result=execute(
        """SELECT s.participant_id::text AS participant_id,
             (SELECT COUNT(*) FROM service.app_account_participant inventory
               WHERE inventory.account_ref=:account_ref) AS bound_session_count
           FROM service.app_account_participant m JOIN service.participant_session s
             ON s.participant_id=m.participant_id
           WHERE m.account_ref=:account_ref ORDER BY s.participant_id FOR UPDATE OF s""",
        {"account_ref":account_ref},transaction_id=transaction_id,formatted=True,
    )
    try:rows=json.loads(result["formattedRecords"])
    except (KeyError,TypeError,ValueError) as error:raise RuntimeError("bound session inventory unconfirmed") from error
    if not isinstance(rows,list):raise RuntimeError("bound session inventory unconfirmed")
    participants=[]
    for row in rows:
        if (not isinstance(row,dict) or set(row)!={"participant_id","bound_session_count"}
                or type(row["bound_session_count"]) is not int or row["bound_session_count"]!=len(rows)):
            raise RuntimeError("bound session inventory unconfirmed")
        try:participant=_canonical_participant_id(row["participant_id"])
        except ValueError as error:raise RuntimeError("bound session inventory unconfirmed") from error
        if participant in participants:raise RuntimeError("bound session inventory unconfirmed")
        participants.append(participant)
    if required_participant is not None and required_participant not in participants:
        raise RuntimeError("bound session inventory unconfirmed")
    for participant_id in participants:
        entropy=random_bytes(32)
        if type(entropy) is not bytes or len(entropy)!=32:raise RuntimeError("session rotation entropy unavailable")
        result=execute(
            """UPDATE service.participant_session SET token_digest=decode(:digest,'hex')
               WHERE participant_id=CAST(:participant_id AS uuid)
                 AND EXISTS (SELECT 1 FROM service.app_account_participant m
                   WHERE m.participant_id=service.participant_session.participant_id AND m.account_ref=:account_ref)""",
            {"digest":hashlib.sha256(entropy).hexdigest(),"participant_id":participant_id,"account_ref":account_ref},
            transaction_id=transaction_id,
        )
        if type(result.get("numberOfRecordsUpdated")) is not int or result["numberOfRecordsUpdated"]!=1:
            raise RuntimeError("bound session rotation unconfirmed")
    return len(participants)
