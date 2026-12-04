"""Finite, outcome-aware policies. All decisions go through the same KB check."""
from time import perf_counter

from .decision import CONFIG, observation

POLICIES = ("fixed", "dependency", "impact", "bundle", "adaptive")


class PlanningLimit(Exception):
    pass


def affordable_routes(judge, snapshot, state, budget):
    fields = {q["field"]: q for q in judge.questions.values()}
    for route in snapshot["routes"].values():
        if all(f in fields and state["facts"].get(f, {}).get("state", "stale") == "stale" for f in route):
            if sum(fields[f]["cost"] for f in route) <= budget:
                return True
    return False


def select(judge, state, snapshot, eligible, budget, policy, audit, limits):
    def dependency():
        return min(eligible, key=lambda q: (judge.config["dependency_order"].index(q), q))

    if policy == "fixed":
        return min(eligible, key=lambda q: (judge.config["fixed_order"].index(q), q))
    if policy == "dependency":
        return dependency()
    if policy not in POLICIES:
        raise ValueError("Unknown acquisition policy")
    start = perf_counter()
    scoring = CONFIG["planning"]
    cache = {}

    def check_time():
        if (perf_counter() - start) * 1000 > limits["milliseconds"]:
            raise PlanningLimit("time_limit")

    def simulate(parent, key, value):
        check_time()
        field = judge.questions[key]["field"]
        facts = {**parent["facts"], field: observation(value, 0)}
        child = {**parent, "facts": facts}
        cache_key = tuple(sorted((k, v["state"], str(v.get("value"))) for k, v in facts.items()))
        if cache_key not in cache:
            if audit["engine_calls"] >= limits["engine_calls"]:
                raise PlanningLimit("engine_call_limit")
            audit["engine_calls"] += 1
            cache[cache_key] = judge.inspect(child)
            check_time()
        return child, cache[cache_key]

    def progress(snap):
        if snap["hold"]:
            return 0
        if snap["sufficient"]:
            return scoring["decision_weight"] + scoring["progress_weight"]
        sizes = [len(fields) for fields in snap["routes"].values()]
        return scoring["progress_weight"] / (1 + min(sizes)) if sizes else 0

    def branches(parent, first):
        choices = judge.questions[first]["choices"]
        if len(choices) > limits["responses_per_question"]:
            raise PlanningLimit("response_limit")
        return [(v, *simulate(parent, first, v)) for v in choices]

    def second_score(child, snap, question):
        return sum(progress(after) for _, _, after in branches(child, question)) / len(
            judge.questions[question]["choices"]) - scoring["cost_weight"] * judge.questions[question]["cost"]

    def related(first, second):
        f, s = (judge.questions[key]["field"] for key in (first, second))
        return any(f in fields and s in fields for fields in snapshot["routes"].values())

    try:
        if len(eligible) > limits["candidates"]:
            raise PlanningLimit("candidate_limit")
        for first in eligible:
            samples = branches(state, first)
            left = budget - judge.questions[first]["cost"]
            scores = []
            paths = {}
            bundle_scores = {}
            for value, child, snap in samples:
                current = progress(snap)
                options = [q for q in snap["eligible"] if judge.questions[q]["cost"] <= left]
                if len(options) > limits["candidates"]:
                    raise PlanningLimit("candidate_limit")
                if policy == "impact":
                    scores.append(current)
                    continue
                options = sorted(q for q in options if policy != "bundle" or related(first, q))
                future = {q: second_score(child, snap, q) for q in options}
                best = min(future, key=lambda q: (-future[q], q)) if future else None
                if best is not None:
                    paths[value] = best
                scores.append(future[best] if best else current)
                for q in judge.questions:
                    if q != first and related(first, q):
                        bundle_scores.setdefault(q, []).append(future.get(q, current))
            if policy == "bundle" and bundle_scores:
                pair = min(bundle_scores, key=lambda q: (-sum(bundle_scores[q]), q))
                scores = bundle_scores[pair]
                audit["bundles"][first] = pair
            elif policy == "adaptive":
                audit["second_questions"][first] = paths
            audit["scores"][first] = sum(scores) / len(scores) - scoring["cost_weight"] * judge.questions[first]["cost"]
        check_time()
        return min(eligible, key=lambda q: (-audit["scores"][q], q))
    except PlanningLimit as exc:
        audit["fallback"] = str(exc)
        return dependency()


def control(judge, state, *, policy=None, budget, stopped=False, cost_aware=False, limits=None, selector=select):
    """State contains disclosed facts only. No fixture ID, answer provider or reference."""
    policy = policy or CONFIG["default_policy"]
    if type(budget) is not int or budget < 0:
        raise ValueError("Invalid question budget")
    snap = judge.inspect(state)
    eligible = [k for k in snap["eligible"] if judge.questions[k]["cost"] <= budget]
    audit = {"policy": policy, "score_kind": "decision_impact_heuristic" if policy in POLICIES[2:] else "priority",
             "engine_calls": 0, "scores": {}, "fallback": None, "bundles": {}, "second_questions": {}}
    for q in snap["eligible"]:
        if q not in eligible:
            snap["excluded"][q] = "over_budget"
    reason = snap["hold"]
    if snap["sufficient"]:
        kind, reason = "DECIDE", "supported_action"
    else:
        kind = "ABSTAIN"
        if not reason:
            if stopped:
                reason = "user_stop"
            elif not budget or (snap["eligible"] and not eligible):
                reason = "budget"
            elif not eligible:
                reason = "no_candidates"
            elif cost_aware and not affordable_routes(judge, snap, state, budget):
                reason = "policy_stop"
            else:
                key = selector(judge, state, snap, eligible, budget, policy, audit, limits or CONFIG["planning"])
                if key is None:
                    reason = "policy_stop"
                else:
                    if key not in eligible:
                        audit["fallback"] = "invalid_proposal"
                        key = select(judge, state, snap, eligible, budget, "dependency", audit, CONFIG["planning"])
                    kind, reason = "ASK", "rule_dependency"
    return {**snap, "eligible": eligible, "kind": kind, "reason": reason, "audit": audit,
            "budget": budget, "question": judge.questions[key] if kind == "ASK" else None}
