"""Behavior, provenance and resume checks for the new member questionnaire."""

from datetime import datetime, timezone
from copy import deepcopy
import json

import pytest

from skin_engine.kb_preview import member_afa, member_focused_questions as focused
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge, _parse_catalog
from skin_engine.kb_preview.member_afa_v5 import UnavailablePinnedContract

WEDNESDAY = "2026-12-02"
THURSDAY = "2026-12-03"


@pytest.fixture(scope="module")
def bridge():
    products = [
        dict(product=dict(product_id=k, name=k, category=k, brand="합성"))
        for k in ("cleanser", "moisturizer", "sunscreen")
    ]
    bridge = ReleaseCatalogBridge.__new__(ReleaseCatalogBridge)
    bridge._initialize(_parse_catalog(json.dumps(dict(products=products)).encode()))
    return bridge


def session(bridge, version, *, day=WEDNESDAY, weekdays=None, concern="none", discomfort="none", focused=True):
    products = [
        dict(id=k, name=k, frequency="1" if k == "cleanser" else "7", match_source="catalog")
        for k in ("cleanser", "moisturizer", "sunscreen")
    ]
    plans = {"cleanser": dict(mode="weekdays", am=[], pm=weekdays)} if weekdays else {}
    portfolio = dict(
        version="1.3.0",
        products=products,
        periods={"am": ["sunscreen"], "pm": ["cleanser", "moisturizer"]},
        weekly_plans=plans,
        morning_water_only=False,
    )
    doc = bridge.confirm(bridge.from_portfolio(dict(revision=1, portfolio=portfolio), date_key=day))
    doc = bridge.edit(
        doc, {"context.concern": concern, "context.discomfort": discomfort, "context.goal": "review"}
    )
    member_afa.begin(
        doc,
        datetime.fromisoformat(day).replace(tzinfo=timezone.utc),
        concern,
        policy_version=version,
        bridge=bridge,
        focused_questions=focused,
    )
    return doc


def answer(bridge, doc, key, choice):
    turn = member_afa.assess(bridge, doc)
    (q,) = turn["questions"]
    assert (q["path"], choice in q["options"]) == (key, True)
    assert "conflicting" not in q["options"]
    return member_afa.edit(bridge, json.loads(json.dumps(turn["input"])), key, choice)


@pytest.mark.parametrize("version", [member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION])
def test_weekly_date_and_no_reconfirmation(bridge, version):
    today = session(bridge, version, weekdays=[3], concern="friction")
    missed = session(bridge, version, day=THURSDAY, weekdays=[3], concern="friction")
    assert today["rows"][0]["period_orders"] == {"evening": 1}
    assert missed["rows"][0]["period_orders"] == {} and missed["rows"][0]["schedule"] == "not_used"
    for doc in [today, session(bridge, version, concern="friction")]:
        after = answer(bridge, doc, focused.FOCUS, "cleansing")
        (q,) = member_afa.assess(bridge, after)["questions"]
        assert q["path"].startswith("r1~evening|") and "actual_use" not in q["path"]
        assert not any("actual_use" in k for k, _ in after["afa_review"]["history"])
    assert all("r1~evening" not in q["path"] for q in member_afa.assess(bridge, missed)["questions"])


@pytest.mark.parametrize("version", [member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION])
def test_sun_scope_correction_and_no_assumed_compliance(bridge, version):
    doc = session(bridge, version)
    doc = answer(bridge, doc, focused.FOCUS, "sun")
    key = "r3~morning|sun.outdoor_time"
    doc = answer(bridge, doc, key, "prolonged")
    doc = answer(bridge, doc, "r3~morning|sun.reapplication", "applied_again")
    turn = member_afa.assess(bridge, doc)
    assert not turn["questions"] and not json.loads(turn["afa_display"])["behavior_guidance"]["actions"]
    corrected = member_afa.edit(bridge, turn["input"], key, "none")
    assert corrected["afa_review"]["history"] == [[focused.FOCUS, "sun"], [key, "none"]]
    assert not member_afa.assess(bridge, corrected)["questions"]
    other = member_afa.edit(bridge, corrected, focused.FOCUS, "removal")
    done = member_afa.assess(bridge, other)
    assert not done["questions"] and other["afa_review"]["history"] == [[focused.FOCUS, "removal"]]
    assert "자료가 부족" in str(json.loads(done["afa_display"])["behavior_guidance"]["unresolved_concerns"])


@pytest.mark.parametrize("version", [member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION])
def test_preserve_safety_and_historical_contract(bridge, version):
    doc = session(bridge, version, discomfort="current")
    doc = answer(bridge, doc, "safety:context.product_discomfort", "exception")
    turn = member_afa.assess(bridge, doc)
    assert not turn["questions"] and not json.loads(turn["afa_display"])["behavior_guidance"]["actions"]
    invalid = deepcopy(doc)
    invalid["afa_review"]["focused_question_contract"] = "different"
    with pytest.raises(UnavailablePinnedContract):
        member_afa.assess(bridge, invalid)
    old = session(bridge, version, focused=False)
    first = member_afa.assess(bridge, old)
    assert "focused_question_contract" not in first["input"]["afa_review"]
    assert first["questions"] and first["questions"][0]["path"] != focused.FOCUS
    assert (
        member_afa.assess(bridge, json.loads(json.dumps(first["input"])))["afa_display"] == first["afa_display"]
    )


