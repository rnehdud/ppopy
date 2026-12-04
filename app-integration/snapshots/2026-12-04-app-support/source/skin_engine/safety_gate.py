"""안전 게이트 (로드맵 4.4).

활성 성분 비중의 '상한(cap)'을 결정한다. 분류 모듈과 완전히 독립:
- 입력이 다르다: 설문 응답 + 이미지의 미만성 홍반/각질 신호만 사용. 병변 수·기전은 보지 않는다.
- 함수가 다르다: 방향(classifier)과 크기(여기)를 서로 다른 함수로 분리(원칙 1.4).

핵심 원칙(1.3): cap 은 상태의 심각도가 아니라 오직 내성으로 결정한다.
심할수록 올리지 않는다. 내성이 낮으면(자극 이력/건조/홍반 등) 오히려 cap 을 낮춘다.
따라서 이 함수에는 '심각도를 올리는' 항이 존재하지 않는다 — 페널티(감산)만 있다.

규칙/페널티 값은 전부 config(safety_gate_rules.json)에서 로드.
"""

from __future__ import annotations

from .config_loader import safety_gate_rules
from .schema import (
    DoseBand,
    FeatureSet,
    SafetyGateResult,
    SurveyResponse,
)


def _band(cap: float, cfg: dict) -> DoseBand:
    b = cfg["bands"]
    if cap <= b["low_max"]:
        return DoseBand.LOW
    if cap <= b["moderate_max"]:
        return DoseBand.MODERATE
    return DoseBand.HIGH


def evaluate(
    survey: SurveyResponse,
    features: FeatureSet | None = None,
    cfg: dict | None = None,
) -> SafetyGateResult:
    """설문(+이미지 보조 신호) → 활성 성분 비중 상한.

    features 는 미만성 홍반/각질 신호에만 쓴다(선택). None 이면 설문만으로 게이트 구성.
    """
    cfg = cfg or safety_gate_rules()
    pen = cfg["penalties"]

    cap = cfg["base_cap"]
    reasons: list[str] = []
    excluded_palette_keys: set[str] = set()
    routing_reasons: list[str] = []

    def apply(key: str):
        nonlocal cap
        cap -= pen[key]["value"]
        reasons.append(pen[key]["reason"])

    # --- 설문 기반(내성 proxy) ---
    if survey.irritation_history:
        apply("irritation_history")
    if survey.retinoid_in_use:
        apply("active_retinoid_in_use")
    if len(survey.current_actives) >= cfg["multiple_actives_threshold"]:
        apply("multiple_actives_in_use")

    td = cfg["tightness_dryness"]
    if survey.tightness_dryness_score >= td["high_threshold"]:
        apply("high_tightness_dryness")

    # --- 이미지 보조 신호(장벽 게이트 보조, 원칙 1.6) ---
    if features is not None:
        # 신뢰도 낮은 신호는 게이트에 반영하지 않는다(불확실하면 밀어붙이지 않음, 1.5).
        if features.diffuse_erythema.value > 0 and features.diffuse_erythema.confidence.value >= 2:
            apply("diffuse_erythema_signal")
        if features.scaling.value > 0 and features.scaling.confidence.value >= 2:
            apply("scaling_signal")

    # --- 제한 라우팅 ---
    # 피부과 치료 여부는 종류·약명·질환을 수집하거나 추론하지 않는 단일 상태다.
    # cap 감산에는 쓰지 않고, in_use/unknown일 때 같은 보수적 성분 제한만 적용한다.
    treatment_rule = cfg.get("routing", {}).get("dermatology_treatment_status", {})
    if (
        treatment_rule.get("enabled")
        and survey.dermatology_treatment_status in treatment_rule.get("restricted_values", [])
    ):
        rule = treatment_rule
        excluded_palette_keys.update(rule.get("excluded_palette_keys", []))
        reasons_by_value = rule.get("reasons_by_value", {})
        reason = reasons_by_value.get(survey.dermatology_treatment_status) or rule.get("reason")
        if reason and reason not in routing_reasons:
            routing_reasons.append(reason)

    cap = max(cfg["hard_floor"], round(cap, 3))

    if not reasons:
        reasons.append("특별한 내성 저하 요인이 확인되지 않았습니다.")

    return SafetyGateResult(
        active_ratio_cap=cap,
        band=_band(cap, cfg),
        reasons_ko=reasons,
        excluded_palette_keys=sorted(excluded_palette_keys),
        routing_reasons_ko=routing_reasons,
    )
