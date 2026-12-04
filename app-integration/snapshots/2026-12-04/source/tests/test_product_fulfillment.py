from __future__ import annotations

from skin_engine.care_flow import CareIntake, run_care_flow
from skin_engine.schema import SurveyResponse


def _entry(
    product_id: str,
    levels: dict[str, str],
    *,
    source_type: str = "market",
    verified: bool = True,
    internal_conflict: bool = False,
    category: str = "serum",
) -> dict:
    product_levels = dict(levels)
    if internal_conflict:
        product_levels.update({"salicylic_acid": "low", "aha": "low"})
    return {
        "product": {
            "product_id": product_id,
            "brand": f"brand-{product_id}",
            "name": f"name-{product_id}",
            "category": category,
            "is_aha_product": False,
            "source_type": source_type,
            "status": "active",
            "verified_by_owner": verified,
            "ingredient_status": "verified" if verified else "reverify_required",
            "legal_source_status": "provisional",
            "operational_use_status": "allowed",
            "ingredient_version_id": f"version-{product_id}",
            "normalized_ingredient_hash": f"hash-{product_id}",
        },
        "product_ingredients": [
            {
                "ingredient_key": key,
                "present": True,
                "level": level,
                "matching_level": level,
                "consumer_strength_status": (
                    "not_required_for_presence"
                    if level == "present" and key in {"cica", "ceramide"}
                    else "unknown_strength"
                    if level == "present"
                    else "known_strength"
                ),
                "consumer_matching_level": (
                    "unknown_strength"
                    if level == "present" and key not in {"cica", "ceramide"}
                    else level
                ),
                "confidence": "mid",
            }
            for key, level in product_levels.items()
        ],
    }


def _catalog() -> dict:
    return {
        "products": [
            _entry("current-barrier", {"cica": "present", "panthenol": "present"}),
            _entry("market-barrier", {"ceramide": "present"}),
            _entry("market-bha-lower", {"salicylic_acid": "low"}),
            _entry("market-niacinamide", {"niacinamide": "low"}),
            _entry("own-niacinamide", {"niacinamide": "low"}, source_type="own"),
            _entry("unsafe-acid-mix", {}, internal_conflict=True),
            _entry("unverified-high", {"salicylic_acid": "high"}, verified=False),
        ]
    }


def _declared_niacinamide_entry(product_id: str, pct: float) -> dict:
    entry = _entry(product_id, {"niacinamide": "high"})
    entry["product_ingredients"][0].update(
        evidence_tier="manufacturer_declared",
        pct_value=pct,
        pct_basis="active",
    )
    return entry


def _intake(status: str, product_ids: list[str]) -> CareIntake:
    return CareIntake(
        survey=SurveyResponse(irritation_history=True, tightness_dryness_score=4),
        care_priorities=["texture_congestion_tendency", "redness_tendency", "surface_oil_tendency"],
        product_context_status=status,
        confirmed_current_product_ids=product_ids,
    )


def _section(response: dict, section_type: str) -> dict:
    return next(item for item in response["sections"] if item["type"] == section_type)


def test_registered_golden_keeps_complete_plan_and_separates_product_fulfillment() -> None:
    result = run_care_flow(_intake("registered", ["current-barrier"]), catalog=_catalog())
    response = result.to_api_response()

    assert len(result.ingredient_plan) == 6
    assert [item["type"] for item in response["sections"]] == [
        "aggravating_factors",
        "ingredient_plan",
        "routine",
        "current_products",
        "product_matches",
        "unmet_gaps",
        "disclaimers",
    ]
    current = _section(response, "current_products")["items"]
    assert current[0]["decision"] == "keep"
    assert set(current[0]["covered_ingredients"]) == {"cica"}
    assert current[0]["lower_than_target"] == []

    matches = _section(response, "product_matches")["items"]
    match_ids = [item["product_id"] for item in matches]
    assert "unsafe-acid-mix" not in match_ids
    assert "unverified-high" not in match_ids
    assert match_ids.index("market-niacinamide") < len(match_ids)
    assert "own-niacinamide" not in match_ids  # 정확 동률이면 시중 후보로 먼저 충족
    assert _section(response, "product_matches")["availability"] == "available"
    assert _section(response, "product_matches")["outcome"]["unsafe_fallback_used"] is False

    gaps = _section(response, "unmet_gaps")["items"]
    salicylic = next(item for item in gaps if item["ingredient"] == "살리실릭애씨드")
    assert salicylic["gap_type"] == "quantization"
    assert salicylic["target_level"] == "high"
    assert salicylic["available_level"] == "low"


