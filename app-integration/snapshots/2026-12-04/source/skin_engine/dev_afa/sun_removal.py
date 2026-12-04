"""B-I01. Bind the sunscreen to a confirmed routine, the cleanser to a reported use."""
from ..config_loader import load

RULE = load("sunscreen_removal_review")
CARD = RULE["card"]


def profile(product):
    reviewed = RULE["reviewed_labels"].get(product["id"])
    if reviewed and reviewed["version"] == product.get("version"):
        return reviewed["condition"], reviewed["source"]
    name = product["name"].replace(" ", "").casefold()
    if "워터프루프" in name or "waterproof" in name:
        return "waterproof", None
    if "이지워시" in name or "easywash" in name:
        return "easywash", None
    return "unspecified", None


def message(condition, method):
    if method in ("unused", "unknown", "skipped"):
        return None
    defaults = RULE["default_outcomes"]
    rules = RULE["condition_outcomes"].get(condition, {})
    if method == "matched":
        return defaults["matched"]
    return rules.get(method) or rules.get("default") or defaults.get(method, defaults["other"])


def review(env, answers, remaining, stopped, result):
    products = env["removal_suns"]
    if not products or stopped or env["exceptions"] or env["blocked"] or env["context"].get("discomfort") != "none":
        return result

    def value(key):
        obs = answers.get(key, {})
        return obs.get("value") or obs.get("state")

    def ask(key, text, choices, scope):
        question = dict(id=key, text=text, choices=choices, cards=[CARD], scope=scope)
        audit = {**result["audit"], "candidates":1, "removal_policy":RULE["version"]}
        return {**result, "kind":"ASK", "reason":"sun_removal", "question":question, "audit":audit}

    if len(products) > 1:
        target = value("removal_product")
        if target is None and remaining >= 2:
            return ask("removal_product", "가장 최근 저녁 세안을 기준으로, 그날 바른 선크림 하나를 골라 주세요.",
                       {**{k:p["name"] for k,p in products.items()}, "unused":"바르지 않았어요",
                        "unknown":"기억나지 않아요", "skipped":"건너뛰기"}, None)
        if target not in products:
            if target is not None:
                return {**result, "reason":"sun_removal", "withheld":[*result["withheld"], "이번에는 특정 선크림의 세정 방법을 안내하지 않을게요."]}
            return result
    else:
        target = next(iter(products))
    product = products[target]
    condition, source = profile(product)
    label_key = "removal_label:" + target
    label = value(label_key)
    if condition != "foam_test" and label is None and remaining >= 2:
        return ask(label_key, RULE["label_question"], RULE["label_choices"], target)
    if label in ("face_wash", "special", "plain_water", "oil_required"):
        condition = label
    method_key = "removal_method:" + target
    method = value(method_key)
    if method is None:
        if not remaining:
            return result
        intro = {"foam_test":"폼 클렌저로 한 번 씻는 조건에서 시험한 선크림이에요. ",
                 "waterproof":"워터프루프 표시가 있는 선크림이에요. ",
                 "easywash":"이지워시 표시가 있는 선크림이에요. "}.get(condition, "")
        choices = dict(RULE["method_choices"])
        if condition != "waterproof":
            choices.pop("resistant_label")
        if remaining >= 2:
            choices["milk"] = "클렌징 밀크로 지웠어요"
            choices.pop("milk_label")
        return ask(method_key, intro + "이 선크림을 바른 날 저녁에 실제로 어떻게 지웠나요?",
                   choices, target)
    milk_key = "milk_directions:" + target
    milk_answer = value(milk_key)
    # With only one question left the two milk choices already record the label.
    # Earlier answers can use a shorter menu followed by this targeted question.
    if method == "milk" and (remaining or milk_key in answers) and condition not in ("plain_water", "special", "waterproof", "oil_required"):
        if milk_answer is None:
            return ask(milk_key, "사용한 클렌징 밀크에 선크림을 지울 수 있다고 적혀 있나요?",
                       {"yes":"적혀 있어요", "unknown":"확인하기 어려워요", "skipped":"건너뛰기"}, target)
        if milk_answer == "yes":
            method = "milk_label"
    guidance = message(condition, method)
    if not guidance:
        reason = "이 선크림을 바르지 않은 날이라 세정 방법을 바꿀 필요는 없어요." if method == "unused" else "실제로 어떻게 지웠는지 확인하기 어려워 이번에는 세정 방법 변경을 보류할게요."
        return {**result, "reason":"sun_removal", "withheld":[*result["withheld"], reason]}
    kind, *keys = guidance
    fields = {"sunscreen":product["id"], "version":product.get("version"), "condition":condition,
              "actual_method":method, method_key:answers[method_key]["reference"]}
    if label_key in answers:
        fields[label_key] = answers[label_key]["reference"]
    if milk_key in answers:
        fields[milk_key] = answers[milk_key]["reference"]
    sources = list(env["cards"][CARD]["evidence"]["source_ids"])
    if source:
        sources.append(source)
    fields["removal_policy"] = RULE["version"]
    if condition == "waterproof":
        sources.append(RULE["sources"]["comparison"])
    decision = dict(id=kind+"_sun_removal", card=CARD, fields=fields, target=target, evidence=sources,
                    text=" ".join(RULE["messages"][key] for key in keys))
    return {**result, "kind":"DECIDE", "reason":"sun_removal", "decisions":[*result["decisions"], decision]}
