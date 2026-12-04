"""Select one relevant branch of a new review; preserve the original facts in the handoff."""

from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ..config_loader import load
from ..dev_afa import review_questions_adapter, sun_removal
from ..dev_afa.v5_plan import build_plan
from ..dev_afa.v5_policy import Question, Snapshot, Target, advance, snapshot_record
from . import member_dryness
from .app_bridge import digest
from .member_review_questions import POLICY as SAFETY, combined, pair

POLICY = load("member_focused_questions")
FOCUS = "routine.review_focus"
NONANSWERS = POLICY["no_answer"]


@lru_cache(maxsize=3)
def binding(legacy=False, *, previous_foam=False):
    if legacy or previous_foam:
        source = ("63b0a393627e60401e6bb6ce48bfa44be3e7d9b78087edb03a6fced5218c155d" if legacy
                  else "b67d3e48bff5af7e8d0ea2984dbf2dc7132c206adf5098362591e861da49d9f8")
        policy = {k: v for k, v in POLICY.items() if k != "ordinary_removal"}
    else:
        source = sha256(Path(__file__).read_bytes()).hexdigest()
        policy = POLICY
    return digest([policy, source, member_dryness.binding(), sun_removal.RULE])


def value(answers, key):
    return member_dryness.value(answers, key)


def pending(key, text, choices, *, scope=None, card="B-G07", versions=None):
    registry = load("afa_v5")
    template = (
        "removal_method"
        if key.startswith("removal_method:")
        else "removal_product"
        if key.startswith("routine.review_use:")
        else key.rsplit("|", 1)[-1]
    )
    cost = registry["question_costs"].get(template, {"cost": 1})["cost"]
    safety = key.endswith("context.product_discomfort")
    defaults = registry["guard_defaults" if safety else "decision_defaults"]
    question = Question(key, text, {**choices, **NONANSWERS}, cost, scope, (card,), source=POLICY["version"])
    return Snapshot(
        {key: question}, {key: Target(key, (key,), scope=scope, **defaults)}, versions=versions or {}
    )


def terminal(env, versions, *, actions=(), note=None, safety=False):
    indexed = {str(a["target"]) + ":" + a["id"]: a for a in actions}
    targets = {
        k: Target(k, status="APPLICABLE", scope=a["target"], evidence=(a["card"],)) for k, a in indexed.items()
    }
    if not targets:
        targets["focused-review"] = Target("focused-review", status="DEFERRED")
    bundles = [
        dict(
            id=k,
            satisfies_intents=[k],
            all_of_actions=[k],
            applicability="APPLICABLE",
            reviewed_default=True,
            review_ref=a["card"],
        )
        for k, a in indexed.items()
    ]
    registry = {
        k: {"burden": {"source": "UNKNOWN", "dimensions": {}, "horizon": "current_review"}} for k in targets
    }
    plan = build_plan(
        list(targets) if actions else [], bundles, registry, placements=env.get("plan_constraints")
    )
    plan["editable_actions"] = [dict(action_key=k, text=a["text"]) for k, a in indexed.items()]
    plan["presentation"] = [
        {**a, "text": indexed[a["action_key"]]["text"], "selected": True} for a in plan["assignments"]
    ]
    return Snapshot(
        {},
        targets,
        actions=list(actions),
        plan=plan,
        withheld=[note] if note else [],
        global_safety_rule="existing_worsening_safety_rule" if safety else None,
        versions=versions or {},
    )


def options(env):
    available = {j.topic for j, _ in env["groups"]}
    topics = {
        k: v
        for k, v in POLICY["topics"].items()
        if (bool(env.get("removal_suns")) if k == "removal" else available.intersection(POLICY["roles"][k]))
    }
    if env["context"].get("concern") == "friction":
        return {k: v for k, v in topics.items() if k in ("cleansing", "removal")}
    return topics


def safe_scope(env, answers, uid, versions):
    key = uid + "|context.product_discomfort"
    state = value(answers, key)
    if state == "ordinary":
        return None
    if state is None:
        return pending(
            key,
            SAFETY["questions"]["context.product_discomfort"],
            SAFETY["choices"],
            scope=uid,
            versions=versions,
        )
    return terminal(env, versions, note=SAFETY["hold"])


