"""v5 snapshot adapter over existing KB judgments and reviewed finite flows.

No generated rules or probability model. Scope-local failures survive as targets;
the policy cannot mistake a first supported action for a completed review.
"""
from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from .decision import CONFIG, observation
from . import sun_removal, v5_removal, v5_state_plans
from .v5_policy import Question, Target, Comparison, Snapshot, Budget, advance, policy_config, snapshot_record
from .v5_plan import build_plan
from ..kb_preview.app_bridge import digest


@lru_cache(maxsize=1)
def _implementation_digest():
    # Deployment code is immutable for a worker's lifetime. Cache code only,
    # never a user, a policy override, or a per-request authorization decision.
    return digest([sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                   for name in ("v5_adapter.py", "v5_policy.py", "v5_plan.py", "v5_removal.py", "v5_state_plans.py")])


def contract(env, policy):
    return {"policy": digest(policy), "judges": digest([j.versions for j, _ in env["groups"]]),
            "removal": digest(sun_removal.RULE), "removal_relations": digest(v5_removal.relation_config()),
            "state_plans": digest(v5_state_plans.config()), "state_roles": digest(v5_state_plans.role_registry()),
            "implementation": _implementation_digest()}


def _value(answers, key):
    item = answers.get(key, {})
    return item.get("value") if item.get("state") == "known" else item.get("state")


