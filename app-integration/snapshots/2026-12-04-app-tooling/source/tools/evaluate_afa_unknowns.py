"""Offline member planner comparison on paired, synthetic hidden-answer profiles."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from skin_engine.dev_afa.decision import TOPICS, observation
from skin_engine.dev_afa.whole import POLICY, select
from skin_engine.kb_preview import member_afa
from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.kb_preview.release_catalog import _parse_catalog
from skin_engine.kb_preview.routine import RoutineEngine

LOTION = "라운드랩-161508"
AMPOULE = "웰라쥬-히알루로닉블루100앰플-01--component-01"
SUN = "라운드랩-171650"
BASIC = "breakout_basic"
NOW = datetime(2026, 11, 18, tzinfo=timezone.utc)
# Frozen, scoped reference order. Both v4 arms use identical eligibility,
# conditional follow-ups, budget, KB validation and early stopping.
FIXED_FIELDS = ["actual_use", "moisturizing.after_wash_delay", "skin.dryness",
                "sun.outdoor_time", "sun.reapplication", "method.friction"]
FIXED = {field: i for i, field in enumerate(FIXED_FIELDS)}
TIMING = {"actual_use": "yes", "skin.dryness": "persistent", "context.ordinary_moisturizer": "ordinary"}
OUTDOOR = {"actual_use": "yes", "sun.outdoor_time": "prolonged", "sun.reapplication": "none",
           "context.ordinary_sunscreen": "ordinary"}
SAFE = {"safety": "ordinary"}
CASES = [
    ("lotion_damp", "dryness", {**TIMING, "moisturizing.after_wash_delay":"prompt_while_slightly_damp"}, ["keep_prompt_moisturizing"]),
    ("lotion_delayed", "dryness", {**TIMING, "moisturizing.after_wash_delay":"until_completely_dry"}, ["moisturize_before_dry"]),
    ("lotion_unused", "dryness", {"actual_use":"no"}, []),
    ("sun_prolonged", "sun", OUTDOOR, ["reapply_after_outdoor_time"]),
    ("sun_no_outdoor", "sun", {**OUTDOOR, "sun.outdoor_time":"none"}, []),
    ("sun_unknown", "sun", {**OUTDOOR, "sun.outdoor_time":"unknown"}, []),
    ("sun_last_of_12", "sun12", OUTDOOR, ["reapply_after_outdoor_time"]),
    ("unrecalled_contact", "breakout", {**SAFE, "breakout_focus":"unknown", "breakout_contact":"yes"}, [BASIC, "manage_contact"]),
    ("unrecalled_no_contact", "breakout", {**SAFE, "breakout_focus":"unknown", "breakout_contact":"no"}, [BASIC]),
    ("unrecalled_twice", "breakout", {**SAFE, "breakout_focus":"unknown", "breakout_contact":"unknown"}, [BASIC]),
    ("no_changes", "breakout", {**SAFE, "breakout_focus":"done"}, [BASIC]),
    ("decline_followup", "breakout", {**SAFE, "breakout_focus":"skipped"}, [BASIC]),
    ("three_changes", "breakout", {**SAFE, "breakout_focus":"multiple", "breakout_changes":"new_mismatch_contact",
                                  "breakout_product":"r2"}, [BASIC, "edit_current_schedule", "manage_contact", "separate_new_changes"]),
    ("safety", "breakout", {"safety":"individual"}, []),
]


def environment(bridge, scenario, version):
    ids = [AMPOULE, LOTION]
    if scenario.startswith("sun"):
        ids = [SUN]
        if scenario == "sun12":
            others = [pid for pid, p in bridge.engine.catalog.items() if "cleanser" in p["roles"]]
            ids = others[:11] + ids
            assert len(set(ids)) == 12
    # Routine slots are known. No actual frequency, change or lifestyle answers supplied.
    portfolio = {"version":"1.2.0", "products":[dict(id=k, name=bridge.engine.catalog[k]["name"],
                 frequency="unknown", match_source="catalog") for k in ids],
                 "periods":{"am":ids, "pm":[] if scenario.startswith("sun") else ids}}
    doc = bridge.confirm(bridge.from_portfolio({"revision":1, "portfolio":portfolio}))
    concern = {"dryness":"dryness", "breakout":"recent_breakout"}.get(scenario, "none")
    doc = bridge.edit(doc, {"context.discomfort":"none", "context.goal":"review",
                            "context.concern":"other" if concern == "recent_breakout" else concern})
    member_afa.begin(doc, NOW, concern)
    doc["afa_review"]["version"] = version
    return member_afa._environment(bridge, doc)


def fixed_fields(candidate):
    field = candidate["id"].split("|")[-1].split(":")[0]
    return (FIXED.get(field, len(FIXED)), candidate["id"])


def fixed_scope(candidate):
    return (candidate["scope"] or "", *fixed_fields(candidate))


def trajectory(env, bank, ordering):
    answers, trace = {}, []
    while True:
        result = select(env, answers, POLICY["budget"] - len(answers), candidate_order=ordering)
        q = result["question"]
        if not q:
            break
        key = q["id"]
        field = key.split("|")[-1].split(":")[0]
        value = bank.get(field, "unknown")
        if value not in q["choices"]:
            # Older UI has neither "unsure" nor overlap; a person who cannot
            # give a truthful single answer can skip. Record the actual input.
            if field != "breakout_focus" or value not in ("multiple", "unknown"):
                raise ValueError((field, value, list(q["choices"])))
            value = "skipped"
        assert key not in answers and len(answers) < POLICY["budget"]
        trace.append([key, value])
        answers[key] = observation(value, len(trace), at=NOW.isoformat())
    return {"trace":trace, "actions":[[d["id"], d["target"]] for d in result["decisions"]], "reason":result["reason"]}


def count_paths(env):
    """Traverse the actual deterministic policy, counting each offered answer once."""
    terminals = 0
    question_ids, guidance = set(), set()
    peak_candidates = 0

    def visit(answers):
        nonlocal terminals, peak_candidates
        out = select(env, answers, POLICY["budget"] - len(answers))
        peak_candidates = max(peak_candidates, out["audit"]["candidates"])
        q = out["question"]
        if not q:
            terminals += 1
            guidance.add(tuple(sorted((d["id"], d["target"] or "") for d in out["decisions"])))
            return
        question_ids.add(q["id"])
        for value in q["choices"]:
            visit({**answers, q["id"]:observation(value, len(answers) + 1, at=NOW.isoformat())})

    visit({})
    return {"terminal_paths":terminals, "distinct_questions_with_scope":len(question_ids),
            "distinct_action_sets_with_scope":len(guidance), "max_candidates":peak_candidates}


def evaluate(catalog_path):
    products, sha, _ = _parse_catalog(catalog_path.read_bytes())
    bridge = AppBridge(RoutineEngine(catalog=products))
    cases = []
    policies = {"previous":(member_afa.BREAKOUT_VERSION,None), "fixed":(member_afa.VERSION,fixed_fields),
                "fixed_scope":(member_afa.VERSION,fixed_scope), "candidate":(member_afa.VERSION,None)}
    for name, scenario, bank, expected in CASES:
        row = dict(case=name, scenario=scenario, hidden=bank, expected=expected)
        for policy, (version, order) in policies.items():
            env = environment(bridge, scenario, version)
            result = trajectory(env, bank, order)
            observed = {tuple(pair) for pair in result["actions"]}
            scope = None
            if expected and scenario == "dryness":
                # Either actually confirmed AM or PM occurrence of the lotion is valid.
                uses = {k.removeprefix("actual_use:") for k,v in result["trace"]
                        if k.startswith("actual_use:r2~") and v == "yes"}
                scope = next((target for _,target in observed if target in uses), "unconfirmed")
            elif expected and scenario.startswith("sun"):
                scope = "r12~morning" if scenario == "sun12" else "r1~morning"
            required = {(key, scope) for key in expected}
            result["exact"] = observed == required and (name != "safety" or result["reason"] == "safety")
            result["unexpected"] = sorted(observed - required)
            row[policy] = result
        cases.append(row)

    judges = member_afa._judges(bridge)
    fields = {q["field"] for judge in judges.values() for q in judge.questions.values()}
    actions = {r["id"] for judge in judges.values() for r in judge.rules}
    sizes = {}
    for scenario in ("dryness", "sun", "sun12", "breakout"):
        env = environment(bridge, scenario, member_afa.VERSION)
        out = select(env, {}, POLICY["budget"])
        sizes[scenario] = {"uses":len(env["names"]), "start_question":out["question"]["id"],
                           "start_candidates":out["audit"]["candidates"]}
        if scenario != "breakout":
            sizes[scenario].update(count_paths(env))
    totals = {p:dict(exact=sum(r[p]["exact"] for r in cases), questions=sum(len(r[p]["trace"]) for r in cases),
                     unexpected_cases=sum(bool(r[p]["unexpected"]) for r in cases)) for p in policies}
    return dict(catalog_sha256=sha, budget=POLICY["budget"], topics=list(TOPICS), fields=sorted(fields),
                scoped_actions=sorted(actions), starts=sizes, totals=totals, cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.catalog)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(result["totals"], result["starts"])
    for case in result["cases"]:
        if not case["candidate"]["exact"]:
            print(case["case"], case["candidate"])
