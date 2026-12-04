"""Account-bound, encrypted PostgreSQL loop composition for local review only.

No HTTP handler, KMS adapter, runtime import, role grants or actual member
collection. Synthetic review identities and an injected local cipher are
mandatory. Operational encryption/read authority needs a separate review.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json

from .app_account_access import _require_server_sensitive_consent_context
from .app_account_postgres import _rows
from .app_history_lock import lock_active_history_participant
from .app_participant_context import require_server_participant_context
from .app_sensitive_retention import plan_sensitive_expiry
from .app_history import _ref, _utc, _text
from .config_loader import load
from .miray_closed_loop import ClosedLoopContract, _json, _exact, _time, project_episode


def _db_time(value):
    """PostgreSQL timestamptz renders in its session zone; wire input stays UTC."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None: raise ValueError("timezone-aware database timestamp required")
    return parsed.astimezone(timezone.utc)


class ReviewPostgresClosedLoopStore(ClosedLoopContract):
    def __init__(self, execute, begin, commit, rollback, *, accounts, cipher,
                 deployment_context, history_notice_version, notice_authorized):
        self.config = load("miray_closed_loop")
        if deployment_context != "synthetic_test" or any(self.config["flags"].values()):
            raise PermissionError("local synthetic PostgreSQL review only")
        if history_notice_version != load("app_history_consent")["notice"]["version"]:
            raise ValueError("exact separate history notice required")
        self.execute = execute; self.begin = begin; self.commit = commit; self.rollback = rollback
        self.accounts = accounts; self.cipher = cipher
        self.notice_version = history_notice_version; self.notice_authorized = notice_authorized

    def _require_review_authority(self):
        """Stop local sensitive work when its trusted review conditions end.

        This complements the locked account/session checks; it grants no
        operating read or crypto authority. Recheck around blocking boundaries.
        """
        try:
            authorized = self.notice_authorized() is True
        except Exception:
            authorized = False
        if (not authorized
                or self.notice_version != load("app_history_consent")["notice"]["version"]
                or any(load("miray_closed_loop")["flags"].values())):
            raise PermissionError("loop review authority ended before sensitive work")

    def _decrypt_for_review(self, ciphertext, aad):
        self._require_review_authority()
        plaintext = self.cipher.decrypt(ciphertext, aad)
        self._require_review_authority()
        return plaintext

    def _encrypt_for_review(self, plaintext, aad):
        self._require_review_authority()
        ciphertext = self.cipher.encrypt(plaintext, aad)
        self._require_review_authority()
        return ciphertext

    def _authority(self, participant, sensitive_consent, tx):
        session = require_server_participant_context(participant)
        _require_server_sensitive_consent_context(sensitive_consent).require_participant(session.participant_id)
        self._require_review_authority()
        account = self.accounts.account_for_participant(participant_id=session.participant_id)
        lock_active_history_participant(self.execute, account_ref=account,
            participant_id=session.participant_id, transaction_id=tx)
        # Serialize against the existing grant/withdrawal/account-end lifecycle.
        self.execute("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))",
            {"lock_key": "app-history-end:"+account}, transaction_id=tx)
        rows = _rows(self.execute("""SELECT c.consent_ref,c.policy,c.granted_at,
                p.accepted_notice_versions,p.age_gate,clock_timestamp() AS collected_at
            FROM service.app_history_consent c
            JOIN service.app_account_participant m USING(account_ref)
            JOIN service.participant_session p USING(participant_id)
            WHERE c.account_ref=:account_ref AND p.participant_id=CAST(:participant_id AS uuid)
              AND c.status='ACTIVE' AND c.notice_version=:notice_version
              AND c.granted_at<=clock_timestamp() AND p.expires_at>clock_timestamp()
            FOR UPDATE OF c""",
            {"account_ref": account, "participant_id": session.participant_id,
             "notice_version": self.notice_version}, transaction_id=tx, formatted=True))
        privacy = load("beta_privacy")
        if len(rows) != 1:
            raise PermissionError("current account-bound history consent required")
        row = rows[0]; accepted = row.get("accepted_notice_versions")
        if (row["policy"] != load("app_sensitive_retention")["launch_policy"]
                or row["age_gate"] != privacy["age_gate"]["allowed_value"]
                or not isinstance(accepted, dict)
                or any(accepted.get(key) != privacy["notices"][key]["version"]
                       for key in ("service_terms","general_personal_information","sensitive_information"))
                or self.notice_authorized() is not True):
            raise PermissionError("current separate sensitive and history notices required")
        self._require_review_authority()
        return account, row["consent_ref"], row["policy"], _db_time(row["granted_at"]), _db_time(row["collected_at"]), set()

    def _live(self, authority, tx, participant_id):
        # Clock/session expiry or trusted authorization may change while waiting
        # on parents or doing crypto. Check again before commit/return.
        account, consent, *_ = authority
        rows = _rows(self.execute("""SELECT EXISTS (
            SELECT 1 FROM service.app_history_consent c
            JOIN service.app_account_participant m USING(account_ref)
            JOIN service.participant_session p USING(participant_id)
            WHERE c.account_ref=:account_ref AND c.consent_ref=:consent_ref
              AND c.status='ACTIVE' AND c.notice_version=:notice_version
              AND p.participant_id=CAST(:participant_id AS uuid)
              AND p.expires_at>clock_timestamp()) AND NOT EXISTS (
                SELECT 1 FROM care_sensitive.app_history_record r
                WHERE r.record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb)))
                  AND (r.first_collected_at>clock_timestamp()
                    OR (r.delete_after IS NOT NULL AND r.delete_after<=clock_timestamp())))
              AND (SELECT count(*) FROM care_sensitive.app_history_record
                WHERE record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb))))=:ref_count AS live""",
            {"account_ref":account,"consent_ref":consent,"notice_version":self.notice_version,
             "participant_id":participant_id,"refs":json.dumps(sorted(authority[5])),
             "ref_count":len(authority[5])}, transaction_id=tx, formatted=True))
        self._require_review_authority()
        if len(rows) != 1 or rows[0].get("live") is not True:
            raise PermissionError("loop authority ended before completion")

    @staticmethod
    def _aad(ref, account, consent, kind, collected_at, decision_ref):
        return _json([ref,account,consent,kind,_text(collected_at),decision_ref])

    def _read(self, ref, expected, authority, tx, cache):
        _ref(ref, "event")
        self._require_review_authority()
        account, consent, _, _, now, touched = authority
        if ref in cache:
            event = cache[ref]
            if event is None: raise ValueError("cyclic loop parent")
            if expected is not None and event["kind"] != expected: raise ValueError("unexpected parent kind")
            return event
        if len(cache) >= self.config["max_episode_events"]:
            raise ValueError("bounded loop parent query required")
        cache[ref] = None
        rows = _rows(self.execute("""SELECT r.record_ref,r.category,r.first_collected_at,r.delete_after,
                    encode(r.payload_ciphertext,'hex') AS ciphertext,r.encryption_key_ref,e.kind,e.decision_ref
            FROM care_sensitive.app_history_record r
            JOIN care_sensitive.app_closed_loop_event e USING(record_ref)
            WHERE r.record_ref=:event_ref AND r.account_ref=:account_ref AND r.consent_ref=:consent_ref
              AND r.first_collected_at<=CAST(:now AS timestamptz)
              AND (r.delete_after IS NULL OR r.delete_after>CAST(:now AS timestamptz))
            FOR SHARE OF r,e""",
            {"event_ref":ref,"account_ref":account,"consent_ref":consent,"now":_text(now)},
            transaction_id=tx, formatted=True))
        if len(rows) != 1:
            raise PermissionError("live same-account same-consent loop event required")
        row = rows[0]; kind = row["kind"]
        touched.add(ref)
        if (kind not in self.config["categories"] or (expected is not None and kind != expected)
                or row["category"] != self.config["categories"][kind]
                or row["encryption_key_ref"] != "synthetic:local-review-aead-v1"):
            raise ValueError("invalid review loop metadata")
        collected = _db_time(row["first_collected_at"])
        ciphertext = bytes.fromhex(row["ciphertext"])
        if not 0 < len(ciphertext) <= self.config["max_ciphertext_bytes"]:
            raise ValueError("loop ciphertext size exceeded")
        plaintext = self._decrypt_for_review(ciphertext,
            self._aad(ref,account,consent,kind,collected,row["decision_ref"]))
        if len(plaintext) > self.config["max_envelope_bytes"]:
            raise ValueError("loop plaintext size exceeded")
        value = _exact(json.loads(plaintext), {"schema_version","payload"})
        if value["schema_version"] != self.config["version"]:
            raise ValueError("unsupported loop schema")
        event = {"ref":ref,"kind":kind,"collected_at":_text(collected),
                 "delete_after":_text(_db_time(row["delete_after"])) if row["delete_after"] else None,
                 "payload":value["payload"]}
        linked = {}
        def parent(parent_ref, parent_kind):
            found = self._read(parent_ref, parent_kind, authority, tx, cache)
            linked[parent_ref] = found
            if _time(found["collected_at"]) > collected:
                raise ValueError("parent follows child")
            if found["delete_after"] and (event["delete_after"] is None
                    or _time(event["delete_after"]) > _time(found["delete_after"])):
                raise ValueError("child extends parent expiry")
            return found["payload"]
        # Validate against collection time, not today's time. No old observation
        # or proposed action is changed on read.
        self._validate(kind, value["payload"], collected, parent,
                       lambda parent_ref:_time(linked[parent_ref]["collected_at"]))
        expected_decision = ref if kind == "decision" else value["payload"].get("decision_ref")
        if row["decision_ref"] != expected_decision:
            raise ValueError("episode metadata differs from authenticated payload")
        links = _rows(self.execute("""SELECT parent_ref,parent_kind
            FROM care_sensitive.app_closed_loop_parent WHERE child_ref=:event_ref""",
            {"event_ref":ref}, transaction_id=tx, formatted=True))
        if {(r["parent_ref"],r["parent_kind"]) for r in links} != {(r,p["kind"]) for r,p in linked.items()}:
            raise ValueError("loop parent links incomplete")
        if kind=='snapshot' and event['payload']['source']==load('miray_closed_loop_terminal_promotion_review')['snapshot_source']:
            # Only this exact source can extend a terminal original. Recheck
            # its encrypted complete input, operation binding and all deadlines.
            from .miray_closed_loop_terminal_promotion_review import read_promoted_snapshot
            read_promoted_snapshot(self,authority,tx,event)
        self._require_review_authority()
        cache[ref] = event
        return event

    def _transaction(self, participant, sensitive_consent, work):
        # Per-call authority stays local and never retains a participant
        # capability. The injected executor must isolate concurrent transactions.
        participant_id = require_server_participant_context(participant).participant_id
        if any(load("miray_closed_loop")["flags"].values()):
            raise PermissionError("local synthetic review only")
        tx = self.begin()
        try:
            authority = self._authority(participant, sensitive_consent, tx)
            value = work(authority, tx)
            self._live(authority, tx, participant_id)
            self.commit(tx)
            return value
        except Exception:
            self.rollback(tx)
            raise

    def append(self, *, participant, sensitive_consent, event_ref, kind, payload,
               existing_expires_at=None):
        """Internal reviewed composition only. No client account/consent/time."""
        _ref(event_ref,"event")
        if kind not in self.config["categories"]: raise ValueError("unsupported loop event")
        payload = json.loads(_json(payload))
        if len(_json(payload)) > self.config["max_payload_bytes"]: raise ValueError("loop payload too large")
        return self._transaction(participant,sensitive_consent,
            lambda authority,tx:self._append(authority,tx,event_ref,kind,payload,existing_expires_at))

    def _append(self, authority, tx, event_ref, kind, payload, existing_expires_at=None):
        """Internal composition in one already-authorized transaction."""
        self._require_review_authority()
        def insert(sql,params,tx):
            self._require_review_authority()
            ack=self.execute(sql,params,transaction_id=tx).get("numberOfRecordsUpdated")
            if type(ack) is not int or ack != 1:
                raise RuntimeError("loop insert acknowledgement missing")
        account, consent, policy, granted, now, touched = authority
        # An existing global identity is not an upsert or an expiry reset.
        prior = _rows(self.execute("SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:event_ref",
            {"event_ref":event_ref},transaction_id=tx,formatted=True))
        if prior:
            event = self._read(event_ref,kind,authority,tx,{})
            if event["payload"] != payload: raise ValueError("event identity cannot overwrite history")
            return {"saved":True,"event_ref":event_ref,"replayed":True}
        cache = {}; parents = {}
        def parent(ref, expected):
            event = self._read(ref,expected,authority,tx,cache); parents[ref] = event
            return event["payload"]
        self._validate(kind,payload,now,parent,lambda ref:_time(parents[ref]["collected_at"]))
        deadlines = [_time(item["delete_after"]) for item in parents.values() if item["delete_after"]]
        if existing_expires_at is not None: deadlines.append(_utc(existing_expires_at))
        expiry = plan_sensitive_expiry(category=self.config["categories"][kind], first_collected_at=now,
            consent_policy=policy,consent_granted_at=granted,existing_expires_at=min(deadlines) if deadlines else None)
        if expiry is not None and expiry <= now: raise PermissionError("expired loop cannot be recollected")
        decision_ref = event_ref if kind == "decision" else payload.get("decision_ref")
        if decision_ref is not None:
            count = _rows(self.execute("SELECT count(*) AS count FROM care_sensitive.app_closed_loop_event WHERE decision_ref=:decision_ref",
                {"decision_ref":decision_ref},transaction_id=tx,formatted=True))
            if int(count[0]["count"]) >= self.config["max_episode_events"]: raise ValueError("loop event limit exceeded")
        encrypted = self._encrypt_for_review(_json({"schema_version":self.config["version"],"payload":payload}),
            self._aad(event_ref,account,consent,kind,now,decision_ref))
        if not isinstance(encrypted,bytes) or not 0 < len(encrypted) <= self.config["max_ciphertext_bytes"]:
            raise ValueError("bounded encrypted loop required")
        insert("""INSERT INTO care_sensitive.app_history_record(
            record_ref,account_ref,consent_ref,category,payload_ciphertext,encryption_key_ref,
            first_collected_at,delete_after,state)
            VALUES(:event_ref,:account_ref,:consent_ref,:category,decode(:ciphertext,'hex'),
                :key_ref,:now,:expiry,:state)""",
            {"event_ref":event_ref,"account_ref":account,"consent_ref":consent,
             "category":self.config["categories"][kind],"ciphertext":encrypted.hex(),"now":_text(now),
             "key_ref":"synthetic:local-review-aead-v1",
             "expiry":_text(expiry) if expiry else None,"state":"PENDING_DELETE" if expiry else "ACTIVE"},tx)
        insert("""INSERT INTO care_sensitive.app_closed_loop_event(record_ref,kind,decision_ref)
            VALUES(:event_ref,:kind,:decision_ref)""",
            {"event_ref":event_ref,"kind":kind,"decision_ref":decision_ref},tx)
        for ref,event in parents.items():
            insert("""INSERT INTO care_sensitive.app_closed_loop_parent(child_ref,parent_ref,parent_kind)
                VALUES(:child_ref,:parent_ref,:parent_kind)""",
                {"child_ref":event_ref,"parent_ref":ref,"parent_kind":event["kind"]},tx)
        touched.add(event_ref)
        return {"saved":True,"event_ref":event_ref,"replayed":False}


    def read_event(self, *, participant, sensitive_consent, event_ref):
        return self._transaction(participant,sensitive_consent,
            lambda authority,tx:self._read(event_ref,None,authority,tx,{}))

    def read_event_if_present(self, *, participant, sensitive_consent, event_ref):
        """Internal retry preflight: absence never bypasses current authority."""
        _ref(event_ref,"event")
        def work(authority,tx):
            rows = _rows(self.execute("SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:event_ref",
                {"event_ref":event_ref},transaction_id=tx,formatted=True))
            return self._read(event_ref,None,authority,tx,{}) if rows else None
        return self._transaction(participant,sensitive_consent,work)

    def episode(self, *, participant, sensitive_consent, decision_ref):
        return self._transaction(participant,sensitive_consent,
            lambda authority,tx:self._episode(authority,tx,decision_ref))

    def _episode(self, authority, tx, decision_ref):
        account, consent, _, _, now, _ = authority; cache = {}
        decision = self._read(decision_ref,"decision",authority,tx,cache)
        state = self._read(decision["payload"]["snapshot_ref"],"snapshot",authority,tx,cache)
        rows = _rows(self.execute("""SELECT r.record_ref FROM care_sensitive.app_history_record r
            JOIN care_sensitive.app_closed_loop_event e USING(record_ref)
            WHERE r.account_ref=:account_ref AND r.consent_ref=:consent_ref AND e.decision_ref=:decision_ref
                AND e.kind IN ('actual_action','followup','recommendation_response','actual_use_response')
                AND r.first_collected_at<=CAST(:now AS timestamptz)
                AND (r.delete_after IS NULL OR r.delete_after>CAST(:now AS timestamptz))
            ORDER BY r.first_collected_at,r.record_ref LIMIT :limit""",
            {"account_ref":account,"consent_ref":consent,"decision_ref":decision_ref,
             "now":_text(now),"limit":self.config["max_episode_events"]+1},transaction_id=tx,formatted=True))
        if len(rows) > self.config["max_episode_events"]: raise ValueError("loop query overflow")
        events = [self._read(row["record_ref"],None,authority,tx,cache) for row in rows]
        followups = [event for event in events if event["kind"] == "followup"]
        next_state = self._read(followups[-1]["payload"]["next_snapshot_ref"],"snapshot",authority,tx,cache) if followups else None
        result = project_episode(decision,state,events,next_state)
        if len(_json(result)) > self.config["max_context_bytes"]: raise ValueError("loop response size exceeded")
        return result
