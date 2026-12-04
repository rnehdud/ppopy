"""Development planner for weekly intentions, actual co-use and product condition."""
from itertools import combinations

from ..kb_preview.engine import scoped_request
from ..kb_preview.onboarding import stage
from .whole import POLICY, select as select_topics
from .decision import TOPICS

VERSION = "routine-use-context-v1"
ORDERS = ("adaptive", "fixed")
NONANSWERS = {"unknown": "잘 모르겠어요", "skipped": "건너뛰기"}
QUALITY = {
    "expired": ("표시된 사용기한이 지났어요", "storage.expiry", "confirmed_expired"),
    "pao": ("개봉 후 표시된 사용기간이 지났어요", "storage.pao", "confirmed_exceeded"),
    "separation": ("전에는 없던 분리가 생겼어요", "storage.sensory_change", "new_separation"),
    "texture": ("질감이 전과 달라졌어요", "storage.sensory_change", "new_texture"),
    "color": ("색이 전과 달라졌어요", "storage.sensory_change", "new_color"),
    "odor_texture": ("냄새와 질감이 함께 달라졌어요", "storage.sensory_change", "new_odor_and_texture"),
}
MODES = {"sequential":"같은 부위에 차례로 발랐어요", "palm_mix":"손에서 섞어 발랐어요",
         "container_mix":"한 용기에 섞어서 썼어요", "apart":"따로 썼거나 하나 이상 쓰지 않았어요"}
FIXED_FIELDS = list(dict.fromkeys(topic["questions"][key]["field"]
                        for topic in TOPICS.values() for key in topic["fixed_order"]))


def fixed_topic_order(candidate):
    field = candidate["id"].split("|")[-1]
    position = FIXED_FIELDS.index(field) if field in FIXED_FIELDS else -1
    return candidate["scope"] or "", position, candidate["id"]


def context(bridge, doc, portfolio, env):
    """Use only the confirmed draft and its matching portfolio revision."""
    uses = bridge.evaluate(doc)["engine_input"]["uses"]
    plans = portfolio.get("weekly_plans", {})
    scoped = {}
    counts = {}
    by_product = {bridge.portfolio_product_id(item):item["id"] for item in portfolio["products"]}
    by_use = {use["id"]:use for use in uses}
    edited = {event["path"] for event in doc.get("history", [])}
    for row in doc["rows"]:
        plan = plans.get(by_product.get(row["product_id"]), {})
        for period, slot in (("morning","am"), ("evening","pm")):
            uid = row["id"] + "~" + period
            use = by_use.get(uid)
            if (not use and plan.get(slot) and "rows."+row["id"]+".schedule" not in edited
                    and bridge.known(row,"product_id")):
                product = bridge.engine.product(row)
                if period=="morning" and doc["morning_water_only"] and stage(product)=="cleanse":
                    continue
                use = dict(id=uid, product_id=row["product_id"], temporary_name=row.get("temporary_name"),
                           site=row["site"] if bridge.known(row,"site") else "unknown",
                           **{**row.get("answers",{}), **row.get("event_answers",{}).get(period,{})})
                env["names"][uid] = product["name"] + (" · 아침" if period=="morning" else " · 저녁")
            if not use or uid not in env["names"]:
                continue
            scoped[uid] = dict(use, session=period)
            if plan.get("mode") in ("daily","weekdays") and plan[slot]:
                counts[uid] = len(plan[slot])
    # One counterfactual batch identifies pairs with reviewed role/label rules.
    # Neither these session assignments nor any hypothetical guidance are stored.
    request = {"project":"Poppy","mode":"development_preview","name":"예정 루틴","uses":list(scoped.values())}
    paired = {tuple(r["scope"]) for r in bridge.engine.evaluate(request)["results"]
              if r["action"] == "pair" and r["comparison_status"] == "difference"}
    return dict(bridge=bridge, uses=scoped, counts=counts, reviewed=paired, observations=doc.get("app_observations",{}))


