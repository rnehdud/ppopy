"""Action-first review of a self-reported breakout, for new member assessments."""
import re
from ..config_loader import load

VERSION = "recent-breakout-care-v1"
AAD = "https://www.aad.org/public/diseases/acne/skin-care/tips"
BASIC = "올라온 부위는 짜거나 문지르지 말고, 세안할 때는 손끝으로 부드럽게 씻어 주세요."
SAFETY = "불편한 부위에 따로 받은 진료 지시가 있거나, 통증이 심하거나 불편이 계속 심해지나요?"
FOCUS = "오늘 쓰는 제품이나 루틴에서 더 살펴볼 점이 있나요?"
CATEGORY = {"cleanser":"세정제", "moisturizer":"보습제", "sunscreen":"자외선차단제",
            "toner":"토너", "serum":"세럼·앰플", "spot":"국소용 제품"}


def product_context(bridge, doc):
    # Use the frozen portfolio/catalog. Picking an owned or searched product
    # identifies it for this review only; it never changes the saved routine.
    rows = sorted(doc["rows"], key=lambda r: r["schedule"] not in ("morning", "evening", "both"))
    owned = {r["id"]: (r, bridge.engine.product(r)) for r in rows}
    return {"owned": owned, "catalog": bridge.engine.catalog}


def label_facts(product):
    facts = product.get("facts", {})
    raw = facts.get("product.instructions_raw", {})
    instructions = raw.get("value") if raw.get("state") == "known" and raw.get("reference") else None
    # Exact, order-preserving disclosure already passed the catalog's
    # identity, provenance hash and single-product gates.
    label = (product.get("ingredient_disclosure") or {}).get("text", "")
    fragrance = facts.get("product.fragrance", {})
    declared = "formula_status" not in product and bool(re.search(r"(?:^|,)\s*(?:향료|fragrance|parfum)\s*(?:,|$)", label, re.I))
    if (fragrance.get("state") == "known" and fragrance.get("value") == "declared_present"
            and fragrance.get("reference") and fragrance.get("derivation", {}).get("validator_passed")):
        declared = True
    return instructions, declared


