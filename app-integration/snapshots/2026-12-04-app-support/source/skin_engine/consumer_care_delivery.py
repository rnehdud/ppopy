"""Validate restored v0.2 consumer output without recalculating or repairing it.

The small public projection is also consumed by the app. It must remain aligned
with the engine palette and existing consumer vocabulary; no research config is
exported to the frontend and no unknown ingredient is filled in from a fixture.
"""
from .config_loader import ingredient_palette, load
from .schema import DoseBand, _CONSUMER_PROHIBITED_TERMS, _assert_consumer_response_safe


def _contract() -> dict:
    config = load("consumer_care_delivery")
    source = ingredient_palette()
    palette = [item["display"] for item in source["ingredients"].values()]
    doses = {item["display"]: ([DoseBand.FIXED.label_ko] if item["layer"] == "fixed"
        else [DoseBand.LOW.label_ko, DoseBand.MODERATE.label_ko, DoseBand.HIGH.label_ko])
        for item in source["ingredients"].values()}
    incompatible = []
    for rule in source["incompatibilities"]:
        if rule["policy"] not in {"keep_fixed", "keep_gentler", "keep_one"}:
            raise ValueError("unsupported consumer incompatibility projection")
        maximum = max(1, sum(source["ingredients"][key]["layer"] == "fixed" for key in rule["group"])) if rule["policy"] == "keep_fixed" else 1
        incompatible.append({"ingredients":[source["ingredients"][key]["display"] for key in rule["group"]], "max_active":maximum})
    used_doses = set().union(*map(set, config["status_doses"].values()))
    if (config["palette_ingredients"] != palette or len(set(palette)) != len(palette)
            or config["care_response_schema_version"] != load("consumer_api")["care_response_schema_version"]
            or used_doses != {dose.label_ko for dose in DoseBand}
            or config["ingredient_doses"] != doses or config["incompatible_groups"] != incompatible
            or tuple(config["prohibited_terms"]) != _CONSUMER_PROHIBITED_TERMS):
        raise ValueError("consumer delivery projection no longer matches engine contract")
    return config


def validate_care_plan_routine(plan: object, steps: object) -> None:
    """Check the existing generated advice contract, never member-authored order.

    This does not recompute skin state or cap support doses by active tolerance.
    The engine deliberately raises barrier support when tolerance is low.
    """
    config = _contract()
    if (not isinstance(plan, list) or len(plan) != len(config["palette_ingredients"])
            or any(not isinstance(item, dict) or set(item) != set(config["palette_fields"])
                   or any(not isinstance(v, str) or not v.strip() for v in item.values()) for item in plan)):
        raise ValueError("complete typed ingredient palette required")
    if {item["ingredient"] for item in plan} != set(config["palette_ingredients"]):
        raise ValueError("complete unique ingredient palette required")
    active = {}
    for item in plan:
        if item["dose"] not in config["status_doses"].get(item["status"], []):
            raise ValueError("unsupported ingredient decision or dose")
        if item["status"] in config["routine"]["palette_kind_by_status"]:
            if item["dose"] not in config["ingredient_doses"][item["ingredient"]]:
                raise ValueError("ingredient layer dose mismatch")
            active[item["ingredient"]] = item
    for group in config["incompatible_groups"]:
        if sum(name in active for name in group["ingredients"]) > group["max_active"]:
            raise ValueError("incompatible active ingredients in care plan")
    routine = config["routine"]
    if not isinstance(steps, list):
        raise ValueError("typed routine steps required")
    positions = {slot:[] for slot in routine["slots"]}
    used = set()
    foundations = []
    for step in steps:
        if (not isinstance(step, dict) or set(step) != set(routine["fields"])
                or any(not isinstance(step[key], str) or not step[key].strip()
                       for key in ("slot", "kind", "ingredient", "dose", "frequency"))
                or type(step["order"]) is not int or step["order"] < 1
                or type(step["gradual_introduction"]) is not bool
                or step["slot"] not in positions
                or step["slot"] not in routine["kind_slots"].get(step["kind"], [])
                or step["frequency"] not in routine["frequency_gradual"]
                or step["gradual_introduction"] is not routine["frequency_gradual"][step["frequency"]]):
            raise ValueError("unsupported generated routine step")
        positions[step["slot"]].append(step["order"])
        if step["kind"] in routine["palette_kind_by_status"].values():
            item = active.get(step["ingredient"])
            if (item is None or step["ingredient"] in used or step["dose"] != item["dose"]
                    or step["kind"] != routine["palette_kind_by_status"][item["status"]]):
                raise ValueError("routine contradicts ingredient plan")
            used.add(step["ingredient"])
        else:
            foundation = {key:step[key] for key in ("slot", "kind", "ingredient")}
            if (foundation not in routine["foundation"] or foundation in foundations
                    or step["dose"] != routine["foundation_dose"]
                    or step["frequency"] != routine["foundation_frequency"]):
                raise ValueError("unsupported routine foundation")
            foundations.append(foundation)
    if used != set(active) or len(foundations) != len(routine["foundation"]):
        raise ValueError("incomplete generated routine")
    for slot, orders in positions.items():
        if sorted(orders) != list(range(1, len(orders)+1)):
            raise ValueError("invalid routine positions")
        period = sorted((step for step in steps if step["slot"] == slot), key=lambda step:step["order"])
        expected_end = routine["end_kinds"][slot]
        if period[0]["kind"] != routine["first_kind"] or [step["kind"] for step in period[-len(expected_end):]] != expected_end:
            raise ValueError("routine foundation order mismatch")
    _assert_consumer_response_safe([plan, steps])


def validate_consumer_care_delivery(value: object) -> dict:
    config = _contract()
    if (not isinstance(value, dict) or set(value) != {"schema_version", "sections", "safety"}
            or value["schema_version"] != config["care_response_schema_version"]):
        raise ValueError("invalid consumer care delivery")
    sections = value["sections"]
    if (not isinstance(sections, list) or len(sections) != len(config["section_types"])
            or any(not isinstance(section, dict) or not isinstance(section.get("type"), str)
                   for section in sections)
            or {section["type"] for section in sections} != set(config["section_types"])):
        raise ValueError("incomplete consumer care delivery")
    for section in sections:
        if (not {"type", "items"} <= set(section) <= {"type", "items", "availability", "outcome"}
                or not isinstance(section["items"], list)
                or any(not isinstance(item, (str, dict)) for item in section["items"])
                or ("availability" in section and not isinstance(section["availability"], str))
                or ("outcome" in section and not isinstance(section["outcome"], dict))):
            raise ValueError("invalid consumer care section")
    by_type = {section["type"]:section["items"] for section in sections}
    validate_care_plan_routine(by_type["ingredient_plan"], by_type["routine"])
    safety = value["safety"]
    if (not isinstance(safety, dict) or set(safety) != {"tolerance_level", "excluded_combinations", "warnings"}
            or not isinstance(safety["tolerance_level"], str)
            or any(not isinstance(safety[key], list) or any(not isinstance(v, str) for v in safety[key])
                   for key in ("warnings", "excluded_combinations"))):
        raise ValueError("invalid consumer safety summary")
    _assert_consumer_response_safe(value)
    return value
