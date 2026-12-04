"""추천 생성 (로드맵 4.5 / WP2.1 프로토타입).

입력: 지배 기전(방향) + 안전 게이트 상한(크기).
출력: '제품 리스트'가 아니라 '루틴'(순서/빈도/점진 도입 포함).

확정 팔레트(WP0.1)의 2층 구조를 반영:
- **고정층(fixed)**: 살리실릭애씨드·나이아신아마이드. 기능성 고시원료라 비중 조절 불가.
    기전 방향에 매칭되면 '채택(adopt)' = 고정 함량으로 루틴에 포함(cap 이 크기를 바꾸지 않음).
    단 내성이 매우 낮으면(gate band LOW) 점진 도입/패치테스트로 완충(안전 우선).
- **가변층(variable)**: AHA·시카. intensity = 방향가중치 × cap 으로 연속 조절.
- **게이트 지지층(gate_support)**: 판테놀·세라마이드. cap 에 **반비례**로 상향
    (내성 낮을수록 장벽 지지 강화). support = base + inverse_gain × (1 - cap).

병용 금지는 하드 제약으로 검사(예: BHA 고정 베이스 + AHA 산 중복 금지 → 고정층 유지).
결절/낭포 의심 등 referral 케이스는 추천하지 않고 의뢰 메시지만 반환.
"""

from __future__ import annotations

from .config_loader import ingredient_palette
from .schema import (
    ClaimFlag,
    ClassificationResult,
    DoseBand,
    Mechanism,
    RoutineRecommendation,
    RoutineStep,
    SafetyGateResult,
)


def _claim_flag(cfg: dict) -> ClaimFlag | None:
    """팔레트 성분 설정에서 표시·광고 클레임 플래그를 파싱. 미지정/오타는 None(무플래그).

    '배합 층위'와 '클레임 노출'은 독립 축이다. 기능성 고시원료라도 현재 스코프 밖
    기능성이면(surface_functional_claim=false) 배합은 fixed로 두되 기능성 클레임은
    노출하지 않고 GENERAL_INFO로 낮춘다. 스코프가 열리면 팔레트에서 해당 성분의
    surface_functional_claim만 true로 뒤집으면 기능성 노출로 전환된다.
    """
    raw = cfg.get("claim_flag")
    if not raw:
        return None
    try:
        flag = ClaimFlag(raw)
    except ValueError:
        return None
    if flag == ClaimFlag.FUNCTIONAL_APPROVED and not cfg.get("surface_functional_claim", False):
        return ClaimFlag.GENERAL_INFO
    return flag

# intensity → DoseBand 경계 (가변층)
_HIGH = 0.66
_MODERATE = 0.33

# 고자극(potent) 성분 판정 기준(가변층 빈도·점진도입 규칙용)
_POTENT = 0.55


def _dose_band(intensity: float) -> DoseBand:
    if intensity <= 0:
        return DoseBand.SKIP
    if intensity >= _HIGH:
        return DoseBand.HIGH
    if intensity >= _MODERATE:
        return DoseBand.MODERATE
    return DoseBand.LOW


def _frequency(potency: float, cap: float, band: DoseBand) -> tuple[str, bool]:
    """(빈도 문구, 점진도입 여부). 고자극일수록 / cap 이 낮을수록 보수적."""
    if potency >= _POTENT:
        if cap <= 0.34:
            return "주 2회로 시작해 내성 보며 증량", True
        if cap <= 0.67:
            return "격일", True
        return "매일(초기 2주는 점진 도입)", True
    return "매일", False


def _resolve_incompatibilities(
    present: set[str],
    variable_actives: dict[str, float],
    fixed_adopted: list[str],
    palette: dict,
) -> tuple[set[str], list[str]]:
    """병용 금지 하드 제약. 충돌 조합에서 성분을 제거하고 사유를 로그.

    policy:
      keep_fixed   : 그룹 내 fixed 성분을 남기고 variable 성분 제거(산 중복 등)
      keep_gentler : potency 가장 낮은 것만 남김
      keep_one     : intensity 가장 높은 것만 남김
    """
    excluded: list[str] = []
    ingredients = palette["ingredients"]

    def display(k: str) -> str:
        return ingredients[k]["display"]

    for rule in palette.get("incompatibilities", []):
        group = [g for g in rule["group"] if g in present]
        if len(group) < 2:
            continue

        policy = rule["policy"]
        if policy == "keep_fixed":
            keepers = [g for g in group if ingredients[g]["layer"] == "fixed"] or group[:1]
        elif policy == "keep_gentler":
            keepers = [min(group, key=lambda k: ingredients[k]["potency"])]
        else:  # keep_one
            keepers = [max(group, key=lambda k: variable_actives.get(k, 0.0))]

        for k in group:
            if k not in keepers and k in present:
                present.discard(k)
                variable_actives.pop(k, None)
                excluded.append(
                    f"{display(k)} 제외 — {rule['rule']} ({', '.join(display(x) for x in keepers)} 유지)"
                )
    return present, excluded