def sun_review(env, answers, uid, versions):
    scoped = lambda field: uid + "|" + field
    key = scoped("sun.outdoor_time")
    duration = value(answers, key)
    if duration is None:
        spec = POLICY["outdoor"]
        return pending(key, spec["text"], spec["choices"], scope=uid, card="B-P03", versions=versions)
    judge, base = next((j, b) for j, b in env["groups"] if j.topic == "sun_reapply" and b["target"] == uid)
    facts = dict(base["facts"])
    event_fields = {"water": "sun.water_contact", "sweat": "sun.sweat", "towel": "sun.towel_contact"}
    if duration == "unused":
        return terminal(env, versions, note=POLICY["no_change"])
    known_event = any(value(facts, f) == "yes" for f in event_fields.values())
    if duration != "prolonged" and not known_event:
        if duration not in ("brief", "indoor_contact"):
            return terminal(env, versions, note=POLICY["no_change"])
        event_key = scoped("sun.contact_event")
        event = value(answers, event_key)
        if event is None:
            spec = POLICY["contact"]
            return pending(event_key, spec["text"], spec["choices"], scope=uid, card="B-P03", versions=versions)
        if event not in event_fields:
            return terminal(env, versions, note=POLICY["no_change"])
        facts[event_fields[event]] = {**answers[event_key], "value": "yes"}
    if duration == "prolonged":
        facts["sun.outdoor_time"] = answers[key]
    reapply = scoped("sun.reapplication")
    if reapply not in answers:
        spec = POLICY["reapply"]
        return pending(reapply, spec["text"], spec["choices"], scope=uid, card="B-P03", versions=versions)
    if value(answers, reapply) != "none":
        return terminal(env, versions, note=POLICY["no_change"])
    guard = safe_scope(env, answers, uid, versions)
    if guard:
        return guard
    facts[judge.guard] = answers[scoped("context.product_discomfort")]
    facts["sun.reapplication"] = answers[reapply]
    report = judge.inspect({**base, "facts": facts})
    actions = [{**a, "card": judge.card} for a in report["decisions"]] if not report["hold"] else []
    return terminal(env, versions, actions=actions, note=None if actions else POLICY["no_change"])


def removal_evidence(product_id, version):
    record = sun_removal.RULE["reviewed_labels"].get(product_id, {})
    if record.get("version") != version or not record.get("source"):
        return {"status": "unconfirmed"}
    return {
        "status": "verified",
        "condition": record["condition"],
        "source": record["source"],
        "scope": record["scope"],
    }


def registered_foam(env, sunscreen):
    if env["context"].get("discomfort") != "none" or sunscreen.get("instructions"):
        return None
    if any(token in sunscreen["name"].lower().replace(" ", "") for token in
           ("워터프루프", "워터프루브", "내수성", "워터레지스턴트", "waterproof", "waterresistant")):
        return None
    candidates = [b for judge, b in env["groups"] if judge.topic == "cleansing"
                  and b["target"].endswith("~evening")]
    if len(candidates) != 1:
        return None
    cleanser = candidates[0]
    uid = cleanser["target"]
    title = env["names"][uid].replace(" ", "")
    if cleanser["hold"] or not any(t in title for t in ("클렌징폼", "폼클렌저", "폼클렌징")):
        return None
    facts = cleanser["facts"]
    if (value(facts, "method.body_site") != "face"
            or value(facts, "method.friction") == "strong"
            or value(facts, "context.product_discomfort") not in (None, "ordinary")):
        return None
    return cleanser


def keep_foam(env, sunscreen, cleanser, versions):
    action = dict(id="keep_evening_foam", card=sun_removal.CARD, target=cleanser["target"],
                  fields={"registered_cleanser": cleanser["product_id"], "sunscreen": sunscreen["id"]},
                  evidence=[sun_removal.RULE["sources"]["comparison"]],
                  text="저녁 루틴에 등록한 클렌징폼으로 부드럽게 한 번 세안해 보세요. 선크림에 별도 제거법이 있다면 그 방법을 따라 주세요.")
    return terminal(env, versions, actions=[action])