def evaluate(env, answers, remaining, stopped):
    explore = env.get("explore_unknowns", False)
    values = {k: a.get("value") if a["state"] == "known" else a["state"] for k, a in answers.items()}
    actions, holds = [], []
    def result(reason, question=None):
        return dict(kind="ASK" if question else "DECIDE" if actions else "ABSTAIN", reason=reason,
                    question=question, decisions=actions, withheld=holds, policy="recent-breakout-care-v2" if explore else VERSION,
                    audit=dict(candidates=int(bool(question)), action_candidates=len(actions),
                               simulations=0, fallback=False, contrast=None))
    def ask(key, text, choices, card):
        if not remaining or stopped:
            return result("stop")
        return result("next", dict(id=key, text=text, choices={**choices, "skipped":"건너뛰기"},
                                   cards=[card], scope=None))
    def action(key, card, text, extra=None):
        fields = {"concern":"context.recent_breakout", **{k: a["reference"] for k,a in answers.items()}}
        actions.append(dict(id=key, card=card, text=text, fields={**fields, **(extra or {})}, target=None,
                            evidence=list(env["cards"][card]["evidence"]["source_ids"])))

    safety = values.get("safety")
    if safety != "ordinary":
        if safety is None and remaining and not stopped:
            return ask("safety", SAFETY, {"worsening":"통증이 심하거나 계속 심해져요",
                       "individual":"따로 받은 진료 지시가 있어요", "ordinary":"둘 다 없어요"}, "B-B01")
        holds.append({"worsening":"지금은 제품을 바꾸기보다 피부과 진료를 받아 보세요. 따로 받은 진료 지시가 있다면 그 지시를 따라 주세요.",
                      "individual":"지금은 따로 받은 진료 지시를 먼저 따라 주세요. 사용 중인 제품의 조정은 진료받은 곳에 확인해 주세요."
                      }.get(safety, "통증이 심하거나 불편이 계속 심해지면 피부과에 상담해 주세요. 제품별 조정은 보류할게요."))
        return result("safety")

    action("breakout_basic", "B-C02", BASIC)
    actions[0]["evidence"].append(AAD)
    if env.get("precaution_care"):
        from ..kb_preview.precaution_care import guidance
        actions.extend(guidance(env))
    focus = values.get("breakout_focus")
    if focus is None:
        choices = {"done":"떠오르는 변화가 없어요", "new":"새로 쓰기 시작한 제품이 있어요",
                   "mismatch":"실제 사용 횟수가 등록한 루틴과 달라요", "contact":"같은 곳에 반복해서 쓸려요"}
        if explore:
            choices.update(done="해당하는 게 없어요", multiple="여러 가지가 해당돼요", unknown="잘 모르겠어요")
        return ask("breakout_focus", FOCUS, choices, "B-G07")
    factors = {focus}
    if explore and focus == "multiple":
        combinations = {"new_mismatch":"새 제품과 사용 횟수", "new_contact":"새 제품과 반복되는 쓸림",
                        "mismatch_contact":"사용 횟수와 반복되는 쓸림", "new_mismatch_contact":"세 가지 모두"}
        selected = values.get("breakout_changes")
        if selected is None:
            return ask("breakout_changes", "새로 쓰는 제품, 달라진 사용 횟수, 같은 부위의 쓸림 중 어떤 게 함께 해당되나요?",
                       {**combinations, "unknown":"잘 모르겠어요"}, "B-G07")
        factors = set(selected.split("_")) if selected in combinations else {selected}
    if explore and "unknown" in factors:
        contact = values.get("breakout_contact")
        if contact is None:
            return ask("breakout_contact", "최근 옷이나 마스크, 보호장비가 그 부위에 반복해서 쓸렸나요?",
                       {"yes":"그래요", "no":"그런 적 없어요", "unknown":"잘 모르겠어요"}, "B-L03")
        factors = {"contact"} if contact == "yes" else set()
    if "contact" in factors:
        action("manage_contact", "B-L03", "쓸리는 부위에 닿는 옷이나 보호장비의 위치를 살펴보세요. 젖은 천은 갈거나 말리고, 필요한 보호장비는 계속 착용하세요.")
    if "mismatch" in factors:
        action("edit_current_schedule", "B-G02", "횟수가 다른 제품만 실제로 쓰는 요일이나 아침·저녁에 맞춰 루틴에서 수정해 주세요.")
    if not env.get("review_removal") and env.get("selection_defaults") and "contact" in factors and "new" not in factors:
        # Only inspect an identifiable AM sunscreen and PM cleanser in the confirmed plan.
        owned = env["breakout"]["owned"].values()
        suns = [p for row,p in owned if p.get("category") == "sunscreen" and row["schedule"] in ("morning","both")]
        cleansers = [p for row,p in owned if p.get("category") == "cleanser" and row["schedule"] in ("evening","both")]
        if len(suns) == len(cleansers) == 1:
            field = "sunscreen_removal"
            answer = values.get(field)
            if env.get("removal_label_review"):
                if answer is None and remaining and not stopped:
                    return ask(field, f"아침 선크림은 {suns[0]['name']}, 저녁 세정제는 {cleansers[0]['name']}예요. 선크림을 어떻게 지웠나요?",
                               {"unchecked":"이 클렌저만 썼고 선크림의 제거 방법은 확인하지 않았어요",
                                "different":"선크림에 적힌 제거 방법과 다르게 씻었어요",
                                "followed":"두 제품에 적힌 방법대로 씻었어요",
                                "residue":"표시대로 씻었는데도 남는 느낌이 있었어요",
                                "unused":"실제로는 이 조합을 쓰지 않았어요", "unknown":"잘 모르겠어요"}, "B-I01")
                messages = {
                    "unchecked":"선크림 용기에서 전용 세정제 등 별도 제거 안내가 있는지 먼저 확인해 주세요. 잔여감이 없어도 얼마나 지워졌는지는 알기 어려워요.",
                    "different":"다음에는 선크림에 적힌 제거 방법에 맞춰 세정제를 사용해 주세요.",
                    "residue":"선크림에 별도 제거 안내가 있는지 확인해 주세요. 남는 느낌이 있어도 같은 부위를 세게 문지르거나 선크림 양을 줄이지 마세요.",
                }
                if answer in messages:
                    text = messages[answer]
                    label = load("sunscreen_removal_labels").get(cleansers[0]["id"])
                    if label:
                        text += " " + label["directions"]
                    action("review_removal_directions", "B-I01", text,
                           {"sunscreen":suns[0]["id"], "cleanser":cleansers[0]["id"]})
                    if label:
                        actions[-1]["evidence"].append(label["source"])
                elif answer in ("followed", "unknown"):
                    holds.append("두 제품을 함께 썼을 때의 제거 정도는 확인되지 않았어요. 지금 정보만으로 세안 횟수를 늘리도록 권하기는 어려워요.")
            elif answer is None and remaining and not stopped:
                return ask(field, f"{suns[0]['name']}을 바른 날, 저녁에 {cleansers[0]['name']}로 세안할 때 어땠나요?",
                           {"residue":"사용법대로 씻어도 남는 느낌이 있었어요", "ordinary":"지우는 데 어려움이 없었어요",
                            "unused":"실제로는 이 조합을 쓰지 않았어요", "unknown":"잘 모르겠어요"}, "B-I01")
            elif answer == "residue":
                action("review_removal_directions", "B-I01",
                       "선크림에 적힌 제거 방법과 클렌저 사용법을 함께 확인해 주세요. 지우기 어렵다는 이유로 선크림 양을 줄이거나 같은 부위를 세게 문지르지 마세요.",
                       {"sunscreen":suns[0]["id"], "cleanser":cleansers[0]["id"]})
    if "new" not in factors:
        return result("basic_only" if focus == "done" else "supported_action")
    if focus == "multiple":
        rule = next(rule for rule in load("dev_whole_routine_afa")["rules"] if rule["id"] == "separate_new_changes")
        action(rule["id"], rule["card"], rule["text"])

    owned, catalog = env["breakout"]["owned"], env["breakout"]["catalog"]
    selected = values.get("breakout_product")
    if selected is None:
        # Identifying a product with the last answer can deliver its verified
        # directions. A preference, reaction or catalog lookup needs another turn.
        if explore and remaining == 1 and not any(label_facts(p)[0] for _,p in owned.values()):
            return result("no_guidance_change")
        choices = {key: p["name"] + (" · 현재 루틴" if row["schedule"] in ("morning","evening","both") else " · 보유 목록")
                   for key,(row,p) in owned.items()}
        return ask("breakout_product", "어떤 제품을 새로 쓰기 시작했나요?", {**choices, "other":"등록하지 않은 제품 찾기"}, "B-G12")
    row, product = owned.get(selected, (None, None))
    if selected == "other":
        # Keys are short, stable within the catalog bound to this review.
        original = sorted((pid, p) for pid, p in catalog.items() if not pid.startswith("SHEET-"))
        options = {f"p{i}": p for i, (_, p) in enumerate(original) if p["kind"] != "synthetic"}
        options.update({"s" + p["version"][:16]: p for pid, p in catalog.items() if pid.startswith("SHEET-")})
        key = values.get("breakout_catalog")
        if key is None:
            return ask("breakout_catalog", "새로 쓰기 시작한 제품을 찾아 주세요.",
                       {k:p["name"] for k,p in options.items()}, "B-G12")
        product = options.get(key)
    if product is None:
        return result("basic_only")

    name = product["name"]
    evidence = {"product": product["id"], "version":product.get("version")}
    category = CATEGORY.get(product.get("category"))
    if not category:
        category = next((CATEGORY[r] for r in product["roles"] if r in CATEGORY), None)
    instructions, fragrance = label_facts(product)
    if fragrance and not env.get("precaution_care"):
        action("selected_fragrance_label", "B-G01",
               f"{name}의 전성분에 향료가 표시돼 있어요. 이 표시만으로 이번 트러블의 원인을 알 수는 없어요.", evidence)
    if instructions:
        action("selected_label", "B-G03", f"{name}의 표시 사용법을 확인했어요. “{instructions}”", evidence)
    if fragrance and env.get("selection_defaults") and not env.get("precaution_care"):
        action("prefer_fragrance_free_next", "B-G01",
               "다음 제품을 고를 때는 용도와 사용 조건이 비슷하면 무향료 표시가 확인된 제품을 먼저 살펴보세요.", evidence)
    elif fragrance and not env.get("precaution_care") and env["context"].get("discomfort") != "current":
        known = values.get("avoid_fragrance:"+selected)
        if known is None and remaining and not stopped:
            return ask("avoid_fragrance:"+selected, f"{name}의 전성분에 향료가 표시돼 있어요. 평소 향료를 피해서 제품을 고르나요?",
                       {"yes":"피하고 있어요", "no":"따로 피하지 않아요"}, "B-G01")
        if known == "yes":
            action("respect_fragrance_preference", "B-G01", f"{name}에는 향료가 표시돼 있어요. 평소 향료를 피한다면 이 제품을 고를 때 그 기준을 적용해 주세요.", evidence)
    if env["context"].get("discomfort") == "current":
        # A general symptom is not a reaction to this particular product.
        key = "product_comfort:" + selected
        reaction = values.get(key)
        confirmed_no = row is not None and row.get("answers", {}).get("discomfort") == "none" and all(
            event.get("discomfort", "none") == "none" for event in row.get("event_answers", {}).values()
        )
        if reaction is None and not confirmed_no and remaining and not stopped:
            return ask(key, f"{name}을 쓰는 동안이나 그 뒤에, 바른 부위가 반복해서 따갑거나 가려웠나요?",
                       {"yes":"반복해서 느꼈어요", "no":"그런 적은 없어요"}, "B-G07")
        if reaction == "yes":
            message = f"따갑거나 가려웠던 부위에는 {name} 사용을 잠시 쉬어 보세요. 불편이 계속되면 피부과에 상담해 주세요."
            if category == "자외선차단제":
                message += " 그동안 모자와 그늘 등으로 자외선 차단은 이어가세요."
            action("pause_uncomfortable_cosmetic", "B-G07", message, evidence)
            return result("supported_action")
    if not instructions and not any(a["id"] in ("respect_fragrance_preference", "prefer_fragrance_free_next") for a in actions):
        use = f" 분류는 {category}예요." if category else ""
        holds.append(f"{name}을 살펴봤어요.{use} 확인된 표시 용법이 없어 이 제품의 사용 횟수를 바꾸도록 권할 근거는 부족해요.")
    return result("supported_action")