def snapshot(env, answers, *, policy=None, versions=None, include_plan=True):
    policy = policy or policy_config()
    qs, targets, comparisons, actions, withheld = {}, {}, [], [], []
    registry_conflicts = set()
    config = policy["question_costs"]
    versions = versions if versions is not None else contract(env, policy)

    def question(key, spec, template, scope=None, cards=(), eligible=True):
        if template not in config:
            return None
        item = Question(key, spec["text"], spec["choices"], config[template]["cost"], scope,
                        tuple(cards), eligible=eligible and key not in answers, source=template)
        if key in qs and (qs[key].choices != item.choices or qs[key].cost != item.cost):
            registry_conflicts.add(key)
        if key in registry_conflicts:
            qs[key] = replace(item, eligible=False, exclusion="definition_conflict")
            return key
        qs[key] = item
        return key

    def comparison(target, question_ids, materiality="NONE", *, basis="reviewed fixed action mapping", outcomes=(), suffix=""):
        comparisons.append(Comparison("compare:" + target + suffix, target, tuple(question_ids), materiality,
                                      basis=basis, outcomes=tuple(outcomes), version=policy["version"]))

    if env.get("memory_risks") and _value(answers, "memory_safety") != "ordinary":
        value = _value(answers, "memory_safety")
        question("memory_safety", env["memory_safety_question"], "safety")
        targets["memory-safety"] = Target("memory-safety", ("memory_safety",) if value is None else (),
                                         "UNRESOLVED" if value is None else "DEFERRED", **policy["guard_defaults"])
        comparison("memory-safety", ("memory_safety",))
        return Snapshot(qs, targets, tuple(comparisons), withheld=[env["memory_safety_hold"]], versions=versions)

    # Preserve actual eye safety and individual-plan flows. A current severe
    # eye signal is the existing global stop; old observations need confirmation.
    global_stop = None
    if env.get("eyes"):
        from ..kb_preview import action_review
        severe, uid, fresh, ref = max(env["eyes"], key=lambda x: (x[2], x[0]))
        key = "eye:" + uid
        value = "yes" if severe and fresh else _value(answers, key)
        if value == "yes":
            global_stop = "existing_eye_safety_rule"
        elif value is None:
            question(key, {"text": action_review.EYE, "choices": {"yes": "있어요", "no": "없어요", **CONFIG["nonanswers"]}},
                     "safety", uid, ("B-P06",))
        status = "APPLICABLE" if value in ("yes", "no") else "UNRESOLVED" if value is None else "DEFERRED"
        targets["eye-safety"] = Target("eye-safety", (key,) if status == "UNRESOLVED" else (), status,
                                      scope=uid, **policy["guard_defaults"])
        if value != "no":
            withheld.append(action_review.MESSAGES["eye"].get(value, action_review.MESSAGES["eye"]["skip"]))
            if global_stop:
                return Snapshot(qs, targets, actions=[], withheld=withheld, global_safety_rule=global_stop, versions=versions)

    # Recent-trouble finite flow retains its reviewed copy. Its unenumerated
    # future dependencies are an explicit mapping gap, not a fabricated cheap
    # denominator. Other scopes can still be reviewed after local deferral.
    if env["context"].get("concern") == "recent_breakout" and "breakout" in env:
        from .breakout import evaluate
        branch = evaluate(env, answers, 10000, False)
        q = branch.get("question")
        actions.extend(branch["decisions"])
        withheld.extend(branch["withheld"])
        if q:
            template = q["id"].split(":")[0]
            key = question(q["id"], q, template, q.get("scope"), q.get("cards", ()))
            ids = (key, "mapping-gap:breakout-future") if key else ("mapping-gap:breakout-question",)
            status = "UNRESOLVED" if key else "UNSUPPORTED"
        else:
            ids = ()
            # A branch-level abstention is not evidence of no other issue.
            nonanswers = {"unknown", "skipped", "declined", "not_applicable", "conflicting"}
            branch_unknown = any(_value(answers, key) in nonanswers for key in answers
                                 if key.startswith(("breakout_", "product_comfort:", "avoid_fragrance:")))
            status = "APPLICABLE" if (not branch_unknown and branch["decisions"]
                                     and branch.get("reason") in ("supported_action", "basic_only")) else "DEFERRED"
        targets["recent-change-review"] = Target("recent-change-review", ids, status,
                                                reason="existing_finite_flow; future mapping incomplete" if q else branch.get("reason"),
                                                **policy["guard_defaults"])
        comparison("recent-change-review", ids, "UNKNOWN", basis="future branch cost mapping not reviewed")
        # Existing flow resolves safety first; never display unrelated changes
        # while it is still asking the current global exception question.
        if q and q["id"] == "safety":
            return Snapshot(qs, targets, tuple(comparisons), actions, withheld=withheld, versions=versions)
        if _value(answers, "safety") != "ordinary":
            withheld.append("현재 안전 조건이 확인되지 않아 일반적인 사용 방법 변경을 보류해요.")
            return Snapshot(qs, targets, tuple(comparisons), actions, withheld=withheld,
                            global_safety_rule="existing_worsening_safety_rule" if _value(answers, "safety") == "worsening" else None,
                            versions=versions)

    pending, global_stop, suppressed = v5_state_plans.state_review(env, answers, question, targets, actions, withheld, policy, versions)
    if pending:
        return Snapshot(qs, targets, tuple(comparisons), withheld=withheld, global_safety_rule=global_stop, versions=versions)
    facts_by_use, eligibility = {}, {}
    for judge, original in env["groups"]:
        base = deepcopy(original)
        uid = base["target"]
        if uid in suppressed:
            continue
        for key, obs in answers.items():
            if key.startswith(uid + "|"):
                base["facts"][key.split("|", 1)[1]] = obs
        if uid in env.get("pending_uses", set()):
            actual = uid + "|actual_use"
            value = _value(answers, actual)
            if value is None:
                question(actual, {"text": "이 회차에 이 제품을 실제로 사용하나요?",
                                   "choices": {"yes": "사용해요", "no": "사용하지 않아요", **CONFIG["nonanswers"]}}, "actual_use", uid)
                targets[actual] = Target(actual, (actual,), scope=uid, **policy["guard_defaults"])
                comparison(actual, (actual,))
                continue
            if value != "yes":
                targets[actual] = Target(actual, status="INAPPLICABLE" if value == "no" else "DEFERRED", scope=uid,
                                         **policy["guard_defaults"])
                continue
            if judge.role == "moisturizer":
                base["facts"]["method.current_routine"] = observation("moisturizing_function_used", 0)
        report = judge.inspect(base)
        facts = base["facts"]
        facts_by_use[uid] = facts
        eligibility.setdefault(uid, []).append({"guard": judge.guard, "value": _value(facts, judge.guard), "hold": report["hold"]})
        by_intent = {}
        for rule in judge.rules:
            if rule["status"] == "difference":
                intent = policy["action_intents"].get(rule["id"])
                if intent is None:
                    targets[uid + ":unmapped:" + rule["id"]] = Target(uid + ":unmapped:" + rule["id"], status="UNSUPPORTED")
                else:
                    by_intent.setdefault(intent, set()).add(rule["id"])
        for spec in judge.questions.values():
            key = uid + "|" + spec["field"]
            state = facts.get(spec["field"], {}).get("state", "stale")
            question(key, spec, spec["field"], uid, (judge.card,), eligible=state == "stale" and not report["hold"])
        for intent, rules in by_intent.items():
            target = uid + ":" + intent
            matched = [a for a in report["decisions"] if a["id"] in rules]
            routes = [fields for rule_id, fields in report["routes"].items() if rule_id.split(":")[0] in rules]
            deps = tuple(sorted({uid + "|" + f for route in routes for f in route}))
            viable = [route for route in routes if all(facts.get(f, {}).get("state", "stale") == "stale" for f in route)]
            if report["hold"]:
                status, reason = "DEFERRED", report["hold"]
            elif matched:
                status, reason = "APPLICABLE", "existing_KB_supported"
                # Equivalent reapplication branches share one intent and exact
                # execution unit; independent instructions stay separate.
                actions.append({**matched[0], "card": judge.card, "intent": target})
            elif not routes:
                status, reason = "INAPPLICABLE", "all_reviewed_conditions_excluded"
            elif not viable:
                status, reason = "DEFERRED", "answer_unavailable_or_conflicting"
            elif any(all(uid + "|" + f in qs for f in route) for route in viable):
                status, reason = "UNRESOLVED", None
                deps = tuple(sorted({uid + "|" + f for route in viable for f in route}))
            else:
                status, reason = "UNSUPPORTED", "question_mapping_gap"
            targets[target] = Target(target, deps if status == "UNRESOLVED" else (), status, scope=uid,
                                     reason=reason, evidence=(judge.card,), **policy["decision_defaults"])
            comparison(target, deps)
            # Safety is a shared obligation; its cost also remains in the full
            # dependency denominator of each decision it blocks.
            guard_key = uid + "|" + judge.guard
            if status == "UNRESOLVED" and guard_key in deps:
                targets[guard_key] = Target(guard_key, (guard_key,), scope=uid, **policy["guard_defaults"])
                if not any(c.target == guard_key for c in comparisons):
                    comparison(guard_key, (guard_key,))
            if status in ("DEFERRED", "UNSUPPORTED"):
                withheld.append(env["names"].get(uid, uid) + "의 " + judge.config["label"] + "은 확인되지 않은 조건이 있어 일부 안내를 보류해요.")
        for item in report["decisions"]:
            if item["id"].startswith("keep"):
                actions.append({**item, "card": judge.card})

    _removal(env, answers, question, targets, comparison, actions, withheld, policy, versions)
    if not env["groups"]:
        targets["routine-scope"] = Target("routine-scope", status="UNSUPPORTED", reason="no_supported_confirmed_routine")
    if env.get("prior") and env["prior"].get("kind") not in (None, "eye"):
        targets["existing-special-review"] = Target("existing-special-review", status="UNSUPPORTED",
            reason="existing_specific_review_not_mapped_to_v5_acquisition", evidence=(env["prior"].get("kind"),))
    for key, target in list(targets.items()):
        if registry_conflicts.intersection(target.questions):
            targets[key] = replace(target, status="UNSUPPORTED", reason="conflicting_question_definitions")
    # Dedup only same action, same confirmed episode. Do not merge AM and PM.
    actions = list({(a.get("target"), a["id"]): a for a in actions}.values())
    intents, bundles, registry, plan_messages, replaced = v5_state_plans.pair_plans(env, answers, facts_by_use, question, targets, comparison, versions, eligibility=eligibility, actions=actions, policy=policy)
    actions = [a for a in actions if not ((a.get("target"), a["id"]) in replaced)]
    if not include_plan:
        # Historical answer validation needs the same eligibility/dependencies,
        # not a discarded execution plan at every prefix of the history.
        return Snapshot(qs, targets, tuple(comparisons), actions, withheld=withheld, versions=versions)
    for item in actions:
        key = str(item.get("target")) + ":" + item["id"]
        intent = item.get("intent", key)
        intents.append(intent)
        # Existing copy is the reviewed complete message. New purchase/replace
        # alternatives are not inferred from its wording.
        registry[key] = {"burden": {"source": "UNKNOWN", "dimensions": {}, "horizon": "current_review"}}
        for shared in item.get("execution_keys", ()):
            registry.setdefault(shared, {"burden": {"source": "UNKNOWN", "dimensions": {}, "horizon": "current_review"}})
        bundles.append({"id": key, "satisfies_intents": [intent], "all_of_actions": list(dict.fromkeys([key, *item.get("execution_keys", ())])),
                        "applicability": "APPLICABLE", "review_ref": item["card"], "reviewed_default": True})
    plan = build_plan(intents, bundles, registry, placements=env.get("plan_constraints"))
    selected = set(plan["selected_bundle_refs"])
    selected_messages = [message for key, message in plan_messages.items() if key in selected]
    actions.extend(selected_messages)
    descriptions = {}
    for item in actions:
        scope = " / ".join(env["names"][uid] for uid in (item.get("target") or "").split(",") if uid in env["names"])
        descriptions[str(item.get("target")) + ":" + item["id"]] = (scope + " · " if scope else "") + item["text"]
    descriptions.update({key: env["names"].get(entry.get("scope"), entry.get("scope", "")) + "으로 보습하기"
                         for key, entry in registry.items() if key.startswith("owned_moisturize:")})
    plan["presentation"] = [{**a, "selected": True, "text": descriptions.get(a["action_key"], "확인한 안내에 따라 사용하기")}
                            for a in plan["assignments"]]
    assigned = {a["action_key"] for a in plan["assignments"]}
    plan["presentation"].extend({"action_key": key, "placement": entry["placement"], "selected": False,
                                 "text": descriptions[key]}
        for key, entry in env.get("plan_constraints", {}).items()
        if key in descriptions and key not in assigned and entry["placement"] in ("BLOCKED", "DECLINED"))
    plan["editable_actions"] = [{"action_key": key, "text": text} for key, text in descriptions.items()]
    plan["scope"] = "confirmed_supported_recommendations_only"
    plan["unresolved_decision_refs"] = [t.id for t in targets.values() if t.status not in ("APPLICABLE", "INAPPLICABLE")
                                       and not (t.kind == "PLAN_CHOICE" and t.valid_complete_plan)]
    if plan["unresolved_decision_refs"]:
        plan["status"] = "PARTIAL" if actions else "NEEDS_INFO"
    return Snapshot(qs, targets, tuple(comparisons), actions, plan, sorted(set(withheld)), versions=versions)