def removal(env, answers, uid, versions):
    key = "removal_method:" + uid
    method = value(answers, key)
    spec = POLICY["method"]
    product = env["removal_suns"][uid]
    reviewed = removal_evidence(product["id"], product.get("version"))
    if reviewed["status"] != "verified":
        if env.get("routine_foam"):
            cleanser = registered_foam(env, product)
            if cleanser is not None:
                if not env.get("ask_actual_removal"):
                    return keep_foam(env, product, cleanser, versions)
                policy = POLICY["ordinary_removal"]
                if method is None:
                    choices = {**spec["choices"], "two_steps": policy["two_steps"]}
                    return pending(key, policy["question"], choices, scope=uid, card=sun_removal.CARD,
                                   versions=versions)
                if method in ("unused", "unknown", "skipped", "other"):
                    return terminal(env, versions, note=policy["unused" if method == "unused" else "unresolved"])
                action = dict(id="keep_evening_foam" if method == "foam" else "offer_evening_foam",
                              card=sun_removal.CARD, target=cleanser["target"],
                              fields={"registered_cleanser": cleanser["product_id"], "sunscreen": product["id"],
                                      "actual_method": method, key: answers[key]["reference"]},
                              evidence=[sun_removal.RULE["sources"]["comparison"]],
                              text=policy["keep" if method == "foam" else "alternative"])
                return terminal(env, versions, actions=[action])
        return terminal(env, versions, note=POLICY["unknown_label"])
    if method is None:
        return pending(key, spec["text"], spec["choices"], scope=uid, card=sun_removal.CARD, versions=versions)
    if method in ("unused", "skipped", "unknown", "other"):
        return terminal(env, versions, note=POLICY["no_change"])
    guard = safe_scope(env, answers, uid, versions)
    if guard:
        return guard
    condition = reviewed["condition"]
    kind, *keys = sun_removal.message(condition, method)
    card = sun_removal.CARD
    action = dict(
        id=kind + "_sun_removal",
        card=card,
        target=uid,
        fields={
            "sunscreen": product["id"],
            "version": product["version"],
            "condition": condition,
            "actual_method": method,
            key: answers[key]["reference"],
        },
        evidence=[*env["cards"][card]["evidence"]["source_ids"], reviewed["source"]],
        text=" ".join(sun_removal.RULE["messages"][k] for k in keys),
    )
    return terminal(env, versions, actions=[action])


def dryness(env, answers, policy, versions, include_plan):
    projected = answers
    change_key = None
    for key, fact in answers.items():
        if not key.endswith("|skin.dryness_application_response") or value(answers, key) != "tight":
            continue
        uid = key.split("|")[0]
        row = env["dryness_episode"]["periods"].get(uid.rsplit("~", 1)[-1], {}).get(uid)
        if row and member_dryness.active_kind(row):
            change_key = uid + "|skin.dryness_use_change"
            if change_key not in answers:
                spec = POLICY["change"]
                return pending(change_key, spec["text"], spec["choices"], scope=uid, versions=versions)
            change = answers[change_key]
            projected = {**answers, key: fact if value(answers, change_key) == "same" else change}
            break
    view = member_dryness.snapshot(env, projected, policy=policy, versions=versions, include_plan=include_plan)
    for key, q in list(view.questions.items()):
        if key.endswith("|skin.dryness_application_response"):
            spec = POLICY["response"]
            choices = {k: v for k, v in spec["choices"].items() if k in q.choices}
            if "affected_site" in q.choices:
                choices["affected_site"] = q.choices["affected_site"]
            view.questions[key] = replace(q, text=spec["text"], choices={**choices, **NONANSWERS})
        elif key.endswith("|method.toner_application"):
            spec = POLICY["wipe"]
            view.questions[key] = replace(q, text=spec["text"], choices={**spec["choices"], **NONANSWERS})
    if change_key:
        for action in view.actions:
            action["fields"][change_key] = change_key
    return view