def pair_result(engine, uses, pair, mode):
    records = [dict(uses[k], mode=mode, site="face") for k in pair]
    for rec in records:
        rec.pop("mix_group", None)
        if mode in ("palm_mix", "container_mix"):
            rec["mix_group"] = "confirmed_pair"
    result = engine.evaluate(dict(project="Poppy",mode="development_preview",name="확인한 조합",uses=records))
    wanted = "pair" if mode == "sequential" else "mix"
    return next((r for r in result["results"] if set(r["scope"]) == set(pair)
                 and r["action"] == wanted and r["comparison_status"] == "difference"), None)


def choose(env, data, answers, remaining, stopped, order):
    uses, engine = data["uses"], data["bridge"].engine
    names = env["names"]
    values = {k:a["value"] if a["state"]=="known" else a["state"] for k,a in answers.items()}
    options = []
    proofs = {}
    actions, holds = [], []
    def end(reason, question=None):
        return dict(kind="ASK" if question else "DECIDE" if actions else "ABSTAIN", reason=reason,
                    question=question, decisions=actions, withheld=holds, policy=VERSION+"-"+order,
                    audit=dict(candidates=len(options), fallback=False))
    def offer(key, text, choices, scope, card, cost, rank, fixed):
        if key in answers or stopped or cost > remaining:
            return
        q = dict(id=key,text=text,choices={**choices,**NONANSWERS},scope=scope,cards=[card])
        options.append((rank, fixed, q))
    def ask():
        rank = 0 if order == "adaptive" else 1
        for _,_,q in sorted(options,key=lambda item:item[rank]):
            key = q["id"]
            if key in proofs:
                pair, modes = proofs[key]
                # Certify the chosen question against the same KB that will
                # judge its real answer. Nothing hypothetical enters answers.
                for mode in modes:
                    row = pair_result(engine, uses, pair, mode)
                    if row and row["sources"]:
                        result = end("next", q)
                        result["audit"]["contrast"] = dict(answers=[mode,"apart"],
                            if_confirmed="ordinary",card=row["card_id"],scope=list(pair))
                        return result
                continue
            return end("next", q)
        if not actions and not holds:
            holds.append("확인한 답에서 바로 바꿀 사용 방법을 찾지 못했어요.")
        return end("stop" if stopped else "budget" if not remaining else "insufficient")
    def add_action(key, text, card, target, fields, sources):
        actions.append(dict(id=key,text=text,card=card,target=target,fields=fields,evidence=sources))

    # These whole-routine safety signals already have a dedicated outcome.
    if env["eyes"] or (env["prior"] or {}).get("kind") == "eye":
        return select_topics(env, answers, remaining, stopped=stopped)
    if env["exceptions"] or env["blocked"]:
        holds.append("확인된 개별 지시나 사용 예외가 있어 일반적인 변경은 보류할게요.")
        return end("safety")
    # A fresh observed quality exception, including one entered before this review,
    # takes precedence over a method recommendation. Old observations aren't fresh answers.
    targets = {}
    for uid in uses:
        targets.setdefault(uid.split("~")[0], uid)
    flagged = values.get("quality_product")
    quality_field = "quality_detail:" + str(flagged)
    condition = QUALITY.get(values.get(quality_field))
    observed = None
    for uid, facts in data["observations"].items():
        if uid not in uses:
            continue
        for _, field, value in QUALITY.values():
            obs = facts.get(field,{})
            if (obs.get("state")=="known" and obs.get("value")==value and obs.get("reference")
                    and str(obs.get("observed_at",""))[:10] == data["day"]):
                observed = (uid, field, obs)
                break
        if observed:
            break
    if observed or condition:
        if observed:
            target, field, fact = observed
        else:
            target, field = targets[flagged], condition[1]
            fact = {**answers[quality_field], "value":condition[2]}
        row = engine.legacy.evaluate(scoped_request({field:fact},["B-G11"],target,"face"))["results"][0]
        if row["comparison_status"] == "exception":
            label = next(text for text,f,v in QUALITY.values() if f==field and v==fact["value"])
            holds.append(names[target].rsplit(" · ",1)[0]+"에 대해 ‘"+label+"’라고 확인했어요. 제품 상태와 표시를 먼저 확인해 주세요. 이 제품의 사용 방법 변경은 보류할게요.")
            out = end("quality_hold")
            out["hold_evidence"] = dict(target=target, card="B-G11", field=field, reference=fact["reference"],
                                        evidence=[s["id"] for s in row["sources"]])
            return out

    # A calendared pair in the underlying evaluator is a hypothesis until
    # actual co-use has been confirmed by the person.
    scoped_env = {**env, "existing":[a for a in env["existing"] if len(a["use_ids"])==1]}
    if (env["prior"] or {}).get("kind")=="pair":
        scoped_env["prior"] = None
    topic = select_topics(scoped_env, answers, remaining, stopped=stopped,
                          candidate_order=fixed_topic_order if order=="fixed" else None)
    if env["context"].get("concern") == "recent_breakout" and (
        topic["question"] or topic["decisions"] or values.get("safety") != "ordinary"
    ):
        return topic
    if not uses:
        return topic
    if env["context"].get("discomfort") != "none" and values.get("safety") != "ordinary":
        safety = POLICY["questions"]["safety"]
        offer("safety",safety["text"],safety["choices"],None,safety["card"],1,(0,), (0,))
        holds.append("불편감과 별도 지시를 확인하기 전에는 제품 사용 변경을 보류할게요.")
        return ask()
    if flagged in targets and quality_field not in values:
        offer(quality_field,"이 제품에 어떤 점이 확인됐나요?",{**{k:v[0] for k,v in QUALITY.items()},
              "old":"오래 보관했지만 위 변화나 기한 초과는 확인되지 않았어요"},targets[flagged],"B-G11",1,(0,), (0,))
        holds.append("제품 상태를 확인할 때까지 사용 방법 변경은 보류할게요.")
        return ask()
    if flagged in targets and values.get(quality_field) in NONANSWERS:
        holds.append(names[targets[flagged]].rsplit(" · ",1)[0]+"의 상태를 확인하기 어려워 사용 방법 변경은 보류할게요.")
        return end("quality_unresolved")

    if topic["reason"] == "sun_removal":
        return topic

    # Preserve a focused skin/sun inquiry; once it has no actionable path, the
    # other domains can use the remaining budget. Never promote an inferred pair.
    if (env["context"].get("concern") in ("friction","dryness") or
        not data["reviewed"] and any(j.topic=="sun_reapply" for j,_ in env["groups"])):
        if topic["question"] or any("|" in key or key.startswith("actual_use:") for key in answers) or (topic["decisions"] and all(d["card"] not in ("B-G04","B-G13","B-G14","B-G15","B-G16","B-G18")
                                                           for d in topic["decisions"])):
            return topic
    offer("quality_product","사용기한이나 개봉 후 기간, 내용물의 변화가 신경 쓰이는 제품이 있나요? 있다면 하나를 골라 주세요.",
          {**{rid:names[uid].rsplit(" · ",1)[0] for rid,uid in targets.items()}, "none":"해당하는 제품이 없어요"},
          None,"B-G11",2,(0,), (0,))

    # A single scope choice can route the remaining budget to the last
    # registered product too. When a person cannot recall a discrepancy, a
    # concrete day count can still be easier to answer than a comparison.
    day_target = values.get("days_target")
    if len(uses)>1 and day_target is None:
        offer("days_target","최근 7일에 예정한 사용 일수와 달랐던 제품·시간대가 있었나요? 하나를 골라 주세요.",
              {**{k:names[k]+(f" · 예정 주 {n}일" if (n:=data["counts"].get(k)) else "")
                  for k in uses},"none":"모두 예정대로 썼어요"},None,"B-G02",1,(3,), (1,))
    for pos,uid in enumerate(uses):
        if day_target == "none" or day_target in uses and uid != day_target:
            continue
        if day_target == "skipped" or len(uses)>1 and day_target is None:
            continue
        key = "days:"+uid
        planned = data["counts"].get(uid)
        if planned is None:
            choices = {"changed":"평소 계획과 달랐어요","same":"계획대로 썼어요","unset":"정한 횟수가 없어요"}
            prompt = "최근 7일 이 회차에 사용한 횟수는 평소 계획과 같았나요?"
        else:
            choices = {str(n):str(n)+"일" for n in range(8)}
            prompt = f"예정은 주 {planned}일이에요. 최근 7일 이 회차에 실제로 며칠 썼나요?"
        val = values.get(key)
        count_known = planned is not None and val in choices
        reported_difference = (uid == day_target and not count_known and
                               (planned is None or not remaining or stopped or key in answers))
        if val == "changed" or reported_difference or count_known and int(val) != planned:
            text = (f"예정은 주 {planned}일이고 최근 사용은 {val}일이었어요. " if count_known
                    else "예정과 실제 사용 횟수가 달랐다고 답했어요. ")
            ref_key = "days_target" if reported_difference else key
            unused = count_known and val == "0"
            guidance = ("이번 회차에서 쓰지 않은 제품으로 기록하고, 예정 루틴에 계속 둘지 확인해 주세요." if unused
                        else "이 제품의 예정 횟수와 실제 사용 기록을 비교해 주세요.")
            add_action("review_unused_slot" if unused else "review_actual_frequency",text+guidance,
                       "B-G02",uid,{ref_key:answers[ref_key]["reference"]},env["cards"]["B-G02"]["evidence"]["source_ids"])
        rank = 1 if uid == day_target else 3 if planned is not None else 5
        offer(key,prompt,choices,uid,"B-G02",1,(rank,pos),(1,pos))

    for pos,pair in enumerate(combinations(uses,2)):
        first, second = (uses[k] for k in pair)
        if (first["session"]!=second["session"] or first["site"]!="face" or second["site"]!="face"
                or first["product_id"]==second["product_id"] or any(values.get("days:"+k)=="0" for k in pair)):
            continue
        if any(u.get("instruction")=="individual_plan" or u.get("discomfort")=="current"
               or u.get("co_use") in ("no","skipped","conflicting") for u in (first,second)):
            continue
        key = "pair:" + ",".join(pair)
        mode = values.get(key)
        # Do not re-ask an already explicit mixed group; do not infer actual
        # same-area co-use from the calendar, order or a product's brand.
        if mode is None and first.get("mix_group") and first.get("mix_group")==second.get("mix_group") and first.get("mode")==second.get("mode"):
            mode = first.get("mode")
        if mode in ("sequential","palm_mix","container_mix"):
            guard = "label:" + ",".join(pair) + ":" + mode
            row = pair_result(engine, uses, pair, mode)
            if row:
                applicable = values.get(guard)
                if applicable=="ordinary":
                    add_action("method_"+row["card_id"]+"_"+mode,row["text"],row["card_id"],",".join(pair),
                               {key:answers.get(key,{}).get("reference","confirmed_draft_mix"),
                                guard:answers[guard]["reference"]},[s["id"] for s in row["sources"]])
                elif applicable is None:
                    offer(guard,"두 제품을 함께 쓸 때 불편했거나, 함께 사용하는 방법에 대한 별도 표시·진료 지시가 있나요?",
                          {"ordinary":"둘 다 없어요","special":"불편했거나 별도 지시가 있어요"},None,row["card_id"],1,(1,), (0,1))
                if applicable != "ordinary":
                    holds.append("불편감이나 별도 지시가 있어 두 제품의 일반적인 병용 변경은 보류할게요."
                                 if applicable == "special" else "두 제품의 불편감과 별도 사용 지시를 확인하기 전에는 병용 변경을 보류할게요.")
                    question = next((q for _,_,q in options if q["id"]==guard), None)
                    return end("method_guard", question)
        if mode is not None:
            continue
        reviewed = pair in data["reviewed"] or pair[::-1] in data["reviewed"]
        proofs[key] = (pair, ("sequential","palm_mix","container_mix") if reviewed else ("palm_mix","container_mix"))
        offer(key,f"{names[pair[0]]} / {names[pair[1]]} — 최근 이 두 제품을 얼굴의 같은 부위에 어떻게 썼나요?",
              MODES,None,"B-G04",2,(2 if reviewed else 4,pos),(2,not reviewed,pos))
    if actions:
        return end("supported_action")
    return ask()
