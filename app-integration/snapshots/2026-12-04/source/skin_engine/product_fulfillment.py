"""완전한 6성분 계획을 현재 제품·검증 카탈로그에 연결한다(P2-A05).

이 모듈은 케어 계획을 다시 계산하지 않는다. 제품이 없거나 사용 제품이
미등록이어도 계획은 그대로 보존하고, 이행 불가 범위만 ``unmet_gaps``로
기록한다. 제품 출처·브랜드·가격·인기도는 점수 함수에 전달하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Any, Iterable, Literal

from .config_loader import load
from .catalog_verification import automation_verified
from .schema import DoseBand


RegistrationStatus = Literal["registered", "partial", "unregistered"]
AssessmentDecision = Literal["keep", "adjust", "review_required"]
MatchAvailability = Literal["available", "zero", "not_needed", "unavailable"]


@dataclass(frozen=True)
class IngredientRequirement:
    ingredient_key: str
    display_ko: str
    target_level: str
    grading_mode: str


@dataclass(frozen=True)
class CurrentProductAssessment:
    product_id: str
    brand: str
    name: str
    decision: AssessmentDecision
    exact_coverage: tuple[str, ...] = ()
    lower_coverage: tuple[str, ...] = ()
    unknown_strength: tuple[str, ...] = ()
    notes_ko: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProductMatch:
    product_id: str
    brand: str
    name: str
    own_product: bool
    exact_coverage: tuple[str, ...]
    lower_coverage: tuple[str, ...]
    reference_only: bool
    conditional_on_complete_registration: bool
    market_alternative: tuple[str, str, str] | None = None


@dataclass(frozen=True)
class UnmetGap:
    ingredient_key: str
    display_ko: str
    target_level: str
    gap_type: Literal[
        "no_product", "quantization", "unknown_strength", "registration_unavailable"
    ]
    available_level: str | None
    message_ko: str


@dataclass(frozen=True)
class ProductMatchOutcome:
    availability: MatchAvailability
    reason_code: str
    reason_ko: str
    headline_ko: str
    guidance_ko: tuple[str, ...]
    care_plan_preserved: bool = True
    unsafe_fallback_used: bool = False


@dataclass
class FulfillmentResult:
    registration_status: RegistrationStatus
    match_outcome: ProductMatchOutcome
    current_products: list[CurrentProductAssessment] = field(default_factory=list)
    product_matches: list[ProductMatch] = field(default_factory=list)
    unmet_gaps: list[UnmetGap] = field(default_factory=list)
    limitations_ko: list[str] = field(default_factory=list)

    def to_sections(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "current_products",
                "availability": "unavailable" if self.registration_status == "unregistered" else "available",
                "items": [
                    {
                        "product_id": item.product_id,
                        "brand": item.brand,
                        "name": item.name,
                        "decision": item.decision,
                        "covered_ingredients": list(item.exact_coverage),
                        "lower_than_target": list(item.lower_coverage),
                        "unknown_strength": list(item.unknown_strength),
                        "notes": list(item.notes_ko),
                    }
                    for item in self.current_products
                ],
            },
            {
                "type": "product_matches",
                "availability": self.match_outcome.availability,
                "outcome": {
                    "reason_code": self.match_outcome.reason_code,
                    "reason": self.match_outcome.reason_ko,
                    "headline": self.match_outcome.headline_ko,
                    "guidance": list(self.match_outcome.guidance_ko),
                    "care_plan_preserved": self.match_outcome.care_plan_preserved,
                    "unsafe_fallback_used": self.match_outcome.unsafe_fallback_used,
                },
                "items": [
                    {
                        "product_id": item.product_id,
                        "brand": item.brand,
                        "name": item.name,
                        **({"relationship": "자사 제품"} if item.own_product else {}),
                        "covered_ingredients": list(item.exact_coverage),
                        "lower_than_target": list(item.lower_coverage),
                        "reference_only": item.reference_only,
                        "registration_check_needed": item.conditional_on_complete_registration,
                        "market_alternative": (
                            {
                                "product_id": item.market_alternative[0],
                                "brand": item.market_alternative[1],
                                "name": item.market_alternative[2],
                            }
                            if item.market_alternative
                            else None
                        ),
                    }
                    for item in self.product_matches
                ],
            },
            {
                "type": "unmet_gaps",
                "items": [
                    {
                        "ingredient": item.display_ko,
                        "target_level": item.target_level,
                        "gap_type": item.gap_type,
                        "available_level": item.available_level,
                        "message": item.message_ko,
                    }
                    for item in self.unmet_gaps
                ],
            },
        ]


def _requirements(ingredient_plan: Iterable[Any], palette: dict[str, Any], policy: dict[str, Any]) -> list[IngredientRequirement]:
    mapping = policy["quantization"]["dose_band_to_level"]
    requirements: list[IngredientRequirement] = []
    for decision in ingredient_plan:
        if decision.status not in {"selected", "support"} or decision.dose_band == DoseBand.SKIP:
            continue
        ingredient = palette["ingredients"][decision.ingredient_key]
        mode = ingredient["catalog_grading_mode"]
        target = "present" if mode in policy["quantization"]["presence_modes"] else mapping[decision.dose_band.value]
        requirements.append(IngredientRequirement(decision.ingredient_key, decision.display_ko, target, mode))
    return requirements


def _catalog_map(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {entry["product"]["product_id"]: entry for entry in catalog.get("products", [])}


def is_catalog_entry_eligible(entry: dict[str, Any], policy: dict[str, Any] | None = None) -> bool:
    """현재 provisional 분기를 포함한 정적 카탈로그 노출 자격."""
    policy = policy or load("product_fulfillment")
    product = entry["product"]
    eligibility = policy["eligibility"]
    automated = bool(eligibility.get("accepts_validated_automation") and automation_verified(entry))
    legal_statuses = eligibility["allowed_automation_legal_source_statuses"] if automated else eligibility["allowed_legal_source_statuses"]
    use_statuses = eligibility["allowed_automation_operational_use_statuses"] if automated else eligibility["allowed_operational_use_statuses"]
    return (
        (not eligibility["requires_verified_by_owner"] or product.get("verified_by_owner") is True or automated)
        and product.get("status") in eligibility["allowed_product_statuses"]
        and product.get("ingredient_status") in eligibility["allowed_ingredient_statuses"]
        and product.get("legal_source_status") in legal_statuses
        and product.get("operational_use_status") in use_statuses
        and bool(product.get("ingredient_version_id"))
        and bool(product.get("normalized_ingredient_hash"))
    )


def _levels(entry: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    levels: dict[str, str] = {}
    confidence: dict[str, str] = {}
    for item in entry.get("product_ingredients", []):
        if not item.get("present"):
            continue
        # Research rank/anchor levels remain on the catalog record. Only the
        # fail-closed consumer projection may influence fulfillment.
        level = item.get("consumer_matching_level")
        if level:
            levels[item["ingredient_key"]] = level
            confidence[item["ingredient_key"]] = item.get("confidence") or "low"
    return levels, confidence


def _relation(candidate_level: str | None, target: IngredientRequirement, policy: dict[str, Any]) -> str:
    if candidate_level is None:
        return "none"
    if candidate_level == "unknown_strength":
        return "unknown"
    if target.target_level == "present":
        return "exact"
    if candidate_level == "present":
        # Presence for a graded or hybrid ingredient does not establish a lower
        # strength. The ingredient fact remains in the catalog while the
        # fulfillment relationship stays unknown.
        return "none"
    order = policy["quantization"]["graded_levels"]
    candidate_index = order.index(candidate_level)
    target_index = order.index(target.target_level)
    if candidate_index == target_index:
        return "exact"
    if candidate_index < target_index and policy["quantization"]["downward_substitution_allowed"]:
        return "lower"
    if candidate_index > target_index and policy["quantization"]["upward_substitution_allowed"]:
        return "higher"
    return "none"


def _coverage(levels: dict[str, str], requirements: list[IngredientRequirement], policy: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    exact: list[str] = []
    lower: list[str] = []
    for target in requirements:
        relation = _relation(levels.get(target.ingredient_key), target, policy)
        if relation in {"exact", "higher"}:
            exact.append(target.ingredient_key)
        elif relation == "lower":
            lower.append(target.ingredient_key)
    return tuple(exact), tuple(lower)


def _unknown_strength_coverage(
    levels: dict[str, str], requirements: list[IngredientRequirement]
) -> tuple[str, ...]:
    return tuple(
        target.ingredient_key
        for target in requirements
        if levels.get(target.ingredient_key) == "unknown_strength"
    )


def _internal_conflict(levels: dict[str, str], policy: dict[str, Any]) -> bool:
    return any(all(key in levels for key in group) for group in policy["matching"]["internal_incompatibilities"])


def _matching_levels(
    entry: dict[str, Any],
    requirements: list[IngredientRequirement],
    policy: dict[str, Any],
) -> tuple[dict[str, str], dict[str, str]]:
    """루틴 스텝과 다른 제형의 우연한 미량 성분을 제품 충족으로 세지 않는다."""
    levels, confidence = _levels(entry)
    product = entry["product"]
    category = product.get("category")
    allowed = policy["matching"]["allowed_categories_by_ingredient"]
    requirement_keys = {item.ingredient_key for item in requirements}
    for key in list(levels):
        if key not in requirement_keys or category not in allowed.get(key, []):
            levels.pop(key, None)
            confidence.pop(key, None)
    if policy["matching"]["aha_requires_product_role"] and not product.get("is_aha_product", False):
        levels.pop("aha", None)
        confidence.pop("aha", None)
    return levels, confidence


def score_product(levels: dict[str, str], requirements: list[IngredientRequirement], policy: dict[str, Any]) -> tuple[float, float]:
    """성분 등급 충족도만 계산한다. 브랜드·가격·인기도·자사 여부 입력 금지."""
    order = policy["quantization"]["graded_levels"]
    exact_score = 0.0
    partial_score = 0.0
    for target in requirements:
        candidate = levels.get(target.ingredient_key)
        relation = _relation(candidate, target, policy)
        if relation in {"exact", "higher"}:
            exact_score += 1.0
        elif relation == "lower" and candidate in order:
            partial_score += (order.index(candidate) + 1) / (order.index(target.target_level) + 1)
    return exact_score, partial_score


def _direct_active_pct(entry: dict[str, Any], key: str, rule: dict[str, Any]) -> float | None:
    """Only a directly reported active-ingredient percentage is comparable."""
    for item in entry.get("product_ingredients", []):
        if item.get("ingredient_key") != key or not item.get("present"):
            continue
        pct = item.get("pct_value")
        if (
            item.get("evidence_tier") not in rule["eligible_evidence_tiers"]
            or item.get("pct_basis") != rule["required_pct_basis"]
            or item.get("consumer_matching_level") not in {"low", "mid", "high"}
            or isinstance(pct, bool)
            or not isinstance(pct, (int, float))
            or not isfinite(pct)
            or pct < rule["sufficient_min_pct"]
        ):
            return None
        return float(pct)
    return None


def _apply_direct_concentration_tiebreak(candidates: list[tuple], policy: dict[str, Any]) -> None:
    """Reorder only directly comparable slots after coverage scoring.

    Unknown-strength and non-comparable products retain their positions. This
    is a relative preference, never a score penalty or an exclusion.
    """
    for key, rule in policy["matching"].get("direct_concentration_tiebreak", {}).items():
        groups: dict[tuple, list[tuple[int, float]]] = {}
        for index, candidate in enumerate(candidates):
            score, _, _, entry, _, exact, lower, _ = candidate
            if key not in exact and key not in lower:
                continue
            pct = _direct_active_pct(entry, key, rule)
            if pct is None:
                continue
            group = (score, entry["product"].get("category"), exact, lower)
            groups.setdefault(group, []).append((index, pct))
        for members in groups.values():
            if len(members) < 2:
                continue
            positions = [index for index, _ in members]
            originals = [candidates[index] for index in positions]
            ranked = sorted(
                zip(originals, [pct for _, pct in members]),
                key=lambda pair: (
                    pair[1] > rule["preferred_max_pct"],
                    pair[1] if pair[1] > rule["preferred_max_pct"] else 0,
                ),
            )
            for index, (candidate, _) in zip(positions, ranked):
                candidates[index] = candidate


def _entry_name(entry: dict[str, Any]) -> tuple[str, str, str]:
    product = entry["product"]
    return product["product_id"], product.get("brand") or "", product.get("name") or ""


def _match_outcome(
    policy: dict[str, Any],
    *,
    state: str,
    reason_code: str,
) -> ProductMatchOutcome:
    ux = policy["match_outcome_ux"]
    state_copy = ux[state]
    return ProductMatchOutcome(
        availability=state_copy["availability"],
        reason_code=reason_code,
        reason_ko=ux["reason_messages"][reason_code],
        headline_ko=state_copy["headline"],
        guidance_ko=tuple(state_copy["guidance"]),
        unsafe_fallback_used=False,
    )


def build_fulfillment(
    *,
    ingredient_plan: Iterable[Any],
    palette: dict[str, Any],
    catalog: dict[str, Any],
    registration_status: RegistrationStatus,
    confirmed_current_product_ids: Iterable[str] = (),
) -> FulfillmentResult:
    """현재 제품 평가와 시중 매칭을 실행하되 완전한 계획은 변경하지 않는다."""
    if registration_status not in {"registered", "partial", "unregistered"}:
        raise ValueError("registration_status must be registered, partial, or unregistered")
    current_ids = tuple(dict.fromkeys(confirmed_current_product_ids))
    if registration_status == "unregistered" and current_ids:
        raise ValueError("unregistered 상태에는 확인된 현재 제품 ID를 전달할 수 없습니다.")

    policy = load("product_fulfillment")
    requirements = _requirements(ingredient_plan, palette, policy)
    by_id = _catalog_map(catalog)
    copy = policy["consumer_copy"]

    if registration_status == "unregistered":
        return FulfillmentResult(
            registration_status=registration_status,
            match_outcome=_match_outcome(
                policy,
                state="registration_unavailable",
                reason_code="registration_unavailable",
            ),
            unmet_gaps=[
                UnmetGap(req.ingredient_key, req.display_ko, req.target_level, "registration_unavailable", None, copy["unregistered"])
                for req in requirements
            ],
            limitations_ko=[copy["unregistered"], copy["catalog"]],
        )

    assessments: list[CurrentProductAssessment] = []
    exact_filled: set[str] = set()
    lower_filled: dict[str, str] = {}
    unknown_filled: set[str] = set()
    for product_id in current_ids:
        entry = by_id.get(product_id)
        if entry is None:
            assessments.append(CurrentProductAssessment(product_id, "", "", "review_required", notes_ko=("제품 버전과 전성분 확인이 필요합니다.",)))
            continue
        if not is_catalog_entry_eligible(entry, policy):
            resolved_id, brand, name = _entry_name(entry)
            assessments.append(CurrentProductAssessment(resolved_id, brand, name, "review_required", notes_ko=("제품 버전과 전성분 확인이 필요합니다.",)))
            continue
        raw_levels, _ = _levels(entry)
        levels, _ = _matching_levels(entry, requirements, policy)
        exact, lower = _coverage(levels, requirements, policy)
        unknown = _unknown_strength_coverage(levels, requirements)
        excluded_hits = tuple(
            decision.ingredient_key
            for decision in ingredient_plan
            if decision.status == "excluded" and decision.ingredient_key in raw_levels
        )
        product_id, brand, name = _entry_name(entry)
        blocked = _internal_conflict(raw_levels, policy) or bool(excluded_hits)
        if blocked:
            decision: AssessmentDecision = "adjust"
            notes = ("현재 계획의 안전 제한과 함께 사용하기 전에 확인이 필요합니다.",)
        elif exact:
            decision = "keep"
            notes = ("현재 제품이 케어 방향의 일부를 충족합니다.",)
            exact_filled.update(exact)
        elif unknown:
            decision = "review_required"
            notes = ("성분은 확인했지만 농도 강도는 알 수 없습니다.",)
        else:
            decision = "review_required"
            notes = ("현재 계획 충족 여부를 확정하기 어렵습니다.",)
        if not blocked:
            for key in lower:
                lower_filled[key] = levels[key]
            unknown_filled.update(unknown)
        assessments.append(
            CurrentProductAssessment(
                product_id, brand, name, decision, exact, lower, unknown, notes
            )
        )

    candidates: list[tuple[tuple[float, float], int, str, dict[str, Any], dict[str, str], tuple[str, ...], tuple[str, ...], bool]] = []
    eligible_candidate_count = 0
    safety_blocked_relevant_count = 0
    excluded_keys = {
        decision.ingredient_key
        for decision in ingredient_plan
        if decision.status == "excluded"
    }
    for entry in by_id.values():
        product = entry["product"]
        if product["product_id"] in current_ids or not is_catalog_entry_eligible(entry, policy):
            continue
        eligible_candidate_count += 1
        # 내부 산 충돌과 안전 게이트 제외 성분은 카테고리 적합성 필터 전의
        # 실제 제품 성분으로 검사한다. 다른 성분을 채운다는 이유로 되살리지 않는다.
        raw_levels, _ = _levels(entry)
        levels, confidence = _matching_levels(entry, requirements, policy)
        exact, lower = _coverage(levels, requirements, policy)
        blocked = _internal_conflict(raw_levels, policy) or bool(excluded_keys & set(raw_levels))
        if blocked:
            if exact or lower:
                safety_blocked_relevant_count += 1
            continue
        if not exact and not lower:
            continue
        score = score_product(levels, requirements, policy)
        source_tie = 0 if product.get("source_type") == "market" else 1
        reference_only = any(confidence.get(key) == "low" for key in (*exact, *lower))
        candidates.append((score, source_tie, product["product_id"], entry, levels, exact, lower, reference_only))

    # 성분 충족 점수가 같은 후보에서만 직접 확인한 농도를 비교한다.
    # source_type은 score_product에 들어가지 않고 농도 선호보다 뒤에 적용된다.
    candidates.sort(key=lambda item: (-item[0][0], -item[0][1], item[1], item[2]))
    # Retain the relative positions of other categories, coverage and evidence quality.
    selection_labels = load("label_claims")["claims"]["fragrance_free"]["selection_labels"]
    equal_slots: dict[tuple, list[int]] = {}
    for i, (score, _, _, entry, _, exact, lower, reference_only) in enumerate(candidates):
        equal_slots.setdefault((score, entry["product"]["category"], exact, lower, reference_only), []).append(i)

    def explicit_fragrance_free(candidate):
        product = candidate[3]["product"]
        if any(c.get("claim") == "fragrance_free" for c in product.get("claim_conflicts", [])):
            return False
        return any(r.get("claim_key") == "fragrance_free" and
                   str(r.get("raw_label", "")).casefold() in selection_labels
                   for r in product.get("label_claim_evidence", []))

    for slots in equal_slots.values():
        ranked = sorted((candidates[i] for i in slots), key=explicit_fragrance_free, reverse=True)
        for i, candidate in zip(slots, ranked):
            candidates[i] = candidate
    _apply_direct_concentration_tiebreak(candidates, policy)
    selected: list[ProductMatch] = []
    selected_ids: set[str] = set()
    remaining = {req.ingredient_key for req in requirements} - exact_filled
    while remaining and len(selected) < policy["matching"]["max_products"]:
        useful = [item for item in candidates if item[2] not in selected_ids and set(item[5]) & remaining]
        if not useful:
            break
        item = useful[0]
        _, _, product_id, entry, _, exact, lower, reference_only = item
        product = entry["product"]
        new_exact = tuple(key for key in exact if key in remaining)
        selected.append(ProductMatch(product_id, product.get("brand") or "", product.get("name") or "", product.get("source_type") == "own", new_exact, lower, reference_only, registration_status == "partial"))
        selected_ids.add(product_id)
        exact_filled.update(exact)
        remaining -= set(exact)

    # 정확 충족이 없는 항목에만 가장 가까운 하향 후보를 하나 추가한다.
    for req in requirements:
        if req.ingredient_key in exact_filled or len(selected) >= policy["matching"]["max_products"]:
            continue
        if req.ingredient_key in lower_filled:
            # 현재 제품이 이미 같은 하향 수준을 제공하면 새 제품을 더 사게 하지
            # 않고 양자화 갭만 남긴다(불필요한 제품 변경 감소).
            continue
        lower_items = [item for item in candidates if req.ingredient_key in item[6]]
        if not lower_items:
            continue
        item = lower_items[0]
        _, _, product_id, entry, levels, exact, lower, reference_only = item
        lower_filled[req.ingredient_key] = levels[req.ingredient_key]
        if product_id not in selected_ids:
            product = entry["product"]
            remaining_exact = tuple(key for key in exact if key not in exact_filled)
            selected.append(ProductMatch(product_id, product.get("brand") or "", product.get("name") or "", product.get("source_type") == "own", remaining_exact, lower, reference_only, registration_status == "partial"))
            selected_ids.add(product_id)

    gaps: list[UnmetGap] = []
    for req in requirements:
        if req.ingredient_key in exact_filled:
            continue
        available = lower_filled.get(req.ingredient_key)
        if req.ingredient_key in unknown_filled:
            gap_type: Literal["no_product", "quantization", "unknown_strength"] = "unknown_strength"
        else:
            gap_type = "quantization" if available else "no_product"
        gaps.append(UnmetGap(req.ingredient_key, req.display_ko, req.target_level, gap_type, available, copy[gap_type]))

    if policy["matching"]["always_show_market_alternative_for_own"]:
        with_alternatives: list[ProductMatch] = []
        for match in selected:
            if not match.own_product:
                with_alternatives.append(match)
                continue
            covered = set(match.exact_coverage) | set(match.lower_coverage)
            market = next(
                (
                    item
                    for item in candidates
                    if item[1] == 0
                    and item[2] not in selected_ids
                    and covered & (set(item[5]) | set(item[6]))
                ),
                None,
            )
            alternative = _entry_name(market[3]) if market else None
            with_alternatives.append(replace(match, market_alternative=alternative))
        selected = with_alternatives

    limitations = [copy["catalog"]]
    if registration_status == "partial":
        limitations.insert(0, copy["partial"])

    if selected:
        outcome = _match_outcome(
            policy,
            state="matches_available",
            reason_code="matches_found",
        )
    elif not remaining:
        outcome = _match_outcome(
            policy,
            state="no_additional_product_needed",
            reason_code="current_products_cover_plan",
        )
    elif remaining and all(
        key in lower_filled or key in unknown_filled for key in remaining
    ):
        outcome = _match_outcome(
            policy,
            state="no_additional_product_needed",
            reason_code="no_better_candidate_than_current_products",
        )
    elif safety_blocked_relevant_count:
        outcome = _match_outcome(
            policy,
            state="zero_safe_candidate",
            reason_code="safety_constraints_excluded_candidates",
        )
    elif eligible_candidate_count == 0:
        outcome = _match_outcome(
            policy,
            state="zero_safe_candidate",
            reason_code="no_eligible_verified_candidate",
        )
    else:
        outcome = _match_outcome(
            policy,
            state="zero_safe_candidate",
            reason_code="no_matching_level_or_form",
        )
    return FulfillmentResult(
        registration_status=registration_status,
        match_outcome=outcome,
        current_products=assessments,
        product_matches=selected,
        unmet_gaps=gaps,
        limitations_ko=limitations,
    )