def route(env, answers, *, policy=None, versions=None, include_plan=True):
    """Keep independent safety checks ahead of any user-selected topic."""
    special = bool(
        env.get("eyes")
        or (env.get("prior") or {}).get("kind") == "eye"
        or env.get("blocked_prior_instructions")
    )
    risk = (
        combined(answers, env.get("memory_risk_keys", ()), env.get("review_day"))
        if env.get("memory_risks")
        else None
    )
    if special or env.get("memory_risks") and (not risk or risk.get("value") != "ordinary"):
        return None, env
    if env.get("exceptions") or env.get("blocked"):
        return terminal(env, versions, note=SAFETY["hold"], safety=True), env
    if "dryness_episode" in env:
        return dryness(env, answers, policy, versions, include_plan), env
    concern = env["context"].get("concern")
    if concern == "recent_breakout":
        return None, {**env, "groups": [], "review_removal": False, "removal_suns": {}, "pending_uses": set()}
    if concern in ("unknown", "skipped") and not env.get("care_concern_checked"):
        return None, env
    if env["context"].get("discomfort") != "none":
        key = pair("safety")[0]
        safe = value(answers, key)
        if safe is None:
            return pending(
                key,
                SAFETY["global_questions"]["context.product_discomfort"],
                SAFETY["choices"],
                versions=versions,
            ), env
        if safe != "ordinary":
            return terminal(env, versions, note=SAFETY["hold"], safety=safe == "exception"), env
    topics = options(env)
    if concern == "pilling":
        topics = {k: v for k, v in topics.items() if k in ("moisture", "coverage")}
    focus = value(answers, FOCUS) if len(topics) != 1 else next(iter(topics))
    if focus is None and topics:
        return pending(FOCUS, POLICY["focus"], topics, versions=versions), env
    if focus not in topics:
        return terminal(env, versions, note=POLICY["no_change"]), env
    groups = [(j, b) for j, b in env["groups"] if j.topic in POLICY["roles"].get(focus, ())]
    ids = (
        list(env["removal_suns"]) if focus == "removal" else list(dict.fromkeys(b["target"] for _, b in groups))
    )
    scope_key = "routine.review_use:" + focus
    uid = ids[0] if len(ids) == 1 else value(answers, scope_key)
    compare_moisturizers = focus == "moisture" and env["context"].get("goal") in ("detail", "combination")
    if (
        focus == "removal"
        and len(ids) > 1
        and not (env.get("routine_foam") and any(registered_foam(env, p) for p in env["removal_suns"].values()))
        and not any(
            removal_evidence(p["id"], p.get("version"))["status"] == "verified"
            for p in env["removal_suns"].values()
        )
    ):
        return terminal(env, versions, note=POLICY["unknown_label"]), env
    if len(ids) > 1 and not compare_moisturizers:
        if uid is None:
            return pending(
                scope_key, POLICY["choose_use"], {k: env["names"][k] for k in ids}, versions=versions
            ), env
        if uid not in ids:
            return terminal(env, versions, note=POLICY["no_change"]), env
        groups = [(j, b) for j, b in groups if b["target"] == uid]
    if focus == "sun":
        return sun_review(env, answers, uid, versions), env
    if focus == "removal":
        return removal(env, answers, uid, versions), env
    if focus == "moisture":
        restored = []
        for judge, base in groups:
            use = base["target"]
            if use in env["pending_uses"] and "method.current_routine" not in base["facts"]:
                key = use + "|moisturizing.after_wash_delay"
                answer = answers.get(key) or base["facts"].get("moisturizing.after_wash_delay")
                if not answer or answer.get("state") == "stale":
                    spec = next(
                        q
                        for j, _ in groups
                        for q in j.questions.values()
                        if q["field"] == "moisturizing.after_wash_delay"
                    )
                    choices = {v: l for v, l in spec["choices"].items() if v != "conflicting"}
                    return pending(
                        key,
                        "이 보습제를 쓰는 날에는 세안 후 언제 바르나요?",
                        choices,
                        scope=use,
                        card="B-M01",
                        versions=versions,
                    ), env
                if answer.get("value") in ("until_completely_dry", "prompt_while_slightly_damp"):
                    # An answer about applying this particular moisturizer establishes a habit.
                    # Its reference remains a report about timing, not a use log for today.
                    use_fact = {**answer, "value": "moisturizing_function_used"}
                    base = {**base, "facts": {**base["facts"], "method.current_routine": use_fact}}
                    if judge.topic == "moisture_timing" and answer["value"] == "prompt_while_slightly_damp":
                        guard = safe_scope(env, answers, use, versions)
                        if guard:
                            return guard, env
            restored.append((judge, base))
        groups = restored
    # These are confirmed routine slots, including occasional products. This
    # establishes eligibility for a habit question, never today's actual use.
    supported = {b["target"] for _, b in groups}
    local = {
        **env,
        "groups": groups,
        "pending_uses": set(),
        "review_removal": False,
        "removal_suns": {},
        "existing": [a for a in env.get("existing", ()) if set(a.get("use_ids", ())) <= supported],
        "plan_uses": {k: v for k, v in env.get("plan_uses", {}).items() if k in supported},
    }
    return None, local


def snapshot(env, answers, *, policy=None, versions=None, include_plan=True):
    view, scoped = route(env, answers, policy=policy, versions=versions, include_plan=include_plan)
    if view is None:
        view = review_questions_adapter.snapshot(
            scoped, answers, policy=policy, versions=versions, include_plan=include_plan
        )
    for k, q in list(view.questions.items()):
        if "conflicting" in q.choices:
            view.questions[k] = replace(q, choices={v: l for v, l in q.choices.items() if v != "conflicting"})
    return view


def result(view, policy=None, budget=None, stopped=False, prior_omissions=()):
    if not view.plan:
        view.plan = {"status": "NEEDS_INFO", "assignments": [], "presentation": [], "editable_actions": []}
    turn = advance(view, policy=policy, budget=budget, stopped=stopped, prior_omissions=prior_omissions)
    turn["snapshot"] = snapshot_record(view)
    turn["snapshot"]["scope_contract"] = POLICY["version"]
    return turn


def select(env, answers, *, policy=None, budget=None, stopped=False, prior_omissions=(), versions=None):
    view = snapshot(env, answers, policy=policy, versions=versions)
    return result(view, policy, budget, stopped, prior_omissions)