def _referral_routine(classification: ClassificationResult) -> RoutineRecommendation:
    return RoutineRecommendation(
        referral=True,
        message_ko=classification.explanation_ko,
        warnings_ko=["본 소견은 서비스 분석 범위를 벗어나 개인화 루틴을 생성하지 않습니다."],
    )


def recommend_from_directions(
    directions: dict[str, float],
    gate: SafetyGateResult,
    palette: dict | None = None,
    *,
    mixed_signals: bool = False,
) -> RoutineRecommendation:
    """중립 케어 방향 + 안전 게이트 → 루틴.

    소비자 서비스는 얼굴 사진 R&D의 ``Mechanism``을 입력 계약으로 재사용하지
    않는다. 이 함수가 공통 계산 경계이며, 구형 ``recommend``는 내부 R&D 분류를
    방향값으로 바꾼 뒤 여기로 위임한다.
    """
    palette = palette or ingredient_palette()
    ingredients = palette["ingredients"]

    unknown = sorted(set(directions) - set(ingredients))
    if unknown:
        raise ValueError(f"팔레트에 없는 케어 방향 성분입니다: {unknown}")

    directions = {k: v for k, v in directions.items() if not k.startswith("_")}

    # P0-H07 제한 라우팅은 제품 전체나 장벽 지지층을 없애지 않는다. 해당 팔레트
    # 성분만 방향 계산에서 제거하고, cap 감산과도 분리해 이중 처벌을 막는다.
    routed_out = set(gate.excluded_palette_keys)
    directions = {k: v for k, v in directions.items() if k not in routed_out}

    cap = gate.active_ratio_cap

    # --- 층위 분리 ---
    fixed_adopted: list[str] = []      # 고정층: 채택된 성분
    variable_actives: dict[str, float] = {}  # 가변층 non-support: intensity = weight × cap
    for name, weight in directions.items():
        if weight <= 0:
            continue
        if ingredients[name]["layer"] == "fixed":
            fixed_adopted.append(name)
        else:
            variable_actives[name] = weight * cap

    # --- 병용 금지 하드 제약 (고정 + 가변 통합 검사) ---
    present = set(fixed_adopted) | {n for n, v in variable_actives.items() if v > 0}
    present, excluded = _resolve_incompatibilities(present, variable_actives, fixed_adopted, palette)
    for name in sorted(routed_out):
        if name in ingredients:
            excluded.append(f"{ingredients[name]['display']} 제외 — 안전 제한 라우팅")
    fixed_adopted = [n for n in fixed_adopted if n in present]
    variable_actives = {n: v for n, v in variable_actives.items() if n in present and v > 0}

    # --- 게이트 지지층: cap 에 반비례 ---
    support_doses: dict[str, float] = {}
    for name, cfg in palette.get("gate_support", {}).items():
        if name.startswith("_"):
            continue
        support_doses[name] = min(1.0, cfg["base"] + cfg["inverse_gain"] * (1.0 - cap))

    # --- 루틴 조립 ---
    steps: list[RoutineStep] = []
    warnings: list[str] = list(gate.routing_reasons_ko)
    low_tolerance = gate.band == DoseBand.LOW

    steps.append(RoutineStep("AM", 1, "cleanser", display_ko="저자극 클렌저", frequency_ko="매일"))
    steps.append(RoutineStep("PM", 1, "cleanser", display_ko="저자극 클렌저", frequency_ko="매일"))
    order_pm = 2

    # 고정층 — 저녁. 비중 고정, band=FIXED.
    # 주의: '자유 배합 불가'(배합 축)는 항상 유지. '기능성 고시원료' 프레이밍(클레임 축)은
    # 현재 스코프에서 노출 결정(surface_functional_claim)이 있을 때만 붙인다.
    for name in fixed_adopted:
        cfg = ingredients[name]
        pct = cfg.get("fixed_pct", "")
        gradual = low_tolerance
        freq = "격일로 시작해 내성 보며 매일" if gradual else "매일"
        surface_functional = cfg.get("functional_notice") and cfg.get("surface_functional_claim", False)
        if surface_functional:
            note = f"{pct} 고정(기능성 승인 베이스 채택). 기능성 고시원료 — 자유 배합 불가."
        else:
            note = f"{pct} 고정 함량(자유 배합 불가)."
        if gradual:
            note += " 내성 낮아 점진 도입/패치테스트 권장."
        steps.append(RoutineStep(
            slot="PM", order=order_pm, kind="active_serum",
            ingredient=name, display_ko=ingredients[name]["display"],
            dose_band=DoseBand.FIXED, frequency_ko=freq, gradual=gradual, note_ko=note,
            claim_flag=_claim_flag(ingredients[name]),
        ))
        order_pm += 1

    # 가변층(방향×cap) — 저녁.
    for name, inten in sorted(variable_actives.items(), key=lambda kv: kv[1], reverse=True):
        band = _dose_band(inten)
        if band == DoseBand.SKIP:
            continue
        potency = ingredients[name]["potency"]
        freq, gradual = _frequency(potency, cap, band)
        note = ingredients[name].get("claim_note", "") or ingredients[name].get("kr_note", "")
        steps.append(RoutineStep(
            slot="PM", order=order_pm, kind="active_serum",
            ingredient=name, display_ko=ingredients[name]["display"],
            dose_band=band, frequency_ko=freq, gradual=gradual, note_ko=note,
            claim_flag=_claim_flag(ingredients[name]),
        ))
        order_pm += 1

    if not fixed_adopted and not variable_actives and directions:
        warnings.append("내성 상한/병용 제약으로 이번 회차에는 활성 성분 없이 진정·장벽 위주로 구성했습니다.")

    # 게이트 지지층(장벽) — AM/PM 공통. cap 낮을수록 상향.
    am_order = 2
    for name, inten in support_doses.items():
        band = _dose_band(inten)
        note = ingredients[name].get("kr_note", "")
        if low_tolerance:
            note = "내성 낮아 장벽 지지 강화. " + note
        steps.append(RoutineStep(
            slot="AM", order=am_order, kind="barrier_support",
            ingredient=name, display_ko=ingredients[name]["display"],
            dose_band=band, frequency_ko="매일", note_ko=note,
            claim_flag=_claim_flag(ingredients[name]),
        ))
        am_order += 1

    # 마무리: 보습 + 자외선 차단
    steps.append(RoutineStep("AM", am_order, "moisturizer", display_ko="보습 크림", frequency_ko="매일"))
    steps.append(RoutineStep("AM", am_order + 1, "spf", display_ko="자외선 차단제 SPF30+",
                             frequency_ko="매일", note_ko="활성 성분 사용 시 필수"))
    steps.append(RoutineStep("PM", order_pm, "moisturizer", display_ko="보습 크림", frequency_ko="매일"))

    if low_tolerance:
        warnings.append("내성 신호가 낮아 전반적으로 보수적으로 구성했습니다. 자극 시 즉시 중단하세요.")
    if mixed_signals:
        warnings.append("여러 케어 방향이 함께 선택되어 안전 제한과 병용 규칙을 먼저 적용했습니다.")

    return RoutineRecommendation(
        referral=False,
        steps=steps,
        excluded_ko=excluded,
        warnings_ko=warnings,
    )


def recommend(
    classification: ClassificationResult,
    gate: SafetyGateResult,
    palette: dict | None = None,
) -> RoutineRecommendation:
    """내부 R&D 분류 + 안전 게이트 → 루틴 (호환 경로)."""
    palette = palette or ingredient_palette()

    # --- referral: 추천하지 않음(원칙 1.5) ---
    if classification.referral:
        return _referral_routine(classification)

    if classification.mechanism == Mechanism.INDETERMINATE:
        directions: dict[str, float] = {}
    else:
        directions = palette["mechanism_direction"].get(
            classification.mechanism.value, palette["mechanism_direction"]["mixed"]
        )
    return recommend_from_directions(
        directions,
        gate,
        palette,
        mixed_signals=classification.is_mixed,
    )
