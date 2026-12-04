"""A scoped adapter over the existing compiled KB and its concrete action map."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from ..config_loader import load
from ..kb_preview.app_bridge import digest
from ..kb_preview.behavior_guidance_v1 import policy as action_policy
from ..kb_preview.engine import scoped_request

CONFIG = load("dev_cleansing_afa")
ROUTINE_CONFIG = load("dev_routine_afa")
TOPICS = {
    "cleansing": {**CONFIG, "role": "cleanser", "label": "세안 방법"},
    **{name: {**spec, "version": ROUTINE_CONFIG["version"]}
       for name, spec in ROUTINE_CONFIG["topics"].items()},
}
WITHHELD = "제품별 용법과 다른 회차의 루틴"
STATUS_TEXT = {
    "safety": "현재 불편감이나 개별 지시를 먼저 확인해 주세요.",
    "catalog": "현재 제품 자료에서 이 회차가 이 점검에 맞는 제품인지 확인하기 어려워요.",
    "scope": "확인된 얼굴 루틴 회차를 선택해 주세요.",
    "conflict": "이번 사용 회차에 대해 서로 다른 정보가 있어요. 앞서 입력한 내용을 확인해 주세요.",
    "budget": "이번 점검의 질문을 모두 사용했어요.",
    "user_stop": "요청하신 대로 질문을 마쳤어요.",
    "no_candidates": "확인한 내용만으로는 사용 방법을 정하기 어려워요.",
    "policy_stop": "지금 더 확인할 수 있는 내용이 없어요.",
}


def observation(value, revision, *, at=None):
    state = value if value in CONFIG["nonanswers"] or value == "stale" else "known"
    return {"value": value if state == "known" else None, "state": state, "source": "user_report",
            "revision": revision, "observed_at": at, "reference": f"routine@{revision}"}


class RoutineDecision:
    def __init__(self, bridge, topic="cleansing", *, member_candidate=False):
        self.topic = topic
        self.config = TOPICS[topic]
        self.card = self.config["card"]
        self.role = self.config["role"]
        self.guard = self.config["questions"]["context"]["field"]
        self.engine = bridge.engine.legacy
        self.rules = [r for r in action_policy()["actions"] if r["card"] == self.card]
        if topic == "sun_reapply":
            keep = next(r for r in self.rules if r["status"] == "aligned")
            changes = [r for r in self.rules if r["status"] == "difference"]
            self.rules = list(changes)
            for change in changes:
                exposure = {f: values for f, values in change["when"].items() if f != "sun.reapplication"}
                self.rules.append({**keep, "when": {**keep["when"], **exposure}})
        self.questions = {}
        for key, entry in self.config["questions"].items():
            if "choices" in entry:
                text, choices = entry["text"], entry["choices"]
            else:
                text, choices = bridge.app_policy["fields"][entry["field"]]
            if key != "context" and not self.engine.variables[entry["field"]]["consumer_question_allowed"]:
                raise ValueError("KB does not allow this question")
            if "values" in entry:
                choices = {value: choices[value] for value in entry["values"]}
            self.questions[key] = dict(id=key, field=entry["field"], text=text, reason=entry["reason"],
                                       choices={**choices, **CONFIG["nonanswers"]}, cost=CONFIG["cost"])
        if CONFIG["production_enabled"] is not False:
            raise ValueError("Development policy required")
        files = [Path(__file__), Path(__file__).with_name("policy.py"), Path(__file__).with_name("store.py")]
        if member_candidate:
            files = [Path(__file__), Path(__file__).with_name("whole.py"), Path(__file__).with_name("contrast.py")]
        self.versions = {"goal": self.config.get("goal", topic), "kb": self.engine.sha, "registry": digest(self.questions),
                         "policy": self.config["version"], "engine": bridge.implementation_fingerprint(),
                         "contract": digest([CONFIG, self.config, self.rules, [sha256(p.read_bytes()).hexdigest() for p in files]])}

    def inspect(self, state):
        facts = dict(state["facts"])
        # Recompute the B-M01 use fact on each correction, following AppBridge's
        # confirmed moisturizer + persistent dryness + after-drying contract.
        routine = facts.get("method.current_routine", {})
        use_confirmed = routine.get("state") == "known" and routine.get("value") == "moisturizing_function_used"
        if self.card == "B-M01" and use_confirmed:
            dryness = facts.get("skin.dryness", {})
            timing = facts.get("moisturizing.after_wash_delay", {})
            if (dryness.get("state"), dryness.get("value"), timing.get("state"), timing.get("value")) == (
                    "known", "persistent", "known", "until_completely_dry"):
                facts["method.current_routine"] = {**routine, "value": "moisturizing_needed",
                                                   "reference": dryness["reference"] + "+" + routine["reference"]}
        hold = state.get("hold")
        guard = facts.get(self.guard, {})
        exceptions = {
            "moisturizer": {"moisturizing.comfort": ("persistent_stinging", "persistent_pain"),
                            "product.instructions": ("apply_to_dry_skin",) if self.card == "B-M01" else ()},
            "sunscreen": {"skin.eye_stinging": ("recurrent", "severe_persistent")},
        }
        for field, values in exceptions.get(self.role, {}).items():
            evidence = facts.get(field, {})
            if evidence.get("state") == "conflicting":
                hold = "conflict"
            elif evidence.get("state") == "known" and evidence.get("value") in values:
                hold = "safety"
        if guard.get("state") == "known" and guard.get("value") == "exception":
            hold = "safety"
        # The engine understands only its own observation vocabulary. Never promote
        # skipped/stale facts, implicit service defaults, or hypotheses to known values.
        request_facts = {k: v for k, v in facts.items() if k != self.guard and
                         v["state"] in {"known", "conflicting", "declined", "not_applicable", "unknown"}}
        result = self.engine.evaluate(scoped_request(request_facts, [self.card], state["target"], "face"))
        row = result["results"][0]
        if row["comparison_status"] in {"exception", "conflicting", "not_applicable"}:
            hold = {"exception": "safety", "conflicting": "conflict", "not_applicable": "scope"}[row["comparison_status"]]
        known = {k: v["value"] for k, v in request_facts.items()
                 if v["state"] == "known" and v["source"] not in ("service_default", "literature")}
        possible, matched = [], []
        for rule in self.rules:
            conditions = rule["when"]
            if self.card == "B-M01" and use_confirmed and conditions.get("method.current_routine") == ["moisturizing_needed"]:
                conditions = {k: v for k, v in conditions.items() if k != "method.current_routine"}
                conditions["skin.dryness"] = ["persistent"]
            if any(k in known and known[k] not in vs for k, vs in conditions.items()):
                continue
            missing = sorted(set(conditions) - known.keys())
            possible.append((rule, missing, conditions))
            if (not missing and all(known.get(k) in vs for k, vs in rule["when"].items())
                    and row["comparison_status"] == rule["status"] and row["sources"]
                    and not any(a["id"] == rule["id"] for a in matched)):
                matched.append({"id": rule["id"], "target": state["target"], "text": rule["text"],
                                "evidence": [s["id"] for s in row["sources"]],
                                "fields": {k: facts[k]["reference"] for k in rule["when"]}})
        allowed = matched if not hold and guard.get("state") == "known" and guard["value"] == "ordinary" and guard.get("source") == "user_report" else []
        missing = {k for _, fields, _ in possible for k in fields}
        if not allowed and guard.get("value") != "ordinary":
            missing.add(self.guard)
        askable = {q["field"] for q in self.questions.values()}
        missing_for_questions = {f for _, fields, _ in possible
                                 if all(k in askable and facts.get(k, {}).get("state", "stale") == "stale"
                                        for k in fields)
                                 for f in fields}
        eligible, excluded = [], {}
        for key, q in self.questions.items():
            field = q["field"]
            if hold or allowed:
                reason = "terminal"
            elif field in facts and facts[field]["state"] != "stale":
                reason = facts[field]["state"]
            elif guard.get("state") not in (None, "known", "stale"):
                reason = "safety_answer_unavailable"
            elif key == "context" and not matched:
                reason = "await_behavior_evidence"
            elif key != "context" and (matched or field not in missing_for_questions):
                reason = "unrelated"
            else:
                eligible.append(key)
                continue
            excluded[key] = reason
        routes, completions, route_fields = {}, {}, {}
        for rule, fields, conditions in possible:
            required = list(fields)
            if guard.get("value") != "ordinary":
                required.append(self.guard)
            route_id = rule["id"]
            if route_id in routes:
                route_id += ":" + ",".join(sorted(rule["when"]))
            routes[route_id] = required
            route_fields[route_id] = list(conditions)
            completions[route_id] = {f: (["ordinary"] if f == self.guard else conditions[f]) for f in required}
        question_fields = {q["field"] for q in self.questions.values()}
        known_scope = {k: facts.get(k, {}).get("state", "not_asked") for k in sorted(question_fields)}
        return {"observed_states": known_scope, "routes": routes, "completions": completions, "route_fields": route_fields, "decisions": allowed, "sufficient": bool(allowed), "hold": hold, "eligible": eligible,
                "excluded": excluded, "missing": sorted(missing) if not allowed else [],
                "basis": {"card": self.card, "status": row["comparison_status"], "branch": row["matched_branch_id"],
                          "confirmed_actions": [r["id"] for r in matched], "guard": guard.get("value"),
                          "scope": self.versions["goal"]}, "withheld_scope": WITHHELD}


# Existing scripts instantiate the original single-topic judge by this name.
CleansingDecision = RoutineDecision


def scoped_state(bridge, doc, uid, role="cleanser", *, evaluated=None, check_discomfort_with_product=False):
    """Only import observations for this exact, confirmed product use."""
    evaluated = bridge.evaluate(doc) if evaluated is None else evaluated
    use = next((u for u in evaluated["engine_input"]["uses"] if u["id"] == uid), None)
    if not use or evaluated["confirmation_required"]:
        raise ValueError("확인된 회차를 선택해 주세요.")
    product = bridge.engine.product(use)
    hold = None
    if role not in product["roles"]:
        hold = "catalog"
    elif use["site"] != "face" or use["session"] not in ("morning", "evening"):
        hold = "scope"
    facts = deepcopy(product.get("facts", {}))
    for trace in evaluated.get("axis_trace", []):
        if trace["use_id"] == uid:
            facts.update(deepcopy(trace["request"]["facts"]))
    facts.update(deepcopy(doc.get("app_observations", {}).get(uid, {})))
    # Old onboarding answers lack observation timestamps. Keep their provenance,
    # and acquire a current answer before using them in this review.
    for field, fact in doc.get("app_observations", {}).get(uid, {}).items():
        if field in facts and fact.get("state") == "known" and not fact.get("observed_at"):
            facts[field]["state"] = "stale"
    # Only fields relevant to this task belong in a resumable draft.
    cards = [topic["card"] for topic in TOPICS.values() if topic["role"] == role]
    relevant = {k for card in cards for branch in bridge.engine.legacy.rules[card] for k in branch["when"]}
    if role == "moisturizer":
        # Keep the confirmed base use separate from per-answer derived evidence.
        if use.get("session") in ("morning", "evening"):
            facts["method.current_routine"] = dict(value="moisturizing_function_used", state="known",
                                                  source="user_report", reference=uid+":confirmed_product_use")
    if role == "sunscreen":
        relevant.add("skin.eye_stinging")
    relevant.update(("method.body_site", "context.individual_instruction", "person.clinician_plan", "product.instructions"))
    facts = {k: v for k, v in facts.items() if k in relevant}
    if use.get("discomfort") in ("current", "conflicting") or (evaluated["context"]["discomfort"] == "current" and not check_discomfort_with_product) or use.get("instruction") in ("individual_plan", "conflicting"):
        hold = "safety"
    # The legacy instruction answer covers individual instructions only. A new
    # combined safety answer also covers special treatment, so do not synthesize it.
    if any(r["comparison_status"] == "exception" and uid in r["scope"] for r in evaluated["results"]):
        hold = "safety"
    return {"target": uid, "product_id": product["id"], "product_version": product.get("version"),
            "facts": facts, "hold": hold}
