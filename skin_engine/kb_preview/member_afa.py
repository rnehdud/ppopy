"""Offline environment for the v12 whole-routine session."""
from datetime import date
from functools import lru_cache

from ..dev_afa.decision import TOPICS, RoutineDecision
from ..dev_afa.whole import prepare
from ..dev_afa.breakout import product_context

@lru_cache(maxsize=2)
def _judges(bridge):
    return {name: RoutineDecision(bridge, name) for name in TOPICS}

def _environment(bridge, doc):
    review = doc["afa_review"]
    if review["version"] != "member-whole-afa-v12":
        raise ValueError("This preview supports v12 sessions")
    env = prepare(_judges(bridge), bridge, doc, date.fromisoformat(review["day"]),
                  review_dryness=True, review_removal=True, review_plans=True)
    env.update(explore_unknowns=True, automatic_review=True, selection_defaults=True, removal_label_review=False)
    if review["recent_change_concern"]:
        env["breakout"] = product_context(bridge, doc)
        env["context"] = {**env["context"], "concern": "recent_breakout"}
    return env

def _control(q, env):
    name = env["names"].get(q["scope"])
    return {"path": q["id"], "text": (name + " · " if name else "") + q["text"],
            "options": list(q["choices"]), "labels": {key: label for key, label in q["choices"].items()
                if q["id"] != "breakout_catalog" or not (key.startswith("s") and key != "skipped")}}
