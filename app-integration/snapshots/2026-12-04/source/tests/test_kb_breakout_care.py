"""Recent-breakout routing. Products and member observations here are synthetic."""
import pytest

from skin_engine.dev_afa import breakout


def run(history, *, current=False, label=None, facts=None, answers=None):
    p = dict(id="demo", name="검사용 제품", kind="public_catalog_record", version="test-v1",
             category="sunscreen", roles=["sunscreen"], facts=facts or {}, ingredient_disclosure=label)
    env = {"context": {"discomfort": "current" if current else "none"},
           "breakout": {"owned": {"r1": ({"schedule": "both", "answers": answers or {}}, p)},
                        "catalog": {"demo": p}},
           "cards": {c: {"evidence": {"source_ids": ["fixture-source"]}}
                     for c in ["B-C02", "B-G01", "B-G02", "B-G03", "B-G07", "B-L03"]}}
    result = breakout.evaluate(env, {k: {"value": v, "state": "known", "reference": "fixture/" + k}
                              for k, v in history}, 4-len(history), False)
    return result, [d["id"] for d in result["decisions"]]


safe = [("safety", "ordinary")]
new = safe + [("breakout_focus", "new")]
owned = new + [("breakout_product", "r1")]


@pytest.mark.parametrize("choice", ["worsening", "individual", "skipped"])
def test_safety_overrides_general_and_product_guidance(choice):
    result, actions = run([("safety", choice)])
    assert not actions and result["kind"] == "ABSTAIN" and result["withheld"]


@pytest.mark.parametrize("choice,additional", [
    ("done", []), ("skipped", []), ("contact", ["manage_contact"]), ("mismatch", ["edit_current_schedule"])])
def test_basic_care_is_usable_before_or_without_any_more_questions(choice, additional):
    result, actions = run(safe)
    assert actions == ["breakout_basic"] and breakout.AAD in result["decisions"][0]["evidence"]
    assert result["question"]["id"] == "breakout_focus"
    result, actions = run(safe + [("breakout_focus", choice)])
    assert result["question"] is None and actions == ["breakout_basic", *additional]


def test_product_binding_and_product_specific_reaction_has_priority_over_fragrance():
    label = {"text": "정제수, 향료"}
    result, _ = run(owned, current=True, label=label)
    assert result["question"]["id"] == "product_comfort:r1"
    result, actions = run(owned + [("product_comfort:r1", "yes")], current=True, label=label)
    assert actions[-1] == "pause_uncomfortable_cosmetic" and "그늘" in result["decisions"][-1]["text"]
    assert result["decisions"][-1]["fields"]["version"] == "test-v1"
    result, _ = run(owned, current=True, answers={"discomfort":"none"})
    assert result["question"] is None


def test_fragrance_requires_exact_verified_evidence_and_preference_for_action():
    result, actions = run(owned, label={"text":"정제수, 향료추출물"})
    assert result["question"] is None and actions == ["breakout_basic"]
    result, actions = run(owned + [("avoid_fragrance:r1", "yes")], label={"text":"정제수, 향료"})
    assert "respect_fragrance_preference" in actions
    assert result["decisions"][-1]["fields"]["product"] == "demo"
    assert breakout.label_facts({"facts":{"product.instructions_raw":{"state":"conflicting","value":"매일","reference":"x"}}}) == (None, False)


def test_searching_outside_owned_preserves_label_and_does_not_imply_ownership():
    facts={"product.instructions_raw":{"state":"known","reference":"fixture-label","value":"눈 주위를 피해 사용하세요."}}
    result, actions = run(new + [("breakout_product","other"), ("breakout_catalog","p0")], facts=facts)
    assert result["question"] is None and actions == ["breakout_basic","selected_label"]
    assert "눈 주위" in result["decisions"][-1]["text"]


def test_prior_breakout_policy_preserves_choices():
    question = run(safe)[0]['question']
    assert list(question['choices']) == ['done', 'new', 'mismatch', 'contact', 'skipped']


@pytest.mark.parametrize("choice,has_action,held", [
    ("unchecked", True, False), ("different", True, False), ("residue", True, False),
    ("followed", False, True), ("unknown", False, True), ("unused", False, False), ("skipped", False, False),
])
def test_case_six_removal_depends_on_use_and_label(choice, has_action, held):
    from skin_engine.member_sheet_catalog import catalog
    products, _ = catalog()
    sunscreen = products["SHEET-SUNSCREEN-SUN-0051-adb1c24a1bbd6b21"]
    cleanser = products["SHEET-CLEANSER-CLN-0126-bf02d4174afa1ea3"]
    env = {"selection_defaults":True, "explore_unknowns":True, "removal_label_review":True,
           "breakout":{"owned":{"sun":({"schedule":"morning"},sunscreen),"wash":({"schedule":"evening"},cleanser)}},
           "cards":{card:{"evidence":{"source_ids":[card]}} for card in ("B-C02","B-L03","B-I01")}}
    answers = {k:dict(value=v, state="known", reference=k) for k,v in
               (("safety","ordinary"),("breakout_focus","unknown"),("breakout_contact","yes"))}
    q = breakout.evaluate(env, answers, 1, False)["question"]
    assert choice in q["choices"] and "어떻게 지웠나요" in q["text"]
    answers[q["id"]] = dict(value=choice, state="known", reference=q["id"])
    result = breakout.evaluate(env, answers, 0, False)
    action = [d for d in result["decisions"] if d["id"] == "review_removal_directions"]
    assert result["question"] is None and bool(action) == has_action and bool(result["withheld"]) == held
    if action:
        assert action[0]["fields"]["cleanser"] == cleanser["id"]
        assert "화장솜" in action[0]["text"] and "rovectin.co.kr" in action[0]["evidence"][-1]
    env["removal_label_review"] = False
    del answers[q["id"]]
    assert "ordinary" in breakout.evaluate(env, answers, 1, False)["question"]["choices"]