def test_rank_estimated_strength_does_not_influence_consumer_fulfillment() -> None:
    rank_only = _entry("rank-only", {"niacinamide": "high"})
    ingredient = rank_only["product_ingredients"][0]
    ingredient.update(
        evidence_tier="rank_estimated",
        consumer_strength_status="unknown_strength",
        consumer_matching_level=None,
    )

    response = run_care_flow(
        CareIntake(
            survey=SurveyResponse(),
            care_priorities=["surface_oil_tendency"],
            product_context_status="registered",
        ),
        catalog={"products": [rank_only]},
    ).to_api_response()

    matches = _section(response, "product_matches")
    assert matches["items"] == []
    assert matches["outcome"]["reason_code"] == "no_matching_level_or_form"
    gap = next(
        item
        for item in _section(response, "unmet_gaps")["items"]
        if item["ingredient"] == "나이아신아마이드"
    )
    assert gap["available_level"] is None


def test_partial_registration_golden_marks_unknown_product_and_conditional_matches() -> None:
    result = run_care_flow(
        _intake("partial", ["current-barrier", "unknown-version"]),
        catalog=_catalog(),
    )
    response = result.to_api_response()

    current = _section(response, "current_products")["items"]
    assert {item["decision"] for item in current} == {"keep", "review_required"}
    assert all(
        item["registration_check_needed"]
        for item in _section(response, "product_matches")["items"]
    )
    assert any("일부 사용 제품" in item for item in _section(response, "disclaimers")["items"])
    assert len(result.ingredient_plan) == 6


def test_unregistered_golden_discloses_unavailable_scope_without_matching() -> None:
    result = run_care_flow(_intake("unregistered", []), catalog=_catalog())
    response = result.to_api_response()

    assert len(result.ingredient_plan) == 6
    assert _section(response, "current_products") == {
        "type": "current_products",
        "availability": "unavailable",
        "items": [],
    }
    assert _section(response, "product_matches")["items"] == []
    gaps = _section(response, "unmet_gaps")["items"]
    assert gaps
    assert {item["gap_type"] for item in gaps} == {"registration_unavailable"}
    assert any("성분 중복·병용" in item for item in _section(response, "disclaimers")["items"])


def test_unregistered_input_rejects_confirmed_current_product_ids() -> None:
    try:
        run_care_flow(_intake("unregistered", ["current-barrier"]), catalog=_catalog())
    except ValueError as exc:
        assert "unregistered" in str(exc)
    else:
        raise AssertionError("unregistered 상태의 현재 제품 ID가 허용됐습니다")


def test_own_product_can_win_on_grade_but_includes_market_alternative() -> None:
    catalog = {
        "products": [
            _entry("own-high", {"niacinamide": "high"}, source_type="own"),
            _entry("market-low", {"niacinamide": "low"}),
            _entry("market-barrier", {"panthenol": "present", "ceramide": "present"}, category="moisturizer"),
        ]
    }
    intake = CareIntake(
        survey=SurveyResponse(),
        care_priorities=["surface_oil_tendency"],
        product_context_status="registered",
    )

    response = run_care_flow(intake, catalog=catalog).to_api_response()
    own = next(item for item in _section(response, "product_matches")["items"] if item["product_id"] == "own-high")

    assert own["relationship"] == "자사 제품"
    assert own["market_alternative"]["product_id"] == "market-low"


def test_direct_5_pct_niacinamide_precedes_comparable_10_pct_without_excluding_it() -> None:
    intake = CareIntake(
        survey=SurveyResponse(),
        care_priorities=["surface_oil_tendency"],
        product_context_status="registered",
    )
    ten = _declared_niacinamide_entry("a-10-pct", 10.0)
    five = _declared_niacinamide_entry("z-5-pct", 5.0)
    result = run_care_flow(intake, catalog={"products": [ten, five]})
    assert any(item.ingredient_key == "niacinamide" for item in result.ingredient_plan)
    matches = _section(result.to_api_response(), "product_matches")["items"]
    assert next(item for item in matches if "niacinamide" in item["covered_ingredients"])["product_id"] == "z-5-pct"

    ten_only = run_care_flow(intake, catalog={"products": [ten]})
    ten_matches = _section(ten_only.to_api_response(), "product_matches")["items"]
    assert any(item["product_id"] == "a-10-pct" for item in ten_matches)


def test_niacinamide_preference_ignores_rank_estimates_and_incomparable_forms() -> None:
    from skin_engine.product_fulfillment import _apply_direct_concentration_tiebreak
    from skin_engine.config_loader import load

    policy = load("product_fulfillment")
    ten = _declared_niacinamide_entry("a-10-pct", 10.0)
    five = _declared_niacinamide_entry("z-5-pct", 5.0)
    estimated = _declared_niacinamide_entry("m-estimated", 5.0)
    estimated["product_ingredients"][0]["evidence_tier"] = "rank_estimated"
    toner = _declared_niacinamide_entry("b-toner-5", 5.0)
    toner["product"]["category"] = "toner"
    candidates = [
        ((1.0, 0.0), 0, entry["product"]["product_id"], entry, {"niacinamide": "high"}, ("niacinamide",), (), False)
        for entry in (ten, estimated, toner, five)
    ]
    _apply_direct_concentration_tiebreak(candidates, policy)
    assert [candidate[2] for candidate in candidates] == [
        "z-5-pct", "m-estimated", "b-toner-5", "a-10-pct"
    ]


