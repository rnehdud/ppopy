"""Finite B-I01 relation witnesses, not simulated users or response probabilities.

Only the existing label/method table is joined with explicit execution metadata.
Nonanswers cannot witness a difference. Costs still belong to the question
registry; these records neither estimate savings nor create cleansing advice.
"""
from ..config_loader import load
from ..kb_preview.app_bridge import digest
from . import sun_removal

NONANSWERS = frozenset({"unknown", "skipped", "declined", "conflicting", "not_applicable"})


def relation_config():
    return load("afa_v5_removal_relations")


def _value(answers, key):
    item = answers.get(key, {})
    return item.get("value") if item.get("state") == "known" else item.get("state")


def comparison(products, answers, question_ids, *, rule_sha256=None):
    """Return one canonical comparison and at most two auditable live witnesses."""
    config = relation_config()
    basis = config["version"] + ":" + config["rule_sha256"]
    unknown = dict(materiality="UNKNOWN", basis=basis, outcomes=(), questions=tuple(question_ids))
    if (rule_sha256 or digest(sun_removal.RULE)) != config["rule_sha256"]:
        return {**unknown, "basis": basis + ":source_contract_mismatch"}
    selected = _value(answers, "removal_product")
    relevant = {selected: products[selected]} if selected in products else products
    endpoints = []
    information_gap = False
    for uid, product in sorted(relevant.items()):
        condition, source = sun_removal.profile(product)
        label_key, method_key, milk_key = (name + ":" + uid for name in ("removal_label", "removal_method", "milk_directions"))
        label = _value(answers, label_key)
        labels = ([label] if label is not None or condition == "foam_test" else
                  [k for k in sun_removal.RULE["label_choices"] if k not in NONANSWERS])
        for label in labels:
            actual_condition = label if label in ("face_wash", "special", "plain_water", "oil_required") else condition
            method = _value(answers, method_key)
            methods = [method] if method is not None else [m for m in sun_removal.RULE["method_choices"]
                if m not in NONANSWERS | {"unused", "milk_label"} and (m != "resistant_label" or actual_condition == "waterproof")]
            for method in methods:
                if method in NONANSWERS or method == "unused":
                    continue
                conditions = {method_key: method}
                if len(products) > 1:
                    conditions["removal_product"] = uid
                if label is not None:
                    conditions[label_key] = label
                if method == "milk" and actual_condition not in ("plain_water", "special", "waterproof", "oil_required"):
                    milk = _value(answers, milk_key)
                    if milk in NONANSWERS:
                        continue
                    conditions[milk_key] = "yes"
                    method = "milk_label"
                guidance = sun_removal.message(actual_condition, method)
                if not guidance:
                    continue
                profiles = [config["profiles"].get(key) for key in guidance[1:]]
                if not profiles or any(p is None for p in profiles):
                    return {**unknown, "basis": basis + ":execution_mapping_missing"}
                # A lookup/conditional option is not an established execution
                # alternative. Its absence of a verified change is not zero burden.
                if any(p["change"] == "information_only" for p in profiles):
                    information_gap = True
                    continue
                profile = profiles[0]
                execution = profile["execution"]
                change = profile["change"]
                if execution == "condition_matched":
                    execution = config["matched_execution"].get(actual_condition)
                    if execution is None:
                        return {**unknown, "basis": basis + ":matched_execution_missing"}
                    if actual_condition == "plain_water":
                        change = "specified_method"
                endpoints.append({"scope": uid, "product_id": product["id"], "product_version": product.get("version"),
                    "conditions": conditions, "condition": actual_condition, "execution": execution, "change": change,
                    "remaining_questions": [q for q in question_ids if q in conditions],
                    "source_pointers": [p["source_pointer"] for p in profiles], "product_source": source})
    # One representative per reviewed class suffices. Do not scan every
    # endpoint pair (quadratic in the product/condition scope).
    witnesses = {}
    for endpoint in endpoints:
        if endpoint["change"] in config["material_pair"]:
            witnesses.setdefault(endpoint["change"], endpoint)
        if len(witnesses) == len(config["material_pair"]):
            left, right = (witnesses[key] for key in config["material_pair"])
            contributors = tuple(q for q in question_ids if q in left["remaining_questions"] or q in right["remaining_questions"])
            if contributors:
                return dict(materiality="MATERIAL", basis=basis + ":" + config["material_reason"],
                            outcomes=(left, right), questions=contributors)
    if information_gap:
        return {**unknown, "basis": basis + ":execution_still_requires_information"}
    # No reviewed material witness remains. Known identical execution is NONE;
    # differing supported methods without a reviewed burden contrast are LIMITED.
    if endpoints:
        signatures = {(e["execution"], e["change"]) for e in endpoints}
        return dict(materiality="NONE" if len(signatures) == 1 else "LIMITED", basis=basis,
                    outcomes=tuple(endpoints[:2]), questions=tuple(question_ids))
    return {**unknown, "basis": basis + ":no_confirmed_execution_comparison"}