@pytest.mark.parametrize("version", [member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION])
def test_internal_conflict_cannot_be_submitted(bridge, version):
    doc = session(bridge, version)
    with pytest.raises(ValueError, match="Internal observation state"):
        member_afa.edit(bridge, doc, focused.FOCUS, "conflicting")


def test_removal_requires_matching_catalog_version_and_user_method():
    pid, reviewed = next(iter(focused.sun_removal.RULE["reviewed_labels"].items()))
    uid = "r1~morning"
    method = "removal_method:" + uid
    guard = uid + "|context.product_discomfort"
    product = {"id": pid, "version": "different"}
    env = {"removal_suns": {uid: product}, "cards": {"B-I01": {"evidence": {"source_ids": []}}}}
    unknown = focused.removal(env, {}, uid, {})
    assert not unknown.questions and not unknown.actions and unknown.withheld
    product["version"] = reviewed["version"]
    first = focused.removal(env, {}, uid, {})
    assert list(first.questions) == [method]
    answers = {method: {"value": "foam", "state": "known", "reference": method}}
    assert list(focused.removal(env, answers, uid, {}).questions) == [guard]
    answers[guard] = {"value": "ordinary", "state": "known", "reference": guard}
    (action,) = focused.removal(env, answers, uid, {}).actions
    assert action["fields"]["condition"] == reviewed["condition"]
    assert action["fields"]["actual_method"] == "foam" and reviewed["source"] in action["evidence"]
    answers[guard]["state"] = "unknown"
    assert not focused.removal(env, answers, uid, {}).actions


def test_registered_evening_foam_preserves_label_and_safety_boundaries():
    from types import SimpleNamespace
    uid = "r3~evening"
    base = dict(target=uid, product_id="cleanser", hold=None,
                facts={"method.body_site": {"state": "known", "value": "face"}})
    env = dict(context={"discomfort": "none"}, groups=[(SimpleNamespace(topic="cleansing"), base)],
               names={uid: "예시 클렌징폼 · 저녁"})
    sunscreen = {"name": "예시 선크림", "id": "sun", "instructions": None}
    assert focused.registered_foam(env, sunscreen) is base
    for exception in [dict(name="워터프루프 선크림"), dict(instructions="전용 리무버")]:
        assert focused.registered_foam(env, {**sunscreen, **exception}) is None
    assert focused.registered_foam({**env, "context": {"discomfort": "current"}}, sunscreen) is None
    assert focused.registered_foam({**env, "groups": []}, sunscreen) is None
    assert focused.registered_foam({**env, "names": {uid: "클렌징 워터 · 저녁"}}, sunscreen) is None
    base["hold"] = "safety"
    assert focused.registered_foam(env, sunscreen) is None


@pytest.mark.parametrize("method,expected", [
    ("foam", "keep_evening_foam"), ("water", "offer_evening_foam"), ("two_steps", "offer_evening_foam"),
    ("water_rinse", "offer_evening_foam"), ("unknown", None), ("skipped", None), ("unused", None),
])
def test_actual_removal_precedes_secondary_weekly_review(method, expected):
    from types import SimpleNamespace
    from skin_engine.kb_preview import member_weekly_moisture as weekly

    uid, evening = "r1~morning", "r2~evening"
    key = "removal_method:" + uid
    foam = dict(target=evening, product_id="cleanser", hold=None,
                facts={"method.body_site": {"state": "known", "value": "face"}})
    env = dict(context={"discomfort": "none"}, groups=[(SimpleNamespace(topic="cleansing"), foam)],
               names={evening: "클렌징폼"}, removal_suns={uid: dict(name="선크림", id="sun")},
               routine_foam=True, ask_actual_removal=True, weekly_moisture="수요일")
    old = focused.removal({**env, "ask_actual_removal": False}, {}, uid, {})
    assert not old.questions and old.actions[0]["id"] == "keep_evening_foam"
    first = weekly.extend(focused.removal(env, {}, uid, {}), env, {})
    assert list(first.questions) == [key] and not first.actions
    assert first.questions[key].choices["water"] != first.questions[key].choices["water_rinse"]
    state = method if method in ("unknown", "skipped") else "known"
    answers = {key: dict(value=method, state=state, reference="actual-answer")}
    next_turn = weekly.extend(focused.removal(env, answers, uid, {}), env, answers)
    if expected:
        action, = next_turn.actions
        assert action["id"] == expected
        assert action["fields"]["actual_method"] == method and action["fields"][key] == "actual-answer"
        assert list(next_turn.questions) == [weekly.USE]
    else:
        assert not next_turn.questions and not next_turn.actions