def test_niacinamide_preference_does_not_sort_within_supported_range() -> None:
    from skin_engine.product_fulfillment import _apply_direct_concentration_tiebreak
    from skin_engine.config_loader import load

    entries = [
        _declared_niacinamide_entry("a-5-pct", 5.0),
        _declared_niacinamide_entry("z-4-pct", 4.0),
        _declared_niacinamide_entry("b-10-pct", 10.0),
        _declared_niacinamide_entry("c-6-pct", 6.0),
    ]
    candidates = [
        ((1.0, 0.0), 0, entry["product"]["product_id"], entry, {"niacinamide": "high"}, ("niacinamide",), (), False)
        for entry in entries
    ]
    _apply_direct_concentration_tiebreak(candidates, load("product_fulfillment"))
    assert [candidate[2] for candidate in candidates] == [
        "a-5-pct", "z-4-pct", "c-6-pct", "b-10-pct"
    ]


def test_zero_safe_candidate_keeps_complete_barrier_care_and_does_not_resurrect_blocked_product() -> None:
    catalog = {
        "products": [
            _entry(
                "blocked-niacinamide-plus-aha",
                {"niacinamide": "mid", "aha": "high"},
            )
        ]
    }

    result = run_care_flow(_intake("registered", []), catalog=catalog)
    response = result.to_api_response()
    matches = _section(response, "product_matches")

    assert len(result.ingredient_plan) == 6
    assert {step.ingredient for step in result.routine.steps if step.kind == "barrier_support"} == {
        "panthenol",
        "ceramide",
    }
    assert matches["availability"] == "zero"
    assert matches["items"] == []
    assert matches["outcome"] == {
        "reason_code": "safety_constraints_excluded_candidates",
        "reason": "관련 성분이 있는 후보가 있었지만 현재 안전 제한과 충돌해 제외했습니다.",
        "headline": "현재 안전 조건을 충족하는 제품 후보가 없습니다.",
        "guidance": [
            "조건을 낮춰 다른 제품을 억지로 표시하지 않습니다.",
            "위 케어안의 진정·보습 단계를 우선 유지하고, 충족되지 않은 방향은 아래 미충족 항목에서 확인해 주세요.",
        ],
        "care_plan_preserved": True,
        "unsafe_fallback_used": False,
    }
    assert _section(response, "unmet_gaps")["items"]
    assert "blocked-niacinamide-plus-aha" not in str(response)


def test_one_safe_candidate_is_reported_without_changing_care_plan() -> None:
    catalog = {
        "products": [
            _entry(
                "single-barrier",
                {"panthenol": "present", "ceramide": "present"},
                category="moisturizer",
            )
        ]
    }
    result = run_care_flow(_intake("registered", []), catalog=catalog)
    matches = _section(result.to_api_response(), "product_matches")

    assert len(result.ingredient_plan) == 6
    assert matches["availability"] == "available"
    assert [item["product_id"] for item in matches["items"]] == ["single-barrier"]
    assert matches["outcome"]["reason_code"] == "matches_found"


def test_multiple_safe_candidates_remain_source_blind_and_zero_ux_does_not_apply() -> None:
    response = run_care_flow(_intake("registered", []), catalog=_catalog()).to_api_response()
    matches = _section(response, "product_matches")

    assert len(matches["items"]) > 1
    assert matches["availability"] == "available"
    assert matches["outcome"]["unsafe_fallback_used"] is False
    assert not any(term in str(response) for term in ("진단", "치료", "약을 중단", "약을 변경"))


def test_no_verified_candidate_reports_zero_without_brand_price_or_popularity_fallback() -> None:
    catalog = {"products": [_entry("unverified", {"niacinamide": "high"}, verified=False)]}
    response = run_care_flow(_intake("registered", []), catalog=catalog).to_api_response()
    matches = _section(response, "product_matches")

    assert matches["availability"] == "zero"
    assert matches["outcome"]["reason_code"] == "no_eligible_verified_candidate"
    assert matches["items"] == []
    assert "unverified" not in str(response)


def test_only_explicit_nonconflicting_fragrance_free_label_breaks_equal_candidate_tie():
    base = _entry("a", {"ceramide": "present"})
    other = _entry("z", {"ceramide": "present"})
    product = other["product"]
    def first():
        response = run_care_flow(_intake("partial", []), catalog={"products": [base, other]}).to_api_response()
        return _section(response, "product_matches")["items"][0]["product_id"]
    for raw, expected in [(None, "a"), ("무향", "a"), ("무향료", "z")]:
        product["label_claim_evidence"] = [{"claim_key":"fragrance_free", "raw_label":raw}]
        assert first() == expected
    product["claim_conflicts"] = [{"claim":"fragrance_free"}]
    assert first() == "a"
