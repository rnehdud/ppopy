from copy import deepcopy

import pytest

from skin_engine.dev_afa.v5_policy import Budget
from skin_engine.kb_preview import member_focused_questions as focus, member_weekly_moisture as weekly


def test_weekly_union_uses_off_day_products_and_excludes_daily_toner():
    doc = {"rows": [], "routine_source": {"rows": {}}}
    catalog = {}

    def add(pid, category, days):
        catalog[pid] = {"category": category}
        doc["rows"].append(dict(id=pid, product_id=pid, site="face", schedule="not_used", frequency="occasional"))
        doc["routine_source"]["rows"][pid] = dict(product_id=pid, projected_frequency="occasional",
            frequency=str(len(days)), weekly_plan=dict(mode="weekdays", am=days, pm=days))

    add("cream", "moisturizer", [3])
    add("toner", "toner", list(range(1, 8)))
    assert weekly.schedule(doc, catalog) == "수요일"
    assert weekly.schedule(doc, catalog, explicit=True) == {"missing": "월·화·목·금·토·일요일"}
    add("lotion", "lotion", [1, 2, 4, 5, 6])
    assert weekly.schedule(doc, catalog, explicit=True) == {"missing": "일요일"}
    doc["routine_source"]["rows"]["lotion"]["weekly_plan"]["pm"].append(7)
    assert weekly.schedule(doc, catalog) is None
    origin = doc["routine_source"]["rows"]["lotion"]
    origin["weekly_plan"] = dict(mode="as_needed", am=[], pm=[])
    assert weekly.schedule(doc, catalog) is None
    origin["weekly_plan"] = None
    origin["frequency"] = "0"
    assert weekly.schedule(doc, catalog) == "수요일"
    assert weekly.schedule(doc, catalog, explicit=True) == {"missing": "월·화·목·금·토·일요일"}
    doc["routine_source"]["rows"]["cream"]["invalidated"] = True
    assert weekly.schedule(doc, catalog) is None


@pytest.mark.parametrize("use,comfort,question,extra", [
    (None, None, weekly.USE, False), ("always", None, None, False),
    ("none", None, weekly.COMFORT, False), ("sometimes", "tight", None, True),
    ("none", "comfortable", None, False), ("none", "skipped", None, False),
    ("unknown", None, None, False), ("skipped", None, None, False)])
def test_supplement_preserves_primary_and_only_applies_with_two_confirmations(use, comfort, question, extra):
    env = dict(weekly_moisture="수요일", context=dict(discomfort="none"),
               cards={"B-M01": {"evidence": {"source_ids": ["source"]}}})
    action = dict(id="keep_evening_foam", target="r3~evening", card="B-I01", text="세안", fields={}, evidence=[])
    original = focus.terminal(env, {}, actions=[action])
    facts = {key: {"value": val, "state": val if val in ("unknown", "skipped") else "known"}
             for key, val in ((weekly.USE, use), (weekly.COMFORT, comfort)) if val}
    view = weekly.extend(deepcopy(original), env, facts)
    assert list(view.questions) == ([question] if question else [])
    assert [a["id"] for a in view.actions] == [action["id"]] + (["moisturize_after_uncovered_wash"] if extra else [])
    result = focus.result(view, budget=Budget(remaining_questions=0))
    assert not result["question"] and result["decisions"] == view.actions
    assert len(result["execution_plan"]["assignments"]) == len(view.actions)
    for override in (dict(context={"discomfort": "current"}), dict(exceptions=["prior"]), dict(weekly_moisture=None)):
        assert weekly.extend(deepcopy(original), {**env, **override}, facts) == original


@pytest.mark.parametrize("answer,next_key", [(None, weekly.USE), ("none", weekly.COMFORT), ("sometimes", weekly.COMFORT)])
def test_explicit_weekdays_reach_question_and_choice_labels(answer, next_key):
    days = "월·화·목·금·토·일요일"
    env = dict(weekly_moisture={"missing": days}, context=dict(discomfort="none"))
    action = dict(id="keep_evening_foam", target="r3~evening", card="B-I01", text="세안", fields={}, evidence=[])
    view = focus.terminal(env, {}, actions=[action])
    answers = {} if answer is None else {weekly.USE: dict(value=answer, state="known")}
    result = weekly.extend(view, env, answers)
    question = result.questions[next_key]
    assert days in question.text and "수요일" not in question.text
    if next_key == weekly.USE:
        assert question.choices["none"] == days + "에는 바르지 않아요"
        assert all(days in question.choices[value] for value in ("none", "always", "sometimes"))
    else:
        assert "실제로 보습제를 바르지 않은 날" in question.text
        assert question.choices["tight"] == "보습제를 안 바른 날에는 세안 후 건조하거나 당겨요"


def test_binary_weekly_report_needs_no_comfort_answer_or_predefined_moisture_action():
    env = dict(weekly_moisture={"missing": "수요일을 제외한 날", "compact": True},
               weekly_moisture_binary=True, context=dict(discomfort="none"))
    primary = dict(id="keep_evening_foam", target="r3~evening", card="B-I01", text="세안", fields={}, evidence=[])
    view = focus.terminal(env, {}, actions=[primary])
    first = weekly.extend(deepcopy(view), env, {})
    assert first.questions[weekly.USE].choices == {"always": "네", "not_daily": "아니요"}
    for value in ("always", "not_daily"):
        result = weekly.extend(deepcopy(view), env, {weekly.USE: dict(value=value, state="known")})
        assert not result.questions
        assert result.actions == [primary]
