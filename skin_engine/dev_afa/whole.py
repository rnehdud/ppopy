"""Local whole-routine planner. No account/network access in the decision function."""
from datetime import datetime
from copy import deepcopy
from . import sun_removal
from ..kb_preview import action_review
from .decision import CONFIG, observation, scoped_state
from ..config_loader import load
from ..kb_preview.behavior_guidance_v1 import project

POLICY = load("dev_whole_routine_afa")
if POLICY["production_enabled"] is not False:
    raise ValueError("Development only")


def development_bridge(bridge):
    from copy import copy
    local=copy(bridge)
    old=bridge.context_options
    local.context_options={**old,"concern":[*old["concern"],"recent_breakout"],"goal":[*old["goal"],"one_change"]}
    return local


def prepare(judges, bridge, doc, today, previous=None, *, review_dryness=False, review_removal=False, review_plans=False):
    out = bridge.evaluate(doc)
    groups, names, exceptions, eyes = [], {}, [], []
    pending_uses = set()
    removal_suns = {}
    seen_suns = set()
    planned_water = False
    plan_uses = {}
    if review_dryness:
        # The displayed AM/PM scope survives an unknown historic day count.
        # This is an address for a question, never evidence of actual co-use.
        out = deepcopy(out)
        rows_by_id = {r['id']: r for r in doc['rows']}
        for use in out['engine_input']['uses']:
            row = rows_by_id[use['id'].split('~')[0]]
            period = use['id'].split('~')[-1]
            if use['session'] == 'unknown' and period in ('morning','evening') and bridge.known(row,'schedule'):
                use['session'] = period
                pending_uses.add(use['id'])
    for use in out["engine_input"]["uses"]:
        if use["session"] not in ("morning", "evening"):
            continue
        product = bridge.engine.product(use)
        uid = use["id"]
        if review_plans:
            plan_uses[uid] = (use, product)
        names[uid] = product["name"] + (" · 아침" if use["session"] == "morning" else " · 저녁")
        if use.get("instruction") in ("individual_plan", "conflicting") or use.get("discomfort") == "conflicting":
            exceptions.append(uid)
        obs=doc.get("app_observations",{}).get(uid,{}).get("skin.eye_stinging",{})
        if obs.get("state")=="known" and obs.get("value") in ("recurrent","severe_persistent"):
            current=bool(obs.get("observed_at")) and datetime.fromisoformat(obs["observed_at"]).date()==today
            eyes.append((obs["value"]=="severe_persistent",uid,current,obs.get("reference")))
        if product.get("kind")=="actual_public_label" and use.get("label_match")!="yes":
            continue
        if review_removal and product.get("kind") in ("public_catalog_record", "actual_public_label") and use.get("site") in ("face", "unknown"):
            if "sunscreen" in product["roles"] and product["id"] not in seen_suns:
                seen_suns.add(product["id"])
                removal_suns[uid] = product
            if use["session"] == "evening" and "cleanser" in product["roles"]:
                planned_water |= "클렌징워터" in product["name"].replace(" ", "")
        for role in sorted(set(j.role for j in judges.values()).intersection(product["roles"])):
            base = scoped_state(bridge, doc, uid, role, evaluated=out,
                                check_discomfort_with_product=((review_dryness and role == "moisturizer"
                                                               and out["context"].get("concern") == "dryness")
                                                               or (review_plans and use.get("discomfort") == "none")))
            if uid in pending_uses:
                base['facts'].pop('method.current_routine',None)
            for obs in base["facts"].values():
                if (obs.get("source") == "user_report" and obs.get("observed_at")
                        and datetime.fromisoformat(obs["observed_at"]).date() != today):
                    obs["state"] = "stale"
            saved=(previous or {}).get(uid if role=="cleanser" else uid+":"+role,{})
            if saved:
                from .store import scope_stamp
                if saved.get("context")==scope_stamp(uid,doc,base,judges,role,today):
                    base["facts"].update(saved["answers"])
            groups.extend((j, base) for j in judges.values() if j.role == role)
    blocked = {uid for row in out["results"] if row["comparison_status"] in ("exception","conflicting")
               for uid in row["scope"] if uid in names}
    existing = [a for a in project(out) if set(a["use_ids"]) <= names.keys() and not blocked.intersection(a["use_ids"])]
    sources={r["card_id"]:list(dict.fromkeys(s["id"] for s in r["sources"] if s.get("id"))) for r in out["results"]}
    return dict(plan_uses=plan_uses, review_removal=review_removal, removal_suns=removal_suns, planned_water=planned_water,
                review_dryness=review_dryness, pending_uses=pending_uses, eyes=eyes,sources=sources,groups=groups, names=names, context=out["context"], exceptions=exceptions, blocked=blocked,
                prior=action_review.presentation(doc,out), existing=existing, cards=bridge.engine.legacy.cards)
