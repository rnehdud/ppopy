"""Local whole-routine planner. No account/network access in the decision function."""
from datetime import datetime
from copy import deepcopy
from . import sun_removal
from .contrast import certify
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


def select(env, answers, remaining, *, stopped=False, limit=None, candidate_order=None):
    """Lexicographic guards, supported action, reachable evidence, acquisition burden.
    No clinical utilities or assumed response probability. A scoped question
    needs a reachable pair of substantive answers with different KB guidance.
    """
    candidates, decisions, holds, routes = {}, [], set(), set()
    ctx = env["context"]
    broad_review = env.get("automatic_review", False) or ctx.get("goal") == "detail"
    recent = ctx.get("concern") == "recent_breakout"
    relevant = {"dryness":{"moisture_timing","moisture_comfort"}, "friction":{"cleansing"},
                "pilling":{"sun_coverage","moisture_comfort"}}.get(ctx.get("concern"), set())
    qs = POLICY["questions"]
    def add(key, q, rank, card, target=None):
        if key in answers: return
        if key not in candidates:
            candidates[key] = dict(id=key,text=q["text"],choices={**q["choices"],**CONFIG["nonanswers"]},
                                   priority=rank,cards=[],scope=target,paths=[])
        cand = candidates[key]
        cand["priority"] = min(cand["priority"],rank)
        if card not in cand["cards"]: cand["cards"].append(card)
        return cand
    def glob(k,rank):
        return add(k, qs[k],rank,qs[k]["card"])
    values = {k:o["value"] if o["state"]=="known" else o["state"] for k,o in answers.items()}
    sims = 0
    fallback = False
    witness = None
    def end(reason,q=None):
        return dict(kind="ASK" if q else "DECIDE" if decisions else "ABSTAIN", reason=reason,
                    question={k:v for k,v in q.items() if k not in ("paths","priority")} if q else None,
                    decisions=decisions, withheld=sorted(holds), audit=dict(candidates=len(candidates),action_candidates=len(routes),
                    simulations=sims,fallback=fallback,contrast=witness), policy=POLICY["version"])
    def action(id_,card,text,refs,scope=None):
        return dict(id=id_,text=text,card=card,fields=refs,target=scope,
                    evidence=env["cards"][card]["evidence"]["source_ids"])
    breakout = recent and "breakout" in env
    if not env["names"] and not breakout:
        holds.add("실제로 사용하는 제품과 회차를 먼저 확인해 주세요.")
        return end("scope")
    prior=env.get("prior")
    if env["eyes"]:
        # The complaint is an observation, independent of whether the catalog
        # classifies the product or the legacy card matched a formulation branch.
        severe,uid,fresh,ref=max(env["eyes"],key=lambda x:(x[2],x[0]))
        if not fresh:
            holds.add("눈 불편에 대한 이전 답이 있어요. 현재 상태를 확인하기 전에는 루틴 변경을 보류해요.")
            return end("safety")
        key="eye:"+uid
        answer="yes" if severe else values.get(key)
        if not answer and prior and prior["kind"]=="eye" and prior["scope"]==[uid]:
            answer=prior["answer"]
        if not answer and remaining and not stopped:
            cand=add(key,dict(text=action_review.EYE,choices={"yes":"있어요","no":"없어요",**CONFIG["nonanswers"]}),0,"B-P06",uid)
            return end("safety_check",cand)
        holds.add(action_review.MESSAGES["eye"].get(answer,action_review.MESSAGES["eye"]["skip"]))
        return end("safety")
    if prior and prior["kind"]=="eye":
        key="eye:"+prior["key"]
        ans=prior["answer"] or values.get(key)
        if prior["question"] and ans is None and remaining and not stopped:
            cand=add(key,dict(text=prior["question"],choices={"yes":"있어요","no":"없어요","skip":"건너뛰기"}),
                     0,"B-P06",prior["scope"][0])
            return end("safety_check",cand)
        holds.add(prior["message"] or action_review.MESSAGES["eye"].get(ans,action_review.MESSAGES["eye"]["skip"]))
        return end("safety")
    guarded = recent or ctx.get("discomfort")=="current"
    if (guarded and env["exceptions"]) or values.get("safety")=="exception":
        holds.add("개별 지시와 안전을 먼저 확인해야 해요. 일반적인 루틴 변경은 보류할게요.")
        return end("safety")
    if guarded and (env["blocked"] or any(base["facts"].get(f,{}).get("value") in ("persistent_pain","persistent_stinging","severe_persistent")
                                          for _,base in env["groups"] for f in ("moisturizing.comfort","skin.eye_stinging"))):
        holds.add("확인된 사용 예외가 있어 일반적인 변경은 보류할게요.")
        return end("safety")
    if breakout:
        from .breakout import evaluate
        result = evaluate(env, answers, remaining, stopped)
        if (env.get("review_removal") and result["reason"] in ("basic_only", "supported_action")
                and not result["question"] and values.get("breakout_focus") in ("contact", "unknown", "done", "mismatch")):
            return sun_removal.review(env, answers, remaining, stopped, result)
        return result
    removal_focus = ctx.get("concern") == "friction" or (ctx.get("concern") == "none" and env.get("planned_water"))
    if env.get("removal_suns") and removal_focus:
        result = sun_removal.review(env, answers, remaining, stopped, end("no_guidance_change"))
        if result["reason"] == "sun_removal":
            return result
    missing_moisture_scope = (env.get("review_dryness") and ctx.get("concern") == "dryness"
                              and not any(judge.role == "moisturizer" for judge, _ in env["groups"]))

    def clarify_moisture_scope():
        # An unclassified or omitted product is not evidence of no moisturizer.
        # Resolve only the routine inventory. Give no dosage or treatment advice.
        field = "moisturizer_in_routine"
        answer = values.get(field)
        if answer is None and remaining and not stopped:
            candidate = add(field, {"text": "평소 얼굴에 보습용으로 쓰는 제품이 있나요?",
                                    "choices": {"listed": "이 루틴에 있어요", "unlisted": "쓰지만 목록에 없어요",
                                                "none": "쓰지 않아요"}}, 1, "B-M01")
            return end("scope", candidate)
        if answer == "unlisted":
            holds.add("쓰고 있는 보습 제품을 ‘내 화장품’에 추가하고, 실제로 쓰는 아침이나 저녁 루틴에 넣어 주세요. 그러면 바르는 순서와 시점을 함께 살펴볼 수 있어요.")
        elif answer == "listed":
            holds.add("루틴에 보습용으로 쓰는 제품이 있다고 답했어요. 제품 정보에서 보습 용도를 확인하지 못해 바르는 양과 시점에 대한 안내는 보류할게요.")
        elif answer == "none":
            holds.add("현재 쓰는 얼굴 보습제가 없다고 답했어요. 이번 점검에는 양이나 바르는 시점을 조정할 보습 제품이 없어요.")
        else:
            holds.add("어떤 제품을 보습에 쓰는지 아직 알 수 없어 보습 방법은 보류할게요.")
        return end("scope")
    if guarded and values.get("safety")!="ordinary" and (recent or relevant or broad_review):
        # If no scoped route can act even after an ordinary answer, this
        # generic guard buys no advice. Eye-specific safety was handled above.
        if not recent and not any(not base["hold"] and (j.topic in relevant or broad_review)
                                  for j,base in env["groups"]):
            if missing_moisture_scope:
                return clarify_moisture_scope()
            holds.add("현재 불편감이 있어 사용 방법 변경은 보류할게요. 따로 받은 진료 지시가 있다면 그 지시를 먼저 따라 주세요.")
            return end("safety")
        if recent and remaining < 2 and "change" not in values and "safety" not in values:
            holds.add("현재 정보만으로 사용 방법 변경을 안내하기 어려워요.")
            return end("budget")
        cand = glob("safety",0)
        holds.add("안전 조건이 확인되기 전에는 루틴 변경을 안내하지 않아요.")
        return end("safety_check", cand if remaining and not stopped else None)
    if recent:
        if values.get('change')=='multiple' and 'multiple_change' not in values:
            candidate=glob('multiple_change',1) if remaining and not stopped else None
            if candidate:return end('multiple_changes',candidate)
            holds.add('여러 사용 변화 중 어떤 변화가 있었는지 확인하지 못했어요.')
        for rule in POLICY["rules"]:
            when=rule["when"]
            rule_values=dict(values)
            if values.get('change')=='multiple':
                chosen=values.get('multiple_change')
                if chosen=='both' and when.get('change') in ('new','frequency'):
                    rule_values['change']=when['change']
                elif chosen in ('new','frequency'):rule_values['change']=chosen
            if any(k in rule_values and rule_values[k]!=v for k,v in when.items()): continue
            routes.add(rule["id"])
            missing=[k for k in when if k not in rule_values]
            if not missing:
                decisions.append(action(rule["id"],rule["card"],rule["text"],{k:answers[k]["reference"] for k in when}))
            elif len(missing)<=remaining and not stopped:
                cand=glob(missing[0],1)
                if cand: cand["paths"].append((rule["id"],len(missing)))
        if not decisions:
            holds.add("어떤 제품이나 사용 변화가 영향을 줬는지는 확인되지 않았어요.")
    if prior and prior["kind"] in ("pair","maintain","cleanse") and not guarded:
        card={"pair":"B-G18","maintain":"B-M02","cleanse":"B-C01"}[prior["kind"]]
        decisions.append(dict(id=prior["kind"],text=prior["body"],card=card,fields={"review":prior["key"]},
                              target=",".join(prior["scope"]),evidence=(
                              env["sources"][card])))
    # Reuse existing cross-use actions only if the whole engine established their evidence.
    # With current discomfort present, do not let this projection bypass scoped safety guards.
    if not guarded:
        for a in env["existing"]:
            if a["bucket"]=="adjust" and a["card_ids"][0] in env["cards"] and not any(a["card_ids"][0]==j.card for j,_ in env["groups"]):
                decisions.append(action(a["action_id"],a["card_ids"][0],a["action"],{o["field"]:o["reference"] for o in a["observations"]},",".join(a["use_ids"])))
    proofs={}
    use_proofs = {}
    ready_uses = {}
    day_interest=set()
    observed_interest=set()
    for judge,base in env["groups"]:
        uid=base["target"]
        facts=dict(base["facts"])
        actual_key='actual_use:'+uid
        probe_use = bool(env.get("explore_unknowns") and uid in env["pending_uses"] and actual_key not in answers)
        if uid in env.get('pending_uses',set()):
            actual=values.get(actual_key)
            if actual!='yes' and not probe_use:
                if judge.topic in relevant or (judge.topic=='sun_reapply' and uid.endswith('~morning')):
                    if actual is None and remaining and not stopped:
                        candidate=add(actual_key,dict(text=env['names'][uid]+'에 이 제품을 실제로 쓰고 있나요?',
                                      choices={'yes':'쓰고 있어요','no':'쓰지 않아요'}),1,judge.card,uid)
                        candidate['paths'].append(('actual_use',1))
                    else:
                        holds.add(env['names'][uid]+'의 실제 사용이 확인되지 않아 해당 사용법 안내는 보류했어요.')
                continue
            if judge.role=='moisturizer':
                facts['method.current_routine']=dict(value='moisturizing_function_used',state='known',
                    source='user_report',reference="hypothetical" if probe_use else answers[actual_key]['reference'])
        for q in judge.questions.values():
            key=uid+"|"+q["field"]
            if key in answers: facts[q["field"]]=answers[key]
        state={**base,"facts":facts}
        snap=judge.inspect(state)
        if snap["hold"] or uid in env["blocked"] or uid in env["exceptions"]:
            holds.add(env["names"][uid]+"의 일반 사용 방법은 보류했어요.")
            continue
        def offer_use(rank, path, cost):
            q = dict(text="최근에도 이 회차에 이 제품을 쓰고 있나요?",
                     choices={"yes":"쓰고 있어요", "no":"쓰지 않아요"})
            c = add(actual_key, q, rank, judge.card, uid)
            c["paths"].append((path, cost))

        if probe_use:
            if snap["decisions"] and remaining and not stopped:
                offer_use(2, uid + "|" + judge.card, 1)
                ready_uses[actual_key] = [d["id"] for d in snap["decisions"]]
        else:
            for d in snap["decisions"]:
                decisions.append({**d,"card":judge.card})
        # A recent change is not itself evidence of friction/dryness or an excuse
        # to interrogate all products. Current automatic review and historical
        # explicit detail requests can inspect otherwise unselected areas.
        signaled={field for rule in judge.rules if rule["status"]=="difference" for field,vals in rule["when"].items()
                  if facts.get(field,{}).get("state")=="known" and facts[field].get("source")=="user_report"
                  and facts[field]["value"] in vals and field in {q["field"] for q in judge.questions.values()}}
        # A confirmed daytime sunscreen makes outdoor exposure a meaningful
        # discriminator even when the user hasn't reported a specific complaint.
        # Registration alone, evening use or a different scope is not evidence.
        daylight=(judge.topic=="sun_reapply" and uid.endswith("~morning") and not guarded)
        detail=broad_review
        focused=judge.topic in relevant
        if not (daylight or focused or signaled or detail or snap["basis"]["confirmed_actions"]):
            continue
        eligible_fields={q["field"] for q in judge.questions.values()}
        for rid,needed in snap["routes"].items():
            cost = len(needed) + int(probe_use)
            if not needed or cost>remaining or any(f not in eligible_fields or facts.get(f,{}).get("state","stale")!="stale" for f in needed):continue
            rule=rid.split(":")[0]
            completion=snap["completions"][rid]
            rule_fields=set(snap["route_fields"][rid])
            outdoor_route=(daylight and "sun.outdoor_time" in rule_fields)
            matched=rule in snap["basis"]["confirmed_actions"]
            if not (focused or detail or matched or signaled.intersection(rule_fields) or outdoor_route):
                continue
            # A report of not reapplying isn't a reason to enumerate every
            # possible activity. Ask about ordinary outdoor exposure first;
            # water/sweat/towel follow only their own signal or a detail request.
            if judge.topic=="sun_reapply" and not (detail or outdoor_route or matched or
                     (signaled-{"sun.reapplication"}).intersection(rule_fields)):continue
            path=uid+"|"+rid
            routes.add(path)
            for key in snap["eligible"]:
                q=judge.questions[key]; f=q["field"]
                if f not in needed:continue
                if outdoor_route and "sun.outdoor_time" in needed and f!="sun.outdoor_time":continue
                # Evidence already supplied and an explicit concern outrank
                # screening. A daytime discriminator precedes broad detail.
                rank=2 if focused or matched or signaled.intersection(rule_fields) else 3 if outdoor_route else 4
                if probe_use:
                    if not stopped:
                        offer_use(rank, path, cost)
                        use_proofs.setdefault(actual_key, []).append(
                            (uid + "|" + f, (judge, state, rid, completion)))
                    continue
                c=add(uid+"|"+f,q,rank,judge.card,uid)
                if c:
                    c["paths"].append((path,len(needed)))
                    proofs.setdefault(c["id"],[]).append((judge,state,rid,completion))
                    if outdoor_route:day_interest.add(c["id"])
                    if outdoor_route and "sun.outdoor_time" in signaled:
                        observed_interest.add((uid,judge.card))
    # Available facts outside the reported concern do not silently end a more
    # relevant inquiry. They remain available even if the user ends it here.
    focus_cards={j.card for j,_ in env["groups"] if j.topic in relevant}
    if recent: focus_cards.update(rule["card"] for rule in POLICY["rules"])
    more_relevant=(focus_cards and decisions and candidates and remaining and not stopped and
                   not any(d["card"] in focus_cards for d in decisions) and
                   any(c["priority"]<=2 and focus_cards.intersection(c["cards"]) for c in candidates.values()))
    if (day_interest and decisions and not guarded and not relevant and
        all(d["id"].startswith("keep") or d["id"]=="maintain" for d in decisions)
        and not any(d["card"]=="B-P03" for d in decisions)):
        more_relevant=True
    # An adjustment for a different product doesn't settle the explicitly
    # reported prolonged exposure. Only defer to a higher-priority safety stop.
    if decisions and observed_interest - {(d["target"],d["card"]) for d in decisions}:
        more_relevant=True
    if decisions and not more_relevant:
        unique={}
        for d in decisions:
            unique.setdefault((d["target"],d["id"]),d)
        decisions[:]=unique.values()
        # No adherence/effect measurements. For equivalent supported adjustments
        # preference is informative only when the user explicitly wants ONE step.
        from ..kb_preview.app_bridge import digest
        changes={(d['id'] if sum(x['id']==d['id'] for x in decisions)==1 else d['id']+':'+digest(d.get('target'))[:12]):d
                 for d in decisions if not d['id'].startswith('keep') and d['id']!='maintain'}
        if ctx.get("goal")=="one_change" and len(changes)>1:
            from ..kb_preview.app_bridge import digest
            key="feasible:"+digest(sorted((d["id"],d["target"]) for d in changes.values()))[:16]
            if values.get(key) in changes:
                decisions[:]=[changes[values[key]]]
            elif key not in values and remaining and not stopped:
                cand=add(key,dict(text="한 가지만 먼저 한다면 어느 쪽이 더 실천하기 편하세요?",
                                  choices={k:v["text"] for k,v in changes.items()}),2,next(iter(changes.values()))["card"])
                cand["cards"]=sorted({d["card"] for d in changes.values()})
                return end("feasibility",cand)
        # Once safety is satisfied prefer a change linked to the reported concern;
        # do not spend a question choosing between compatible already-supported actions.
        decisions.sort(key=lambda d:(d["id"].startswith("keep") or d["id"]=="maintain",
                                    d["card"] not in {j.card for j,_ in env["groups"] if j.topic in relevant}))
        return end("supported_action")
    if stopped or remaining<=0 or not candidates:
        if missing_moisture_scope and not decisions:
            return clarify_moisture_scope()
        if not holds: holds.add("현재 확인한 정보에서 바로 바꿀 사용 방법은 정해지지 않았어요.")
        return end("stop" if stopped else "budget" if remaining<=0 else "insufficient")
    def base_rank(c):
        return (c["priority"],min(n for _,n in c["paths"]),
                ctx.get("concern")=="friction" and not c["id"].endswith("|method.friction"),
                -len(set(a for a,_ in c["paths"])),c["id"])
    limit=POLICY["simulation_limit"] if limit is None else limit
    # Scan every actual use above; certify in priority order. Don't spend
    # two simulations on every duplicate/tied product before choosing one.
    for c in sorted(candidates.values(),key=candidate_order or base_rank):
        if c['id'].startswith('actual_use:'):
            if env.get("explore_unknowns"):
                enabled = ready_uses.get(c["id"])
                conditions = {}
                for field, proof in use_proofs.get(c["id"], []):
                    if enabled:
                        break
                    followup, n, exhausted = certify({"id":field}, [proof], limit-sims)
                    sims += n
                    if followup:
                        enabled = followup["actions"][0]
                        conditions = {**followup["if_also_confirmed"], field.split("|",1)[1]:followup["answers"][0]}
                    elif exhausted:
                        fallback = True
                        break
                if not enabled:
                    if fallback:
                        break
                    continue
                witness = dict(scope=c["scope"], if_also_confirmed=conditions,
                               answers=["yes","no"], actions=[enabled, []])
            return end('actual_use',c)
        if c["scope"] is None:  # exact global action rules (change / contact)
            return end("next",c)
        witness,n,exhausted=certify(c,proofs[c["id"]],limit-sims)
        sims+=n
        if witness:
            return end("next",c)
        if exhausted:
            fallback=True
            break
    if not decisions and not holds:holds.add("현재 확인한 정보에서 바로 바꿀 사용 방법은 정해지지 않았어요.")
    return end("bounded_hold" if fallback else "no_guidance_change")


