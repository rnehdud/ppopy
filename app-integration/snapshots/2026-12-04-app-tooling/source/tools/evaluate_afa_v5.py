"""Frozen nonpersonal comparisons and local selector timing; no AWS or users."""
import argparse
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import platform
import statistics
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from skin_engine.dev_afa.v5_policy import Question, Target, Comparison, Snapshot, advance, policy_config, fingerprint
from skin_engine.dev_afa.v5_plan import build_plan
from skin_engine.dev_afa.v5_adapter import snapshot, select
from skin_engine.dev_afa.decision import RoutineDecision, TOPICS
from skin_engine.dev_afa.whole import prepare
from skin_engine.dev_afa.v5_research import participant_path_status
from skin_engine.kb_preview.app_bridge import AppBridge
from tools.evaluate_whole_routine_afa import setup


def main(output, repeats=100):
    if repeats < 2:
        raise ValueError("At least two timing samples required")
    output.mkdir(parents=True, exist_ok=False)
    policy = policy_config()
    q = lambda name, cost: Question(name, name, {"yes": "yes", "no": "no"}, cost)
    qs = {x.id: x for x in [q("a", 2), q("a-next", 3), q("b", 3), q("b-next", 3)]}
    ts = {"A": Target("A", ("a", "a-next"), weight=3), "B": Target("B", ("b", "b-next"), weight=3)}
    comparisons = (Comparison("cA", "A", ts["A"].questions, "NONE"),
                   Comparison("cB", "B", ts["B"].questions, "MATERIAL", basis="synthetic reviewed fixture", outcomes=("buy", "owned alternative")))
    s = Snapshot(qs, ts, comparisons)
    ranking = {p: advance(s, policy=policy, rank=p, gate="G1") for p in ("P0", "P1")}
    gate_view = Snapshot({"q": q("q", 3)}, {"P": Target("P", ("q",), kind="PLAN_CHOICE", tier=2, obligation="OPTIONAL",
                              valid_complete_plan=True, omission_scope_verified=True)},
                        (Comparison("plan", "P", ("q",), "MATERIAL", basis="synthetic reviewed fixture", outcomes=("keep purchase", "avoid purchase")),))
    gates = {g: advance(gate_view, policy=policy, rank="P0", gate=g) for g in ("G0", "G1")}
    bundles = [{"id": key, "satisfies_intents": ["need"], "all_of_actions": [key], "applicability": "APPLICABLE",
                "review_ref": "synthetic-equivalence", "reviewed_default": key == "buy",
                "burden": {"source": "design_fixture", "horizon": "week", "dimensions": {"purchase": grade, "repetition": "LOW"}}}
               for key, grade in (("buy", "HIGH"), ("owned", "LOW"))]
    plans = {name: build_plan(["need"], bundles, {"buy": {}, "owned": {}}, burden_aware=aware)
             for name, aware in (("reviewed_default", False), ("burden_aware", True))}
    start = perf_counter_ns(); bridge = AppBridge(); init_ms = (perf_counter_ns() - start) / 1e6
    with TemporaryDirectory() as directory:
        _, doc = setup(bridge, directory, {"context.concern": "none", "context.discomfort": "none"})
        judges = {name: RoutineDecision(bridge, name, member_candidate=True) for name in TOPICS}
        env = prepare(judges, bridge, doc, date(2026, 11, 28), review_dryness=True, review_removal=True)
        sample = snapshot(env, {}, policy=policy)
        timings = []
        for _ in range(repeats):
            start = perf_counter_ns(); result = select(env, {}, policy=policy)
            timings.append((perf_counter_ns() - start) / 1e6)
        mapping = {"questions": [{"id": q.id, "template": q.source, "cost": q.cost, "scope": q.scope,
                    "cost_reason": policy["question_costs"][q.source]["reason"]} for q in sample.questions.values()],
                   "targets": result["snapshot"]["targets"], "comparisons": result["snapshot"]["comparisons"]}
    report = {"date": "2026-11-28", "fixture_origin": "synthetic_no_personal_lineage", "policy_hash": fingerprint(policy),
              "not_claimed": ["independent_clinical_validation", "actual_user_response_distribution", "actual_action_burden_reduction", "Lambda_cold_or_warm_latency"],
              "rank_effect_same_G1": ranking, "gate_effect_same_P0": gates, "plan_effect_same_confirmed_facts": plans,
              "local_timing": {"python": platform.python_version(), "platform": platform.platform(), "repeats": repeats,
                 "bridge_initialization_ms": init_ms, "selector_median_ms": statistics.median(timings),
                 "selector_p95_ms": sorted(timings)[int(.95 * (repeats - 1))], "selector_max_ms": max(timings),
                 "network_calls": 0, "simulation_calls": 0, "scope": "3-product/5-episode prepared fixture; selector only"},
              "research": participant_path_status()}
    for name, data in (("evaluation.json", report), ("mapping-snapshot.json", mapping), ("policy-snapshot.json", policy)):
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"output": str(output), "local_timing": report["local_timing"]}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=100)
    args = parser.parse_args()
    main(args.output, args.repeats)
