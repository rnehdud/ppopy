"""Nonpersonal logic fixtures, not clinical ground truth or user frequencies."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction

import pytest

from skin_engine.dev_afa.v5_policy import (
    Question, Target, Comparison, Snapshot, Budget, PolicyError, policy_config,
    advance, rank_questions, omission_gate, proven_budget_blocks, validate_policy,
)
from skin_engine.dev_afa.v5_plan import build_plan, dominates


def q(key, cost=1, eligible=True):
    return Question(key, key, {"yes": "yes", "no": "no", "unknown": "unknown"}, cost, eligible=eligible)


def t(key, questions=(), **kw):
    return Target(key, tuple(questions), **kw)


def cmp(target, questions, material="NONE", suffix=""):
    return Comparison("comparison:" + target + suffix, target, tuple(questions), material,
                      basis="synthetic reviewed relation", outcomes=("keep purchase", "exclude purchase"), version="fixture-1")


def view(questions, targets, materials=None):
    return Snapshot({x.id: x for x in questions}, {x.id: x for x in targets},
                    tuple(cmp(x.id, x.questions, (materials or {}).get(x.id, "NONE")) for x in targets))


def optional(key="plan", questions=("q",), weight=2, **kw):
    return t(key, questions, kind="PLAN_CHOICE", obligation="OPTIONAL", tier=2, weight=weight,
             omission_scope_verified=True, valid_complete_plan=True, **kw)


def test_R_A_non_tie_reversal_and_exact_bound():
    s = view([q("a", 2), q("a2", 3), q("b", 3), q("b2", 3)],
             [t("A", ("a", "a2"), weight=3), t("B", ("b", "b2"), weight=3)], {"B": "MATERIAL"})
    candidates = [s.questions["a"], s.questions["b"]]
    assert rank_questions(s, candidates, policy_config(), "P0")[0].id == "a"
    choice, audit = rank_questions(s, candidates, policy_config(), "P1")
    assert choice.id == "b" and audit[0]["base"] == "1/2" and audit[0]["score"] == "5/8"
    # Exact equality at 1.25 favors the original score, not floating point.
    s = view([q("a", 3), q("a2", 1), q("b", 3), q("b2", 2)],
             [t("A", ("a", "a2")), t("B", ("b", "b2"))], {"B": "MATERIAL"})
    assert rank_questions(s, [s.questions["a"], s.questions["b"]], policy_config())[0].id == "a"


def test_R_A_partial_terms_only_and_no_relation_duplication_Q12():
    s = view([q("shared", 2)], [t("A", ["shared"]), t("B", ["shared"], weight=1)], {"B": "MATERIAL"})
    baseline = rank_questions(s, list(s.questions.values()), policy_config())[1]
    assert baseline[0]["base"] == "3/2" and baseline[0]["material"] == "1/2" and baseline[0]["score"] == "13/8"
    s.comparisons += (cmp("B", ["shared"], "MATERIAL", "duplicate"),)
    assert rank_questions(s, list(s.questions.values()), policy_config())[1] == baseline


@pytest.mark.parametrize("material,protected", [("MATERIAL", True), ("LIMITED", False), ("NONE", False), ("UNKNOWN", True)])
def test_R_B_C_D_I_finish_absolute_burden_and_common_gate(material, protected):
    s = view([q("q", 3)], [optional()], {"plan": material})
    p = policy_config()
    assert advance(s, policy=p, gate="G0")["stop_trigger"] == "OPTIONAL_LOW_VALUE"
    for mode in ("P0", "P1"):
        result = advance(s, policy=p, rank=mode, gate="G1")
        assert bool(result["question"]) == protected
        assert result["judgment"]["status"] == "COMPLETE"
        assert not result["acquisition"]["all_target_resolved"]
    audit = rank_questions(s, [s.questions["q"]], p)[1][0]
    assert audit["score"] == ("5/6" if material == "MATERIAL" else "2/3")
    assert audit["fallback"] == (material == "UNKNOWN")


def test_R_E_answer_outcomes_symmetric_and_unknown_not_completed():
    s = view([q("q", 3)], [t("need", ("q",))], {"need": "MATERIAL"})
    first = advance(s)
    s.comparisons = (replace(s.comparisons[0], outcomes=tuple(reversed(s.comparisons[0].outcomes))),)
    assert advance(s)["audit"] == first["audit"]
    for status in ("APPLICABLE", "INAPPLICABLE"):
        resolved = replace(s, targets={"need": replace(s.targets["need"], status=status, questions=())})
        assert advance(resolved)["stop_trigger"] == "ALL_TARGET_DECISIONS_RESOLVED"
    s.targets["need"] = replace(s.targets["need"], status="DEFERRED", questions=())
    result = advance(s)
    assert result["judgment"]["status"] == "PARTIAL" and not result["question"]


def test_R_F_Q04_Q14_joint_path_includes_future_and_removes_excluded():
    s = view([q("first", 3), q("future", 2, eligible=False)], [t("need", ("first", "future"))], {"need": "MATERIAL"})
    result = advance(s)
    assert result["question"]["id"] == "first"
    assert result["audit"]["scores"][0]["base"] == "2/5"
    assert result["audit"]["scores"][0]["score"] == "1/2"
    s.targets["need"] = replace(s.targets["need"], questions=("first",))
    assert advance(s)["audit"]["scores"][0]["base"] == "2/3"


@pytest.mark.parametrize("tier", [0, 1])
def test_R_G_Q13_required_shared_question_beats_optional(tier):
    s = view([q("required", 3), q("optional")],
             [t("must", ("required",), tier=tier, weight=1), optional("nice", ("optional",), weight=3)], {"nice": "MATERIAL"})
    assert advance(s)["question"]["id"] == "required"
    assert advance(s)["audit"]["gate"]["protected"] == ["nice"]


def test_R_H_E05_invalid_base_plan_and_new_material_restore_prior():
    s = view([q("q", 3)], [optional()], {"plan": "LIMITED"})
    assert advance(s)["acquisition"]["optional_omissions"] == ["plan"]
    s.comparisons = (cmp("plan", ["q"], "MATERIAL"),)
    assert advance(s, prior_omissions=["plan"])["audit"]["gate"]["restored"] == ["plan"]
    s.targets["plan"] = replace(s.targets["plan"], valid_complete_plan=False, obligation="REQUIRED", tier=1)
    out = advance(s, prior_omissions=["plan"])
    assert out["question"] and not out["acquisition"]["all_required_resolved"]


@pytest.mark.parametrize("kwargs,reason", [({"stopped": True}, "USER_REQUEST"),
    ({"budget": Budget(0)}, "QUESTION_BUDGET_REACHED"),
    ({"budget": Budget(time_exhausted=True)}, "TIME_BUDGET_REACHED")])
def test_R_J_E02_material_never_overrides_real_stop(kwargs, reason):
    s = view([q("q", 3)], [optional()], {"plan": "MATERIAL"})
    out = advance(s, **kwargs)
    assert out["stop_trigger"] == reason and not out["question"]
    assert not out["acquisition"]["all_target_resolved"] and out["acquisition"]["unresolved_plan_obligations"] == ["plan"]


def test_R_J_terminal_path_proof_includes_early_exclusion_and_shared_required():
    s = view([q("q", 3), q("later", 2)],
             [optional(paths=(("q", "later"), ("q",)), paths_exhaustive=True), t("required", ["q"])], {"plan": "MATERIAL"})
    assert not proven_budget_blocks(s, Budget(1, 3))
    s.targets["plan"] = replace(s.targets["plan"], paths=(("q", "later"),))
    out = advance(s, budget=Budget(1, 3))
    assert out["acquisition"]["local_closure_reasons"] == {"plan": "BUDGET_CONSTRAINT"}
    assert out["question"]["id"] == "q" and out["audit"]["scores"][0]["base"] == "2/3"
    s.targets["plan"] = replace(s.targets["plan"], paths_exhaustive=False)
    assert not proven_budget_blocks(s, Budget(1, 3))


def test_Q06_E06_local_deferred_required_does_not_block_independent_optional():
    s = view([q("q")], [t("blocked", status="DEFERRED"), optional()], {"plan": "MATERIAL"})
    out = advance(s)
    assert out["question"]["id"] == "q" and out["judgment"]["status"] == "PARTIAL"
    assert not out["acquisition"]["all_required_resolved"]


def test_Q07_B09_E10_first_supported_action_is_not_completion():
    s = view([q("q")], [t("needed", ["q"]), t("known", status="APPLICABLE")])
    s.actions = [{"id": "supported"}]
    assert advance(s)["control"] == "CONTINUE"
    out = advance(s, budget=Budget(0))
    assert out["decisions"] == s.actions and out["judgment"]["status"] == "PARTIAL"


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), True, "HIGH"])
def test_Q11_invalid_question_cost_never_becomes_complete(value):
    s = view([replace(q("q"), cost=value)], [t("need", ["q"])])
    with pytest.raises(PolicyError):
        advance(s)


@pytest.mark.parametrize("field,value", [("epsilon", -1), ("epsilon", float("nan")),
    ("rho", {"numerator": 1, "denominator": 0}), ("rho", {"numerator": 1, "denominator": 3}),
    ("tau", {"numerator": float("inf"), "denominator": 4})])
def test_Q11_new_invalid_configuration_is_rejected(field, value):
    policy = deepcopy(policy_config()); policy[field] = value
    with pytest.raises(PolicyError):
        validate_policy(policy)


def test_Q15_unknown_candidate_falls_back_but_independent_boost_survives():
    s = view([q("a", 2), q("b", 2)], [t("A", ["a"]), t("B", ["b"])], {"A": "UNKNOWN", "B": "MATERIAL"})
    result = advance(s)
    assert result["question"]["id"] == "b"
    rows = {r["question"]: r for r in result["audit"]["scores"]}
    assert rows["a"]["fallback"] and rows["a"]["score"] == "1"
    assert not rows["b"]["fallback"] and rows["b"]["score"] == "5/4"


def test_Q15_missing_denominator_uses_deterministic_fallback_not_zero():
    s = view([q("a"), q("b", 2)], [t("A", ["a", "unmapped_future"]), t("B", ["b"])])
    out = advance(s)
    assert out["question"]["id"] == "a" and all(x["fallback"] for x in out["audit"]["scores"])
    assert not out["acquisition"]["all_target_resolved"]


def test_E01_last_answer_before_budget_and_user_stop_precedence():
    s = view([], [t("done", status="APPLICABLE")])
    out = advance(s, budget=Budget(0))
    assert out["stop_trigger"] == "ALL_TARGET_DECISIONS_RESOLVED" and "operating_budget_exhausted" in out["trigger_flags"]
    assert advance(s, budget=Budget(0), stopped=True)["stop_trigger"] == "USER_REQUEST"


def test_E03_union_of_prior_omissions_not_reset_per_scope():
    s = view([q("a", 3), q("b", 3)], [optional("A", ["a"]), optional("B", ["b"])])
    out = advance(s, prior_omissions=["A"])
    assert out["audit"]["gate"]["mass"] == 4 and not out["acquisition"]["optional_omissions"]
    assert out["audit"]["gate"]["restored"] == ["A"]


@pytest.mark.parametrize("shared,omit", [(False, True), (True, False)])
def test_E04_shared_batch_question_value(shared, omit):
    s = view([q("a", 2), q("b", 2)], [optional("A", ["a"], weight=1), optional("B", ["a" if shared else "b"], weight=1)])
    assert bool(advance(s)["acquisition"]["optional_omissions"]) == omit


def test_E07_empty_mapping_missing_prior_and_no_silent_completion():
    s = view([], [optional(questions=())])
    out = advance(s, prior_omissions=["missing"])
    assert out["stop_trigger"] == "NO_ELIGIBLE_ACQUISITION" and out["judgment"]["status"] == "PARTIAL"
    assert out["judgment"]["support_gaps"] == ["missing", "dependency_mapping:plan"]


def test_E11_rho_zero_is_same_policy_under_G1():
    s = view([q("q", 3)], [optional()], {"plan": "MATERIAL"})
    policy = deepcopy(policy_config()); policy["rho"]["numerator"] = 0
    p0, p1 = advance(s, policy=policy, rank="P0"), advance(s, policy=policy, rank="P1")
    for key in ("question", "judgment", "acquisition", "execution_plan", "stop_trigger"):
        assert p0[key] == p1[key]


def test_E13_config_snapshot_mutation_cannot_leak_to_next_warm_request():
    before = policy_config()
    modified = policy_config()
    modified["operating_limits"]["questions"] = 1
    modified["question_costs"]["method.friction"]["cost"] = 3
    assert policy_config() == before


def action(**kwargs):
    return {"burden": {"horizon": "week", "source": "synthetic design", "dimensions": {"purchase": "LOW", "repetition": "LOW"}}, **kwargs}


def bundle(key, intent, actions, grade="LOW", **kwargs):
    return {"id": key, "satisfies_intents": [intent], "all_of_actions": actions,
            "applicability": "APPLICABLE", "review_ref": "synthetic fixture",
            "burden": {"horizon": "week", "source": "synthetic design", "dimensions": {"purchase": grade, "repetition": "LOW"}}, **kwargs}


def test_B01_B03_B04_alternatives_choose_complete_owned_adjustment():
    bs = [bundle("buy", "need", ["purchase"], "HIGH", reviewed_default=True), bundle("owned", "need", ["adjust"])]
    registry = {"purchase": action(), "adjust": action()}
    baseline = build_plan(["need"], bs, registry, burden_aware=False)
    out = build_plan(["need"], bs, registry)
    assert baseline["selected_bundle_refs"] == ["buy"] and out["selected_bundle_refs"] == ["owned"]
    assert out["assignments"] == [{"action_key": "adjust", "placement": "NOW"}]


def test_B02_B05_E08_complementary_purchase_cannot_be_deleted_for_burden():
    out = build_plan(["need"], [bundle("both", "need", ["buy", "adjust"], "HIGH")], {"buy": action(), "adjust": action()})
    assert {x["action_key"] for x in out["assignments"]} == {"buy", "adjust"} and out["status"] == "READY"
    partial = build_plan(["need", "second"], [bundle("one", "need", ["adjust"])], {"adjust": action()})
    assert partial["status"] == "PARTIAL" and partial["unresolved"][0]["intent"] == "second"


def test_B06_Q18_conflicts_prerequisites_and_cycles_not_declared_impossible():
    bs = [bundle("a", "A", ["a"]), bundle("b", "B", ["b"])]
    out = build_plan(["A", "B"], bs, {"a": action(conflicts=["b"]), "b": action()})
    assert out["status"] == "PARTIAL" and out["unresolved"][0]["kind"] == "COMPOSITION_UNRESOLVED"
    out = build_plan(["A"], [bundle("both", "A", ["a", "b"])], {"a": action(requires=["b"]), "b": action(requires=["a"])})
    assert out["status"] == "NEEDS_INFO" and out["unresolved"]
    out = build_plan(["A"], [bundle("a", "A", ["a"])], {"a": action(requires=["b"])})
    assert out["status"] == "COMPOSITION_UNRESOLVED"


def test_B07_dedup_exact_execution_unit_and_preserve_different_scopes():
    bs = [bundle("a", "A", ["buy"]), bundle("b", "B", ["buy"]), bundle("pm", "C", ["pm"])]
    out = build_plan(["A", "B", "C"], bs, {"buy": action(), "pm": action()})
    assert len(out["required_intents"]) == 3 and len(out["burden_by_execution_unit"]) == 2


def test_B08_E09_staging_requires_permissions_not_execution_evidence():
    bs = [bundle("both", "need", ["now", "later"])]
    registry = {"now": action(must_not_delay=True), "later": action()}
    placements = {"later": {"placement": "LATER", "delay_permission_ref": "reviewed-1", "next_step_trigger_ref": "after-now"}}
    out = build_plan(["need"], bs, registry, placements=placements)
    assert out["status"] == "STAGED" and out["execution_observation"] == "NOT_COLLECTED"
    assert len(out["burden_by_execution_unit"]) == 2
    placements["now"] = placements["later"]
    assert build_plan(["need"], bs, registry, placements=placements)["status"] == "COMPOSITION_UNRESOLVED"


@pytest.mark.parametrize("placement", ["BLOCKED", "DECLINED"])
def test_B05_blocked_or_declined_actions_preserve_needed_intent(placement):
    out = build_plan(["need"], [bundle("b", "need", ["a"])], {"a": action()},
                     placements={"a": {"placement": placement, "reason_ref": "user_report"}})
    assert out["status"] == "PARTIAL" and out["required_intents"] == ["need"]


def test_Q17_unknown_unused_alternative_is_not_a_required_task():
    out = build_plan(["need"], [bundle("good", "need", ["a"]),
                     bundle("unknown", "need", ["b"], applicability="UNRESOLVED")], {"a": action(), "b": action()})
    assert out["status"] == "READY" and out["selected_bundle_refs"] == ["good"]


def test_unknown_dimension_and_horizon_prevent_dominance():
    a = action()["burden"]; b = deepcopy(a); b["dimensions"]["purchase"] = "HIGH"
    assert dominates(a, b)
    b["dimensions"]["repetition"] = "UNKNOWN"
    assert not dominates(a, b)
    b = deepcopy(a); b["horizon"] = "month"
    assert not dominates(a, b)


def test_prefer_feasible_bundle_before_dominance():
    bs = [bundle("a", "A", ["a"]), bundle("cheap", "B", ["b"]), bundle("costly", "B", ["c"], "HIGH")]
    out = build_plan(["A", "B"], bs, {"a": action(conflicts=["b"]), "b": action(), "c": action()})
    assert out["status"] == "READY" and out["selected_bundle_refs"] == ["a", "costly"]


def test_Q18_composition_gap_cannot_turn_into_all_targets_resolved():
    s = view([], [t("need", status="APPLICABLE")])
    s.plan = {"status": "COMPOSITION_UNRESOLVED", "problems": [{"kind": "MISSING_PREREQUISITE"}]}
    out = advance(s)
    assert out["judgment"]["status"] == "COMPLETE"
    assert out["stop_trigger"] == "NO_ELIGIBLE_ACQUISITION" and not out["acquisition"]["all_target_resolved"]
    assert out["acquisition"]["unresolved_plan_obligations"] == ["composition:0"]