def dispatch(judges, bridge, state, action, p):
    from uuid import uuid4
    from .store import now
    from ..kb_preview.app_bridge import digest
    from ..kb_preview.app_store import Conflict
    doc=state["current"]
    if (doc is None or not bridge.confirmed(doc) or doc["revision"]!=p.get("draft_revision")
            or doc["portfolio_revision"]!=state["portfolio"]["revision"]):
        raise Conflict("루틴이 달라졌어요. 다시 확인해 주세요.")
    ts=now()
    order = p.get("routine_policy")
    if order is not None:
        from . import use_context
        if order not in use_context.ORDERS:
            raise ValueError("점검 방식을 확인해 주세요.")
    slot = "whole_afa" if order is None else "whole_afa_" + order
    imported={k:(v.get("context"),v.get("answers")) for k,v in state.get("routine_afa_reviews",{}).items()}
    stamp=digest([doc,ts.date().isoformat(),imported,POLICY,{k:v.versions for k,v in judges.items()}])
    if order is not None:
        stamp = digest([stamp, use_context.VERSION, sun_removal.RULE, order])
    s=state.get(slot)
    if not s or s["stamp"]!=stamp:
        if action!="open": raise Conflict("달라진 루틴을 다시 확인해 주세요.")
        s=state[slot]=dict(stamp=stamp,binding=uuid4().hex,revision=0,answers={},controls={},history=[],
                                  receipts={},spent=0,stopped=False)
    env=prepare(judges,bridge,doc,ts.date(),state.get("routine_afa_reviews"),review_dryness=order is not None,
                review_removal=order is not None)
    if order is not None:
        env["explore_unknowns"] = True
        if env["removal_suns"] and env["context"].get("concern") == "recent_breakout":
            from .breakout import product_context
            env["breakout"] = product_context(bridge, doc)
            env["selection_defaults"] = True
        data = use_context.context(bridge, doc, state["portfolio"]["portfolio"], env)
        data["day"] = ts.date().isoformat()
    def step(answers, remaining, stopped):
        if order is not None:
            result = use_context.choose(env, data, answers, remaining, stopped, order)
            return {**result, "policy":use_context.VERSION+"-"+order}
        return select(env,answers,remaining,stopped=stopped)
    def current():
        return step(s["answers"], max(0,POLICY["budget"]-s["spent"]), s["stopped"])
    if action!="open":
        rid=p.get("request_id")
        if not isinstance(rid,str) or not 0<len(rid)<=80 or p.get("binding")!=s["binding"]:raise Conflict("현재 점검을 다시 열어 주세요.")
        op=digest([action,p.get("revision"),p.get("question"),p.get("value")])
        if rid in s["receipts"]:
            if op!=s["receipts"][rid]:raise Conflict("이미 처리된 요청이에요.")
        else:
            if type(p.get("revision")) is not int or p["revision"]!=s["revision"]:raise Conflict("이전 화면의 답변이에요.")
            if action=="stop":s["stopped"]=True
            elif action in ("answer","correct"):
                key=p.get("question"); v=p.get("value")
                q=current()["question"] if action=="answer" else s["controls"].get(key)
                if not q or q["id"]!=key or v not in q["choices"]:raise Conflict("현재 질문과 선택지를 확인해 주세요.")
                if action=="correct" and key=="change" and v!="gear":
                    s["answers"].pop("gear",None);s["controls"].pop("gear",None)
                s["answers"][key]=observation(v,s["revision"]+1,at=ts.isoformat())
                s["controls"][key]=q
                if order is not None:
                    if action == "answer":
                        s["history"].append(key)
                    else:
                        accepted, controls = {}, {}
                        for old in s["history"]:
                            offered = step(accepted, POLICY["budget"]-len(accepted),False)["question"]
                            old_answer = s["answers"].get(old)
                            if offered and offered["id"] == old and old_answer:
                                selected = old_answer["value"] or old_answer["state"]
                                if selected in offered["choices"]:
                                    accepted[old] = old_answer
                                    controls[old] = offered
                        s.update(history=list(accepted), answers=accepted, controls=controls)
                s["spent"]+=int(action=="answer")
                s["stopped"]=False
            else:raise ValueError("Unknown action")
            s["revision"]+=1;s["receipts"][rid]=op
    keys = s["history"] if order is not None else s["controls"]
    return {**current(),"names":env["names"],"controls":[{**s["controls"][k],"value":s["answers"][k]["value"] or s["answers"][k]["state"]}
            for k in keys],"binding":s["binding"],"revision":s["revision"],"spent":s["spent"]}
