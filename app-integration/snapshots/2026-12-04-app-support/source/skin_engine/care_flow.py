"""소비자 케어 서비스의 합성 E2E 계약(P2-A04).

얼굴 사진·의학 분류 모듈을 import하지 않고, 구조화 문진에서 악화 요인 안내,
안전 게이트, 6성분 팔레트 계산을 한 번에 연결한다. 실제 사용자 설문 노출은
직접 real_user 요청은 차단하고, P3-A00 보호 동의 gateway와 P3-H01 운영자 승인 전 fail-closed다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .config_loader import load, ingredient_palette
from .recommendation import recommend_from_directions
from .product_fulfillment import FulfillmentResult, build_fulfillment
from .safety_gate import evaluate
from .schema import DoseBand, RoutineRecommendation, SafetyGateResult, SurveyResponse, _assert_consumer_response_safe
from .consumer_care_delivery import validate_care_plan_routine


DeploymentContext = Literal["synthetic_test", "real_user"]
ProductContextStatus = Literal["registered", "partial", "unregistered"]


@dataclass(frozen=True)
class CareIntake:
    """최소 소비자 케어 입력. 사진·질환명·약명은 받지 않는다."""

    survey: SurveyResponse
    care_priorities: list[str] = field(default_factory=list)
    aggravating_answers: dict[str, bool] = field(default_factory=dict)
    product_context_status: ProductContextStatus = "unregistered"
    confirmed_current_product_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AggravatingFactorAdvice:
    factor_id: str
    display_ko: str
    guidance_ko: str
    positive_answer_count: int


@dataclass(frozen=True)
class PaletteDecision:
    ingredient_key: str
    display_ko: str
    status: Literal["selected", "support", "excluded", "not_prioritized"]
    dose_band: DoseBand
    reason_ko: str


@dataclass
class CareFlowResult:
    aggravating_factors: list[AggravatingFactorAdvice]
    safety_gate: SafetyGateResult
    ingredient_plan: list[PaletteDecision]
    routine: RoutineRecommendation
    limitations_ko: list[str]
    real_user_collection_enabled: bool
    fulfillment: FulfillmentResult | None = None

    def to_api_response(self) -> dict:
        """표시 순서를 계약으로 고정한 소비자 응답."""
        sections = [
            {
                "type": "aggravating_factors",
                "items": [
                    {
                        "factor": item.display_ko,
                        "guidance": item.guidance_ko,
                    }
                    for item in self.aggravating_factors
                ],
            },
            {
                "type": "ingredient_plan",
                "items": [
                    {
                        "ingredient": item.display_ko,
                        "status": item.status,
                        "dose": item.dose_band.label_ko,
                        "reason": item.reason_ko,
                    }
                    for item in self.ingredient_plan
                ],
            },
            {
                "type": "routine",
                "items": [
                    {
                        "slot": step.slot,
                        "order": step.order,
                        "kind": step.kind,
                        "ingredient": step.display_ko,
                        "dose": step.dose_band.label_ko,
                        "frequency": step.frequency_ko,
                        "gradual_introduction": step.gradual,
                    }
                    for step in self.routine.steps
                ],
            },
        ]
        if self.fulfillment is not None:
            sections.extend(self.fulfillment.to_sections())
        disclaimers = list(self.limitations_ko)
        if self.fulfillment is not None:
            disclaimers.extend(self.fulfillment.limitations_ko)
        sections.append({"type": "disclaimers", "items": list(dict.fromkeys(disclaimers))})
        response = {
            "schema_version": "0.2.0",
            "sections": sections,
            "safety": {
                "tolerance_level": self.safety_gate.band.label_ko,
                "excluded_combinations": list(self.routine.excluded_ko),
                "warnings": list(self.routine.warnings_ko),
            },
        }
        _assert_consumer_response_safe(response)
        validate_care_plan_routine(sections[1]["items"], sections[2]["items"])
        return response


def _aggravating_factor_advice(answers: dict[str, bool], config: dict) -> list[AggravatingFactorAdvice]:
    runtime = config["runtime_evaluator"]
    factor_cfg = runtime["factors"]
    allowed_answer_ids = {
        answer_id
        for item in factor_cfg.values()
        for answer_id in item["answer_ids"]
    }
    unknown = sorted(set(answers) - allowed_answer_ids)
    if unknown:
        raise ValueError(f"정의되지 않은 악화 요인 문항입니다: {unknown}")
    if any(type(value) is not bool for value in answers.values()):
        raise TypeError("악화 요인 응답은 bool이어야 합니다.")

    candidates: list[tuple[int, int, AggravatingFactorAdvice]] = []
    for priority, factor_id in enumerate(runtime["factor_priority"]):
        rule = factor_cfg[factor_id]
        positives = sum(bool(answers.get(answer_id, False)) for answer_id in rule["answer_ids"])
        if positives < rule["minimum_positive_answers"]:
            continue
        candidates.append(
            (
                -positives,
                priority,
                AggravatingFactorAdvice(
                    factor_id=factor_id,
                    display_ko=config["factors"][factor_id]["display"],
                    guidance_ko=rule["guidance_ko"],
                    positive_answer_count=positives,
                ),
            )
        )
    candidates.sort(key=lambda item: (item[0], item[1]))
    maximum = config["gate_policy"]["max_simultaneous"]
    return [item[2] for item in candidates[:maximum]]


def _care_directions(priorities: list[str], palette: dict) -> dict[str, float]:
    mapping = palette["care_priority_direction"]
    allowed = {key for key in mapping if not key.startswith("_")}
    unknown = sorted(set(priorities) - allowed)
    if unknown:
        raise ValueError(f"정의되지 않은 케어 방향입니다: {unknown}")

    directions: dict[str, float] = {}
    for priority in dict.fromkeys(priorities):
        for ingredient, weight in mapping[priority].items():
            directions[ingredient] = max(directions.get(ingredient, 0.0), weight)
    return directions


def _palette_plan(routine: RoutineRecommendation, palette: dict) -> list[PaletteDecision]:
    selected_steps = {step.ingredient: step for step in routine.steps if step.ingredient}
    exclusions = " ".join(routine.excluded_ko)
    decisions: list[PaletteDecision] = []
    for ingredient_key, cfg in palette["ingredients"].items():
        step = selected_steps.get(ingredient_key)
        if step is not None:
            status: Literal["selected", "support", "excluded", "not_prioritized"] = (
                "support" if step.kind == "barrier_support" else "selected"
            )
            reason = "안전 게이트 지지층" if status == "support" else "선택한 케어 방향과 안전 제한을 반영"
            band = step.dose_band
        elif cfg["display"] in exclusions:
            status = "excluded"
            reason = "안전 제한 또는 병용 금지 적용"
            band = DoseBand.SKIP
        else:
            status = "not_prioritized"
            reason = "이번 케어 방향의 우선 성분이 아님"
            band = DoseBand.SKIP
        decisions.append(PaletteDecision(ingredient_key, cfg["display"], status, band, reason))
    return decisions


def run_care_flow(
    intake: CareIntake,
    *,
    deployment_context: DeploymentContext = "synthetic_test",
    catalog: dict[str, Any] | None = None,
    real_user_gate_authorized: bool = False,
) -> CareFlowResult:
    """문진 → 악화 요인 → 안전 게이트 → 완전한 6성분 계획을 실행한다."""
    aggravating_config = load("aggravating_factors")
    runtime = aggravating_config["runtime_evaluator"]
    if deployment_context == "real_user" and not (
        runtime["real_user_exposure_enabled"] or real_user_gate_authorized
    ):
        raise PermissionError("승인된 동의·연령·운영 gateway 밖에서는 실제 사용자 설문을 실행할 수 없습니다.")
    if deployment_context not in {"synthetic_test", "real_user"}:
        raise ValueError("deployment_context must be synthetic_test or real_user")
    if intake.product_context_status not in {"registered", "partial", "unregistered"}:
        raise ValueError("product_context_status must be registered, partial, or unregistered")

    factors = _aggravating_factor_advice(intake.aggravating_answers, aggravating_config)
    gate = evaluate(intake.survey, features=None)
    palette = ingredient_palette()
    directions = _care_directions(intake.care_priorities, palette)
    routine = recommend_from_directions(
        directions,
        gate,
        palette,
        mixed_signals=len(set(intake.care_priorities)) > 1,
    )
    limitations: list[str] = []
    if intake.product_context_status == "unregistered":
        limitations.append(
            "사용 중인 제품이 등록되지 않아 현재 루틴의 성분 중복·병용 가능성과 제품 유지·조정 여부는 평가하지 못했습니다."
        )
    ingredient_plan = _palette_plan(routine, palette)
    fulfillment = None
    if catalog is not None:
        fulfillment = build_fulfillment(
            ingredient_plan=ingredient_plan,
            palette=palette,
            catalog=catalog,
            registration_status=intake.product_context_status,
            confirmed_current_product_ids=intake.confirmed_current_product_ids,
        )
    return CareFlowResult(
        aggravating_factors=factors,
        safety_gate=gate,
        ingredient_plan=ingredient_plan,
        routine=routine,
        limitations_ko=limitations,
        real_user_collection_enabled=(
            runtime["real_user_exposure_enabled"] or real_user_gate_authorized
        ),
        fulfillment=fulfillment,
    )
