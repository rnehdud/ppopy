"""Supplement a completed routine decision using declared weekly coverage and current answers."""
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ..config_loader import load
from . import member_focused_questions as focus
from .app_bridge import digest

POLICY = load("member_weekly_moisture")
USE = "routine.weekly_moisturizer_use"
COMFORT = "routine.weekly_unmoisturized_comfort"


@lru_cache(maxsize=4)
def binding(*, legacy=False, explicit_legacy=False, compact_legacy=False):
    if legacy:
        policy = {k: v for k, v in POLICY.items() if k not in ("explicit_days", "compact_days", "binary_use")}
        return digest([policy, "f658f0e2f1ea0ffc09c89caec08540733d765179447f5662910012939245fcbc"])
    if explicit_legacy:
        return digest([{k: v for k, v in POLICY.items() if k not in ("compact_days", "binary_use")},
                       "f96f6c6921c44f519f308b2a8a5118e63b490a4f50d3674ddc9496ed021da1e3"])
    if compact_legacy:
        return digest([{k: v for k, v in POLICY.items() if k != "binary_use"},
                       "3e424cf677ed25f0f70f0502272fc6d34c850707f0bb7e0b042ac9b803fc035c"])
    return digest([POLICY, sha256(Path(__file__).read_bytes()).hexdigest()])


def schedule(doc, catalog, *, explicit=False, compact=False):
    origins = doc.get("routine_source", {}).get("rows", {})
    days = set()
    for row in doc["rows"]:
        product = catalog.get(row["product_id"], {})
        if (row["site"] != "face" or product.get("category") not in ("moisturizer", "cream", "lotion")):
            continue
        origin = origins.get(row["id"])
        if (not origin or origin.get("invalidated") or origin["product_id"] != row["product_id"]
                or origin["projected_frequency"] != row["frequency"]):
            return None
        plan = origin.get("weekly_plan") or {}
        if plan.get("mode") in ("weekdays", "daily"):
            days.update(plan["am"])
            days.update(plan["pm"])
        elif plan.get("mode") == "as_needed" or origin["frequency"] != "0" or row["schedule"] != "not_used":
            # Flexible or unspecified days cannot establish a gap in the union.
            return None
    if 0 < len(days) < 7:
        if compact:
            if len(days) <= 3:
                covered = "·".join(POLICY["days"][i - 1] for i in sorted(days)) + "요일"
                return {"missing": covered + "을 제외한 날", "compact": True}
            missing = "·".join(POLICY["days"][i - 1] for i in range(1, 8) if i not in days) + "요일"
            return {"missing": missing, "compact": True}
        if explicit:
            return {"missing": "·".join(POLICY["days"][i - 1] for i in range(1, 8) if i not in days) + "요일"}
        return POLICY["days"][next(iter(days)) - 1] + "요일" if len(days) == 1 else f"주 {len(days)}일"
    return None


def eligible(env):
    return (env.get("weekly_moisture") and env["context"].get("discomfort") == "none"
            and env["context"].get("concern") != "recent_breakout"
            and not any(env.get(k) for k in ("blocked", "exceptions", "eyes", "prior", "memory_risks",
                                              "blocked_prior_instructions")))


def extend(view, env, answers):
    ordinary_close = (view.withheld == [focus.POLICY["no_change"]] and answers
                      and all(f.get("state") == "known" for f in answers.values()))
    if (not eligible(env) or view.global_safety_rule or not (ordinary_close or view.actions and not view.withheld)
            or any(q.eligible for q in view.questions.values())):
        return view
    use = focus.value(answers, USE)
    if env.get("weekly_moisture_binary"):
        if use is not None:
            return view
        spec = POLICY["binary_use"]
        question = focus.pending(USE, spec["text"].format(**env["weekly_moisture"]),
                                 spec["choices"], card=POLICY["card"], versions=view.versions)
        question.questions[USE] = replace(question.questions[USE], choices=spec["choices"])
        view.questions.update(question.questions)
        view.targets[USE] = replace(question.targets[USE], obligation="OPTIONAL", tier=2)
        return view
    if use is None:
        key, spec = USE, POLICY["use"]
    elif use in ("sometimes", "none"):
        comfort = focus.value(answers, COMFORT)
        if comfort is None:
            key, spec = COMFORT, POLICY["comfort"]
        elif comfort == "tight":
            card = POLICY["card"]
            action = dict(id="moisturize_after_uncovered_wash", card=card, target=None,
                          fields={USE: USE, COMFORT: COMFORT},
                          evidence=env["cards"][card]["evidence"]["source_ids"], text=POLICY["action"])
            supplement = focus.terminal(env, view.versions, actions=[action])
            view.actions.append(action)
            view.targets.update(supplement.targets)
            if view.plan:
                # An independent action has no shared units or prerequisites with the primary plan.
                for field in ("required_intents", "selected_bundle_refs", "assignments", "presentation",
                              "editable_actions", "blocked", "declined", "problems"):
                    view.plan.setdefault(field, []).extend(supplement.plan[field])
                for field in ("burden_by_execution_unit", "bundle_burden_profiles"):
                    view.plan.setdefault(field, {}).update(supplement.plan[field])
                if supplement.plan["status"] != "READY" and view.plan.get("status") == "READY":
                    view.plan["status"] = supplement.plan["status"]
            return view
        else:
            return view
    else:
        return view
    if isinstance(env["weekly_moisture"], dict):
        spec = POLICY["compact_days" if env["weekly_moisture"].get("compact") else "explicit_days"]["use" if key == USE else "comfort"]
        params = env["weekly_moisture"]
    else:
        params = {"schedule": env["weekly_moisture"]}
    text = spec["text"].format(**params)
    choices = {value: label.format(**params) for value, label in spec["choices"].items()}
    supplement = focus.pending(key, text, choices,
                               card=POLICY["card"], versions=view.versions)
    view.questions.update(supplement.questions)
    view.targets[key] = replace(supplement.targets[key], obligation="OPTIONAL", tier=2)
    return view


def snapshot(env, answers, **kwargs):
    return extend(focus.snapshot(env, answers, **kwargs), env, answers)


def select(env, answers, *, policy=None, budget=None, stopped=False, prior_omissions=(), versions=None):
    return focus.result(snapshot(env, answers, policy=policy, versions=versions),
                        policy, budget, stopped, prior_omissions)