def _removal(env, answers, question, targets, comparison, actions, withheld, policy, versions):
    products = env.get("removal_suns", {})
    if not products:
        return
    target = "sunscreen-removal-review"
    if env["exceptions"] or env["blocked"] or env["context"].get("discomfort") != "none":
        targets[target] = Target(target, status="DEFERRED", reason="existing_removal_scope_exception", **policy["decision_defaults"])
        return
    empty = dict(kind="ABSTAIN", reason="no_guidance_change", question=None, decisions=[], withheld=[], audit={})
    result = sun_removal.review(env, answers, 10000, False, empty)
    q = result["question"]
    actions.extend(result["decisions"])
    withheld.extend(result["withheld"])
    if not q:
        selected = _value(answers, "removal_product") if len(products) > 1 else next(iter(products))
        keys = ["removal_product", *(name + ":" + selected for name in
                ("removal_label", "removal_method", "milk_directions"))] if selected in products else ["removal_product"]
        values = {_value(answers, key) for key in keys if key == "removal_product" or key.startswith("removal_method:")}
        nonanswer = any(_value(answers, key) in v5_removal.NONANSWERS for key in keys)
        state = "INAPPLICABLE" if "unused" in values else "DEFERRED" if nonanswer else "APPLICABLE" if result["decisions"] else "DEFERRED"
        targets[target] = Target(target, status=state, **policy["decision_defaults"])
        return
    ids = []
    # Finite reachable union including future label/milk conditions. It is not
    # used as a proof of terminal affordability and no future answer is guessed.
    selected = _value(answers, "removal_product")
    relevant = {selected: products[selected]} if selected in products else products
    specs = []
    if len(products) > 1 and selected is None:
        specs.append(("removal_product", q, None))
    for uid, product in relevant.items():
        condition, _ = sun_removal.profile(product)
        label = _value(answers, "removal_label:" + uid)
        if label in ("face_wash", "special", "plain_water", "oil_required"):
            condition = label
        if condition != "foam_test" and label is None:
            specs.append(("removal_label:" + uid, {"text": sun_removal.RULE["label_question"], "choices": sun_removal.RULE["label_choices"]}, uid))
        method = _value(answers, "removal_method:" + uid)
        if method is None:
            specs.append(("removal_method:" + uid, {"text": "실제 선크림 세정 방법", "choices": sun_removal.RULE["method_choices"]}, uid))
        if method in (None, "milk") and condition not in ("plain_water", "special", "waterproof", "oil_required") and _value(answers, "milk_directions:" + uid) is None:
            specs.append(("milk_directions:" + uid, {"text": "밀크의 선크림 세정 표시", "choices": {"yes": "적혀 있어요", "unknown": "모름", "skipped": "건너뛰기"}}, uid))
    for key, spec, scope in specs:
        ids.append(question(key, q if key == q["id"] else spec, key.split(":")[0], scope,
                            (sun_removal.CARD,), eligible=key == q["id"]))
    ids = tuple(sorted(set(ids)))
    targets[target] = Target(target, ids, **policy["decision_defaults"])
    relation = v5_removal.comparison(products, answers, ids, rule_sha256=versions["removal"])
    contributing = relation.pop("questions")
    comparison(target, contributing, **relation)
    # A dependency can still cost effort without itself belonging to the
    # supported burden contrast. It must not receive an invented correction.
    unrelated = tuple(key for key in ids if key not in contributing)
    if unrelated:
        comparison(target, unrelated, "NONE", basis="required dependency outside reviewed burden witness", suffix=":dependency")


def select(env, answers, *, policy=None, budget=None, stopped=False, prior_omissions=(), rank=None, gate=None, versions=None):
    view = snapshot(env, answers, policy=policy, versions=versions)
    if not view.plan:
        # Safety gates can return before plan composition. They still have a
        # public plan state; an empty object is neither READY nor a wire error.
        view.plan = {"status": "NEEDS_INFO", "assignments": [], "presentation": [],
                     "editable_actions": [], "execution_observation": "NOT_COLLECTED"}
    result = advance(view, policy=policy, budget=budget, stopped=stopped,
                     prior_omissions=prior_omissions, rank=rank, gate=gate)
    result["snapshot"] = snapshot_record(view)
    result["snapshot"]["scope_contract"] = (policy or policy_config())["coverage"]
    return result
