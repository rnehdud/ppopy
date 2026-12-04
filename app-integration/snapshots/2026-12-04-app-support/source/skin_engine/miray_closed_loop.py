"""Encrypted, append-only SYNTHETIC review of the state/action loop.

Not an HTTP handler or an authenticated production repository. The existing
history lifecycle is reused for record-scoped consent, expiry and purge tests.
No real account adapter, KMS permission, scheduled reminder or research policy
is enabled here. A saved recommendation/portfolio edit never confirms use.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import re
from typing import Protocol

from .app_history import AppHistoryStore, _parsed, _ref, _text, _utc
from .app_routine_portfolio import validate_portfolio
from .app_sensitive_retention import plan_sensitive_expiry
from .config_loader import load
from .miray_skin_state import validate_skin_state, home_task_for_skin_state


class ReviewCipher(Protocol):
    def encrypt(self, plaintext: bytes, associated_data: bytes) -> bytes: ...
    def decrypt(self, ciphertext: bytes, associated_data: bytes) -> bytes: ...


def _json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _exact(value: object, keys: set[str]) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("unexpected closed-loop fields")
    return value


def _time(value: str) -> datetime:
    try:
        return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("UTC event time required") from exc


class ClosedLoopContract:
    """Shared event semantics; no database or runtime authority."""

    def _validate(self, kind, p, now, parent, collected):
        if kind == "snapshot":
            keys = {"portfolio_revision", "portfolio", "observation", "source", "usage_instances"}
            lineage = self.config["reentry_snapshot_contract"]
            parent_field = lineage["parent_field"]
            linked = isinstance(p, dict) and parent_field in p
            _exact(p, keys | ({parent_field} if linked else set()))
            if p['source']==load('miray_closed_loop_terminal_promotion_review')['snapshot_source'] and not linked:
                raise ValueError('terminal fresh snapshot requires its original followup parent')
            if type(p["portfolio_revision"]) is not int or p["portfolio_revision"] < 0 or p["source"] not in self.config["snapshot_sources"]:
                raise ValueError("snapshot provenance required")
            validate_portfolio(p["portfolio"]); validate_skin_state(p["observation"])
            if _time(p["observation"]["observed_at"]) > now:
                raise ValueError("future observation")
            ids = {x["id"] for x in p["portfolio"]["products"]}
            _exact(p["usage_instances"], ids)
            for instance in p["usage_instances"].values(): _ref(instance, "usage instance")
            if len(set(p["usage_instances"].values())) != len(ids):
                raise ValueError("usage instances must be distinct")
            if linked:
                _ref(p[parent_field], "previous snapshot")
                previous = parent(p[parent_field], "snapshot")
                if (p["source"] not in lineage["sources"]
                        or p["observation"]["kind"] != "checkin"
                        or _time(p["observation"]["observed_at"]) <= max(
                            _time(previous["observation"]["observed_at"]), collected(p[parent_field]))
                        or any(p[k] != previous[k] for k in lineage["preserved_fields"])):
                    raise ValueError("fresh reentry must preserve its registration and follow its parent")
        elif kind == "decision":
            _exact(p, {"snapshot_ref", "versions", "recommendations", "followup_due_at", "previous_decision_ref"})
            state = parent(p["snapshot_ref"], "snapshot")
            _exact(p["versions"], {"engine", "catalog", "policy"})
            if any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,128}", v) for v in p["versions"].values()):
                raise ValueError("version provenance required")
            actions = p["recommendations"]
            if not isinstance(actions, list) or not 1 <= len(actions) <= self.config["max_recommendations"]:
                raise ValueError("bounded recommendations required")
            seen = set(); ids = {x["id"] for x in state["portfolio"]["products"]}
            for action in actions:
                _exact(action, {"id", "namespace", "action_type", "target_id", "target_frequency_days_per_7", "status"})
                _ref(action["id"], "recommendation")
                if (action["id"] in seen or action["status"] != "proposed"
                        or action["action_type"] not in self.config["recommendation_namespaces"].get(action["namespace"], [])):
                    raise ValueError("invalid proposed recommendation")
                seen.add(action["id"])
                if action["target_id"] is not None and action["target_id"] not in ids:
                    raise ValueError("recommendation target must be in its snapshot")
                frequency = action["target_frequency_days_per_7"]
                if frequency is not None and (type(frequency) is not int or not 0 <= frequency <= 7):
                    raise ValueError("invalid target frequency")
                if action["action_type"] == "REDUCE":
                    current = next((x["frequency"] for x in state["portfolio"]["products"] if x["id"] == action["target_id"]), None)
                    if current not in {str(n) for n in range(8)} or frequency is None or frequency >= int(current):
                        raise ValueError("REDUCE must preserve its lower-frequency meaning")
            if p["followup_due_at"] is not None and _time(p["followup_due_at"]) < now:
                raise ValueError("follow-up due time must not precede decision")
            if p["previous_decision_ref"] is not None:
                parent(p["previous_decision_ref"], "decision")
        elif kind in {"recommendation_response", "actual_use_response"}:
            _exact(p, {"decision_ref", "recommendation_id", "response"})
            decision = parent(p["decision_ref"], "decision")
            self._recommendation(decision, p["recommendation_id"])
            allowed = {"accepted", "declined"} if kind == "recommendation_response" else set(self.config["unconfirmed_use_responses"])
            if p["response"] not in allowed:
                raise ValueError("explicit response state required; not actual use")
        elif kind == "actual_action":
            _exact(p, {"decision_ref", "recommendation_id", "action_type", "before", "after", "effective_from", "confirmation_source"})
            decision = parent(p["decision_ref"], "decision")
            snapshot = parent(decision["snapshot_ref"], "snapshot")
            if p["recommendation_id"] is not None: self._recommendation(decision, p["recommendation_id"])
            if p["confirmation_source"] != "user_explicit" or p["action_type"] not in [*self.config["actual_action_types"],load("miray_closed_loop_state_http_test")["current_use_action_type"]]:
                raise ValueError("a click or portfolio edit is not confirmed actual use")
            if not collected(p["decision_ref"]) <= _time(p["effective_from"]) <= now:
                raise ValueError("invalid actual-action time")
            before, after = p["before"], p["after"]
            for item in [before, after]:
                if item is None: continue
                _exact(item, {"product_id", "frequency", "usage_instance_ref"})
                if not isinstance(item["product_id"], str) or not 1 <= len(item["product_id"]) <= 300 or item["frequency"] not in self.config["frequency_values"]:
                    raise ValueError("invalid actual-use detail")
                _ref(item["usage_instance_ref"], "usage instance")
            if before is not None:
                products = {x["id"]: x for x in snapshot["portfolio"]["products"]}
                old = products.get(before["product_id"])
                if old is None or old["frequency"] != before["frequency"] or snapshot["usage_instances"][before["product_id"]] != before["usage_instance_ref"]:
                    raise ValueError("actual before must match fixed decision snapshot")
            same_product = before is not None and after is not None and before["product_id"] == after["product_id"]
            same_instance = same_product and before["usage_instance_ref"] == after["usage_instance_ref"]
            known_frequencies = {str(n) for n in range(8)}
            known_before = before is not None and before["frequency"] in known_frequencies
            known_after = after is not None and after["frequency"] in known_frequencies
            action = p["action_type"]
            valid = {
                "kept": before is not None and before == after,
                "not_repurchased": before is not None and before == after,
                "frequency_changed": same_instance and known_before and known_after and before["frequency"] != after["frequency"],
                "product_paused": same_instance and known_before and before["frequency"] != "0" and after["frequency"] == "0",
                "product_resumed": same_instance and known_after and before["frequency"] == "0" and after["frequency"] != "0",
                "product_added": before is None and after is not None and after["product_id"] not in snapshot["usage_instances"],
                # A current observation supplies no historical start, change,
                # purchase or recommendation-adherence evidence.
                "current_use_confirmed": before is None and after is not None and known_after and after["frequency"] != "0" and after["product_id"] not in snapshot["usage_instances"] and p["recommendation_id"] is None,
                "product_removed": before is not None and after is None,
                "product_replaced": before is not None and after is not None and not same_product and before["usage_instance_ref"] != after["usage_instance_ref"],
                "repurchased_same": same_product and not same_instance,
            }[action]
            if not valid: raise ValueError("actual action does not match its explicit before/after")
            if p["recommendation_id"] is not None:
                recommended = self._recommendation(decision, p["recommendation_id"])
                if recommended["target_id"] is not None and (before is None or before["product_id"] != recommended["target_id"]):
                    raise ValueError("actual action target differs from related recommendation")
        elif kind == "followup":
            _exact(p, {"decision_ref", "actual_action_refs", "next_snapshot_ref", "other_changes"})
            parent(p["decision_ref"], "decision")
            snapshot = parent(p["next_snapshot_ref"], "snapshot")
            decision = parent(p["decision_ref"], "decision")
            if (p["next_snapshot_ref"] == decision["snapshot_ref"]
                    or _time(snapshot["observation"]["observed_at"]) < collected(p["decision_ref"])):
                raise ValueError("a fresh follow-up snapshot is required")
            refs = p["actual_action_refs"]
            if not isinstance(refs, list) or len(refs) > self.config["max_actual_actions"] or len(set(refs)) != len(refs):
                raise ValueError("invalid actual-action links")
            for ref in refs:
                action = parent(ref, "actual_action")
                if action["decision_ref"] != p["decision_ref"] or collected(ref) > _time(snapshot["observation"]["observed_at"]):
                    raise ValueError("follow-up must follow its own action")
            if p["other_changes"] not in self.config["other_change_states"]:
                raise ValueError("explicit other-change state required")

    @staticmethod
    def _recommendation(decision, ref):
        _ref(ref, "recommendation")
        matches = [a for a in decision["recommendations"] if a["id"] == ref]
        if len(matches) != 1: raise ValueError("recommendation must belong to decision")
        return matches[0]


class SyntheticClosedLoopStore(AppHistoryStore, ClosedLoopContract):
    """Local contract proof only; explicit synthetic scope is mandatory."""

    def __init__(self, path, *, deployment_context: str, cipher: ReviewCipher):
        config = load("miray_closed_loop")
        if deployment_context != "synthetic_test" or any(config["flags"].values()):
            raise PermissionError("closed-loop runtime is not approved")
        super().__init__(path)
        self.cipher = cipher
        self.config = config

    def _connect(self):
        conn = super()._connect()
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def initialize(self):
        super().initialize()
        with closing(self._connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS closed_loop_payload(
                record_ref TEXT PRIMARY KEY REFERENCES history_record(record_ref) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                decision_ref TEXT,
                ciphertext BLOB NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS closed_loop_episode ON closed_loop_payload(decision_ref,kind)")

    def _consent(self, conn, account, consent, now):
        _ref(account, "account"); _ref(consent, "consent")
        row = conn.execute("SELECT * FROM history_consent WHERE account_ref=? AND consent_ref=?",
                           (account, consent)).fetchone()
        if row is None or row["status"] != "ACTIVE" or _parsed(row["granted_at"]) > now:
            raise PermissionError("current record-scoped consent required")
        return row

    def _read(self, conn, ref, account, consent, now, kind=None):
        _ref(ref, "record")
        row = conn.execute("""SELECT r.*,p.kind,p.decision_ref,p.ciphertext FROM history_record r
            JOIN closed_loop_payload p USING(record_ref)
            WHERE r.record_ref=? AND r.account_ref=? AND r.consent_ref=?""", (ref, account, consent)).fetchone()
        if (row is None or (kind is not None and row["kind"] != kind)
                or _parsed(row["first_collected_at"]) > now
                or (row["delete_after"] is not None and _parsed(row["delete_after"]) <= now)):
            raise PermissionError("live same-account same-consent record required")
        aad = _json([ref, account, consent, row["kind"], row["first_collected_at"], row["decision_ref"]])
        value = json.loads(self.cipher.decrypt(bytes(row["ciphertext"]), aad))
        _exact(value, {"schema_version", "payload"})
        if value["schema_version"] != self.config["version"]:
            raise ValueError("unsupported closed-loop schema")
        return {"ref": ref, "kind": row["kind"], "collected_at": row["first_collected_at"],
                "delete_after": row["delete_after"], "payload": value["payload"]}

    def append(self, *, account_ref, consent_ref, event_ref, kind, payload, now,
               existing_expires_at=None):
        """Atomic idempotent append. Never updates an observation or old decision."""
        now = _utc(now); _ref(event_ref, "event")
        if kind not in self.config["categories"]:
            raise ValueError("unsupported closed-loop event")
        # Defensive ownership: neither caller mutation nor arbitrary extra fields survive.
        payload = json.loads(_json(payload))
        if len(_json(payload)) > self.config["max_payload_bytes"]:
            raise ValueError("closed-loop payload too large")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                consent = self._consent(conn, account_ref, consent_ref, now)
                prior = conn.execute("SELECT 1 FROM history_record WHERE record_ref=?", (event_ref,)).fetchone()
                if prior:
                    old = self._read(conn, event_ref, account_ref, consent_ref, now, kind)
                    if old["payload"] != payload:
                        raise ValueError("event identity cannot overwrite history")
                    conn.commit()
                    return event_ref
                parents = []

                def parent(ref, expected):
                    record = self._read(conn, ref, account_ref, consent_ref, now, expected)
                    parents.append(record)
                    return record["payload"]

                def collected(ref):
                    return _parsed(next(item["collected_at"] for item in parents if item["ref"] == ref))

                self._validate(kind, payload, now, parent, collected)
                deadlines = [_parsed(item["delete_after"]) for item in parents if item["delete_after"]]
                if existing_expires_at is not None:
                    deadlines.append(_utc(existing_expires_at))
                category = self.config["categories"][kind]
                expiry = plan_sensitive_expiry(category=category, first_collected_at=now,
                    consent_policy=consent["policy"], consent_granted_at=_parsed(consent["granted_at"]),
                    existing_expires_at=min(deadlines) if deadlines else None)
                if expiry is not None and expiry <= now:
                    raise PermissionError("expired derivatives cannot be recollected")
                episode_ref = event_ref if kind == "decision" else payload.get("decision_ref")
                if episode_ref is not None:
                    count = conn.execute("SELECT COUNT(*) FROM closed_loop_payload WHERE decision_ref=?", (episode_ref,)).fetchone()[0]
                    if count >= self.config["max_episode_events"]:
                        raise ValueError("episode event limit reached")
                aad = _json([event_ref, account_ref, consent_ref, kind, _text(now), episode_ref])
                ciphertext = self.cipher.encrypt(_json({"schema_version": self.config["version"], "payload": payload}), aad)
                if not isinstance(ciphertext, bytes) or not ciphertext:
                    raise ValueError("encrypted payload required")
                conn.execute("INSERT INTO history_record VALUES(?,?,?,?,?,?,?)",
                    (event_ref, account_ref, consent_ref, category, _text(now),
                     _text(expiry) if expiry else None, "PENDING_DELETE" if expiry else "ACTIVE"))
                conn.execute("INSERT INTO closed_loop_payload VALUES(?,?,?,?)", (event_ref, kind, episode_ref, ciphertext))
                conn.commit()
                return event_ref
            except Exception:
                conn.rollback()
                raise

    def read_event(self, *, account_ref, consent_ref, event_ref, now):
        now = _utc(now)
        with closing(self._connect()) as conn:
            self._consent(conn, account_ref, consent_ref, now)
            return self._read(conn, event_ref, account_ref, consent_ref, now)

    def episode(self, *, account_ref, consent_ref, decision_ref, now):
        """Bounded local query. No follow-up means no manufactured outcome."""
        now = _utc(now)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            self._consent(conn, account_ref, consent_ref, now)
            decision = self._read(conn, decision_ref, account_ref, consent_ref, now, "decision")
            state = self._read(conn, decision["payload"]["snapshot_ref"], account_ref, consent_ref, now, "snapshot")
            rows = conn.execute("""SELECT r.record_ref FROM history_record r JOIN closed_loop_payload p USING(record_ref)
                WHERE account_ref=? AND consent_ref=? AND p.decision_ref=? AND p.kind IN ('actual_action','followup','recommendation_response','actual_use_response')
                AND first_collected_at<=? AND (delete_after IS NULL OR delete_after>?) ORDER BY first_collected_at,record_ref LIMIT ?""",
                (account_ref, consent_ref, decision_ref, _text(now), _text(now), self.config["max_episode_events"] + 1)).fetchall()
            if len(rows) > self.config["max_episode_events"]: raise ValueError("episode query overflow")
            events = [self._read(conn, r[0], account_ref, consent_ref, now) for r in rows]
            events = [e for e in events if e["payload"]["decision_ref"] == decision_ref]
            actions = [e for e in events if e["kind"] == "actual_action"]
            followups = [e for e in events if e["kind"] == "followup"]
            next_state = self._read(conn, followups[-1]["payload"]["next_snapshot_ref"], account_ref, consent_ref, now, "snapshot") if followups else None
            return project_episode(decision, state, events, next_state)

    def decision_context(self, *, account_ref, consent_ref, now, limit=None, synthetic_context_enabled=False):
        if not synthetic_context_enabled:
            return {"enabled":False, "episodes":[]}
        limit = self.config["default_context_episodes"] if limit is None else limit
        if type(limit) is not int or not 1 <= limit <= self.config["max_context_episodes"]:
            raise ValueError("bounded episode context required")
        now = _utc(now)
        with closing(self._connect()) as conn:
            self._consent(conn, account_ref, consent_ref, now)
            rows = conn.execute("""SELECT r.record_ref FROM history_record r JOIN closed_loop_payload p USING(record_ref)
                WHERE account_ref=? AND consent_ref=? AND p.kind='decision' AND first_collected_at<=?
                AND (delete_after IS NULL OR delete_after>?) ORDER BY first_collected_at DESC,record_ref DESC LIMIT ?""",
                (account_ref, consent_ref, _text(now), _text(now), limit)).fetchall()
        episodes = [self.episode(account_ref=account_ref,consent_ref=consent_ref,decision_ref=r[0],now=now) for r in rows]
        result = {"enabled":True, "evaluation_scope":"synthetic_only", "episodes":episodes}
        if len(_json(result)) > self.config["max_context_bytes"]: raise ValueError("decision context size limit exceeded")
        return result

    def loop_completion(self, *, account_ref, consent_ref, next_decision_ref, now):
        """Structural completion only; no claim of efficacy or causal learning."""
        next_decision = self.read_event(account_ref=account_ref, consent_ref=consent_ref,
                                       event_ref=next_decision_ref, now=now)
        if next_decision["kind"] != "decision": raise ValueError("next decision required")
        previous = next_decision["payload"]["previous_decision_ref"]
        if previous is None: return False
        episode = self.episode(account_ref=account_ref,consent_ref=consent_ref,decision_ref=previous,now=now)
        if not episode["followups"] or not episode["outcome"]["actual_action_refs"]: return False
        return (next_decision["payload"]["snapshot_ref"] == episode["next_state"]["ref"]
                and _time(next_decision["collected_at"]) >= _time(episode["followups"][-1]["collected_at"]))


def pending_actual_use_recommendations(episode: dict) -> list[dict]:
    """One explicit answer per product/namespace in this fixed decision episode.

    Several proposals for one registered physical product do not require several
    reports of the same use. Unknown/refusal also closes that question without
    confirming use. Purchase responses cannot answer routine-use questions.
    """
    if episode['followups'] or episode['next_state'] is not None:
        return []
    policy = load('miray_closed_loop')
    recommendations = episode['decision']['payload']['recommendations']
    answered = {a['payload']['recommendation_id'] for a in episode['actual_actions']}
    answered.update(a['payload']['recommendation_id'] for a in episode.get('use_responses', [])
                    if a['payload']['response'] in policy['unconfirmed_use_responses'])
    groups = {(r['namespace'], r['target_id']) for r in recommendations if r['id'] in answered}
    pending = []
    for r in recommendations:
        group = (r['namespace'], r['target_id'])
        if (r['target_id'] is None or group in groups
                or r['action_type'] not in policy['followup_questions']['actual_use_decisions'].get(r['namespace'], [])):
            continue
        groups.add(group)
        pending.append(r)
    return pending


def followup_question_plan(episode: dict, *, include_optional_context: bool = False) -> list[str]:
    """Missing context for this episode only; never re-open a saved followup.

    Prior safety and the proposal's type do not prove today's current state.
    A later decision starts a separate episode with independent fresh answers.
    """
    if episode['followups'] or episode['next_state'] is not None:
        return []
    policy = load("miray_closed_loop")["followup_questions"]
    questions = list(policy["core"])
    if pending_actual_use_recommendations(episode): questions.append("actual_use")
    if include_optional_context is True: questions.extend(policy["optional_context"])
    return questions


def followup_home_task(episode: dict, *, now: datetime) -> dict | None:
    state = episode["next_state"] or episode["state"]
    safety = home_task_for_skin_state(state["payload"]["observation"])
    if safety is not None and safety["kind"] == "safety": return safety
    due = episode["decision"]["payload"]["followup_due_at"]
    if not episode["unresolved"] or due is None or _time(due) > _utc(now): return None
    return {"id":"followup:"+episode["decision"]["ref"], "kind":"checkin",
            "title":"지난 변경 후 현재 상태를 확인해요", "route":"home"}


def project_episode(decision: dict, state: dict, events: list[dict], next_state: dict | None) -> dict:
    """Neutral structural projection shared by local storage adapters."""
    actions = [e for e in events if e["kind"] == "actual_action"]
    followups = [e for e in events if e["kind"] == "followup"]
    outcome = None
    if next_state:
        follow = followups[-1]["payload"]
        confirmed = [a for a in actions if a["ref"] in follow["actual_action_refs"]]
        confounders = []
        if any(a['payload']['action_type']=='current_use_confirmed' for a in confirmed):
            confounders.append("use_start_unknown")
        if not confirmed: confounders.append("adherence_uncertain")
        if len(confirmed) > 1 or follow["other_changes"] == "reported": confounders.append("concurrent_product_or_routine_change")
        if follow["other_changes"] in {"unknown", "user_refused", "not_asked"}: confounders.append("other_changes_unknown")
        expected = {x["id"]:(x["frequency"],state["payload"]["usage_instances"][x["id"]]) for x in state["payload"]["portfolio"]["products"]}
        for action in confirmed:
            before, after = action["payload"]["before"], action["payload"]["after"]
            if before is not None: expected.pop(before["product_id"], None)
            if after is not None: expected[after["product_id"]] = (after["frequency"],after["usage_instance_ref"])
        observed = {x["id"]:(x["frequency"],next_state["payload"]["usage_instances"][x["id"]]) for x in next_state["payload"]["portfolio"]["products"]}
        if expected != observed: confounders.append("unexplained_portfolio_change")
        if state["payload"]["portfolio"]["periods"] != next_state["payload"]["portfolio"]["periods"]:
            confounders.append("routine_schedule_changed")
        outcome = {"previous_state_snapshot_ref":state["ref"], "next_state_snapshot_ref":next_state["ref"],
            "actual_action_refs":[a["ref"] for a in confirmed],
            "self_reported_recent_change":next_state["payload"]["observation"]["recent_change"],
            "other_changes_state":follow["other_changes"],
            "temporal_association":"present" if confirmed and "use_start_unknown" not in confounders else "uncertain",
            "confounders":confounders, "attribution_confidence":"not_assessed",
            "automatic_improvement_judgment":False}
    return {"decision":decision, "state":state, "actual_actions":actions,
            "responses":[e for e in events if e["kind"] == "recommendation_response"],
            "use_responses":[e for e in events if e["kind"] == "actual_use_response"],
            "followups":followups, "next_state":next_state, "outcome":outcome,
            "unresolved":not bool(followups)}
