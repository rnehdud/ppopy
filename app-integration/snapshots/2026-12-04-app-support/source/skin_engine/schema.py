"""데이터 스키마 (로드맵 4.6 / 4.7).

모든 모듈이 공유하는 데이터 계약. 원칙:
- 측정한 것(카메라 신호)과 추론한 것(설문 proxy)을 필드 레벨에서 분리한다(1.1).
- 모든 신호에는 신뢰도(confidence)를 함께 담는다(4.7).
- 민감정보(설문 원본, 사진 경로)는 별도 컨테이너로 분리해 나중에 암호화/파기 적용이 쉽게 한다(6).
- 내부 임계값/가중치 수치는 to_api_response()에서 노출하지 않는다(4.7 / 7).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Optional


# --------------------------------------------------------------------------- #
# 열거형
# --------------------------------------------------------------------------- #
class Confidence(Enum):
    """신호/결과 신뢰도. 정수 순서로 min() 비교가 가능하도록 값 부여."""
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    @property
    def label_ko(self) -> str:
        return {1: "낮음", 2: "보통", 3: "높음"}[self.value]


class Mechanism(Enum):
    """지배 기전(로드맵 4.3)."""
    COMEDONAL = "comedonal"        # 면포성 우세
    INFLAMMATORY = "inflammatory"  # 염증성 우세
    SEBORRHEIC = "seborrheic"      # 피지과다형 우세
    MIXED = "mixed"                # 혼합형(경계 케이스, 보수적 처리)
    NODULOCYSTIC = "nodulocystic"  # 결절/낭포 의심 → 스코프 아웃, 피부과 의뢰
    INDETERMINATE = "indeterminate"  # 뚜렷한 소견 없음/불충분

    @property
    def label_ko(self) -> str:
        return {
            "comedonal": "면포성 우세",
            "inflammatory": "염증성 우세",
            "seborrheic": "피지과다형 우세",
            "mixed": "혼합형",
            "nodulocystic": "결절/낭포 의심",
            "indeterminate": "뚜렷한 소견 없음",
        }[self.value]


# 내부 R&D 분류를 소비자 응답의 중립 신호로 바꾸는 닫힌 allowlist다.
# 새 Mechanism을 추가하고 이 표를 갱신하지 않으면 API 직렬화가 실패해야 한다.
_CONSUMER_SIGNAL_ALLOWLIST: dict[Mechanism, tuple[str, str]] = {
    Mechanism.COMEDONAL: ("texture_congestion_tendency", "피부 결·모공 막힘 경향"),
    Mechanism.INFLAMMATORY: ("redness_tendency", "붉음 경향"),
    Mechanism.SEBORRHEIC: ("surface_oil_tendency", "피부 표면 유분 경향"),
    Mechanism.MIXED: ("mixed_visible_signals", "여러 가시 신호가 함께 관찰됨"),
    Mechanism.NODULOCYSTIC: ("professional_review_recommended", "화장품 범위를 벗어날 수 있는 신호"),
    Mechanism.INDETERMINATE: ("insufficient_visible_signal", "뚜렷한 가시 신호 없음"),
}
_CONSUMER_PROHIBITED_TERMS = (
    "면포성",
    "염증성",
    "피지과다형",
    "결절",
    "낭포",
    "여드름 등급",
    "진단",
)


def _assert_consumer_response_safe(value) -> None:
    """소비자 DTO에 내부 의학 분류어가 섞이면 조용히 내보내지 않고 실패한다."""
    if isinstance(value, str):
        found = [term for term in _CONSUMER_PROHIBITED_TERMS if term in value]
        if found:
            raise ValueError(f"소비자 응답 금지 문구가 포함됐습니다: {found}")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_consumer_response_safe(key)
            _assert_consumer_response_safe(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _assert_consumer_response_safe(item)


class DoseBand(Enum):
    """성분 비중의 정성 밴드(수치 비노출용)."""
    SKIP = "skip"
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    FIXED = "fixed"   # 고정층: 비중 조절 불가, 기능성 승인 베이스 고정 함량

    @property
    def label_ko(self) -> str:
        return {
            "skip": "미포함", "low": "소량", "moderate": "중간",
            "high": "높음", "fixed": "고정",
        }[self.value]


class ClaimFlag(Enum):
    """성분별 표시·광고 클레임 상태(화장품법·표시광고 실증제).

    리포트/마케팅 문구가 넘지 말아야 할 규제 경계를 **성분 수준에서 고정**한다.
    자유텍스트 대신 이 플래그를 단일 진실원(single source of truth)으로 삼아,
    운영자(조제관리사) 표시광고 검수와 리포트 렌더링(WP3.1)이 일관되게 동작하도록 한다.

    ⚠️ '배합 층위'(fixed/variable)와 '클레임 노출'은 독립 축이다. 기능성 고시원료라도
    현재 스코프 밖 기능성이면(예: 나이아신아마이드의 미백) 배합은 고정층으로 두되
    기능성 클레임은 노출하지 않고 GENERAL_INFO로 낮춘다. 이 낮춤은 팔레트의
    surface_functional_claim 플래그로 제어한다(recommendation._claim_flag 참조).
    """
    FUNCTIONAL_APPROVED = "functional_approved"  # 기능성 고시원료·승인 베이스: 고시된 기능성 문구만 사용 가능
    GENERAL_RESTRAINED = "general_restrained"    # 일반 화장품·기능성 미고시: 효능·효과 표현 금지, 완곡 문구만
    GENERAL_MILD = "general_mild"                # 일반 화장품: 진정·보습 수준 문구만
    GENERAL_INFO = "general_info"                # 기능성이 있으나 스코프 밖이라 미노출: 일반적 사용 맥락만 정보성 표시

    @property
    def label_ko(self) -> str:
        return {
            "functional_approved": "기능성 고시(승인 문구만)",
            "general_restrained": "효능표현 제한",
            "general_mild": "진정·보습 수준",
            "general_info": "일반 정보(기능성 미노출)",
        }[self.value]

    @property
    def guidance_ko(self) -> str:
        """운영자 검수·리포트 렌더링용 문구 가이드(경계선)."""
        return {
            "functional_approved": (
                "기능성 고시원료. 심사·보고된 승인 베이스에 한해 고시된 기능성 문구만 사용 가능. "
                "함량·문구 임의 변경 금지, 고시 범위 밖 효능 표현 금지."
            ),
            "general_restrained": (
                "기능성 미고시 성분. 효능·효과(예: 각질제거) 표현 금지. "
                "'피부 결 정돈에 도움' 수준의 완곡 문구만 사용."
            ),
            "general_mild": (
                "일반 화장품. 진정·보습 수준 문구만 사용. 의학적·기능성 효능 표현 금지."
            ),
            "general_info": (
                "기능성 고시원료이나 현재 스코프 밖 기능성이라 기능성 인증을 노출하지 않는다. "
                "성분의 일반적 사용 맥락(예: '피지조절에 흔히 쓰이는 성분')만 정보성으로 표시. "
                "스코프 확대 시 surface_functional_claim 플래그로 노출 전환."
            ),
        }[self.value]


# --------------------------------------------------------------------------- #
# 입력: 설문 (추론 축 / 민감정보)
# --------------------------------------------------------------------------- #
@dataclass
class SurveyResponse:
    """설문 응답. 안전 게이트 입력. 분류(classifier)는 이 데이터를 보지 않는다(모듈 독립, 4.4)."""
    irritation_history: bool = False          # 자극 이력
    current_actives: list[str] = field(default_factory=list)  # 현재 사용 중 액티브 성분명
    retinoid_in_use: bool = False             # 레티노이드 등 고자극 액티브 사용 중
    dermatology_treatment_status: str = "none"  # none | in_use | unknown. 약·질환 종류는 수집·추론하지 않음
    tightness_dryness_score: int = 0          # 당김/건조감 0~4
    notes: str = ""

    @classmethod
    def from_dermatology_medication_status(
        cls,
        status: str,
        **kwargs,
    ) -> "SurveyResponse":
        """사용자용 단일 치료 상태를 최소 입력 계약으로 정규화한다.

        UI와 내부 스키마 모두 약 이름·용량·종류·진단을 받거나 추론하지 않고
        ``none | in_use | unknown``만 유지한다.
        """
        if status not in {"none", "in_use", "unknown"}:
            raise ValueError("dermatology medication status must be none, in_use, or unknown")
        return cls(dermatology_treatment_status=status, **kwargs)


# --------------------------------------------------------------------------- #
# 측정 축: 이미지 품질 & 특징
# --------------------------------------------------------------------------- #
@dataclass
class QualityReport:
    """전처리 품질 체크 결과(로드맵 4.1)."""
    passed: bool
    valid_frame_count: int = 0
    reasons: list[str] = field(default_factory=list)   # 실패/경고 사유(사람이 읽는 문장)
    retake_requested: bool = False


@dataclass
class Signal:
    """단일 측정 신호 + 신뢰도(측정한 것)."""
    value: float
    confidence: Confidence = Confidence.MEDIUM
    note: str = ""


@dataclass
class FeatureSet:
    """특징 추출 결과(로드맵 4.2). 카메라에서 직접 잡은 신호만 담는다(측정 축)."""
    lesion_count_total: Signal
    lesion_count_inflamed: Signal          # 상대 적색 편차가 큰(붉은) 병변 수
    lesion_count_noninflamed: Signal       # 면포성(비염증) 병변 수
    large_lesion_count: Signal             # 대형 병변 수(결절/낭포 트리아지용)
    redness_relative_deviation: Signal     # 병변 a* - 정상피부 a* (상대값)
    gloss_tzone_ratio: Signal              # T존 specular 반사 픽셀 비율
    gloss_uzone_ratio: Signal
    diffuse_erythema: Signal               # 미만성 홍반(안전 게이트 보조 신호)
    scaling: Signal                        # 각질/인설(안전 게이트 보조 신호)
    roi_area_px: float = 0.0
    overall_confidence: Confidence = Confidence.MEDIUM


# --------------------------------------------------------------------------- #
# 결과: 분류 / 안전 게이트 / 추천
# --------------------------------------------------------------------------- #
@dataclass
class ClassificationResult:
    """지배 기전 분류 결과(로드맵 4.3)."""
    mechanism: Mechanism
    is_mixed: bool
    referral: bool                          # True면 추천 대신 피부과 의뢰
    confidence: Confidence
    evidence: dict[str, float]              # 내부 evidence 점수(API 비노출)
    explanation_ko: str                     # 사람이 읽는 소견 문장


@dataclass
class SafetyGateResult:
    """안전 게이트 결과(로드맵 4.4). cap 은 내성으로만 결정."""
    active_ratio_cap: float                 # 0~1 활성 성분 비중 상한
    band: DoseBand                          # cap 의 정성 밴드
    reasons_ko: list[str]                   # 왜 이 상한이 나왔는지(사람이 읽는 사유)
    excluded_palette_keys: list[str] = field(default_factory=list)  # 제한 라우팅으로 뺄 성분만
    routing_reasons_ko: list[str] = field(default_factory=list)     # cap 감산과 분리된 설명


@dataclass
class RoutineStep:
    slot: str                               # "AM" / "PM"
    order: int
    kind: str                               # cleanser / active_serum / soothing / moisturizer / spf
    ingredient: Optional[str] = None        # 성분 키(있으면)
    display_ko: str = ""
    dose_band: DoseBand = DoseBand.SKIP
    frequency_ko: str = "매일"
    gradual: bool = False                   # 점진적 도입 여부
    note_ko: str = ""
    claim_flag: Optional[ClaimFlag] = None  # 표시·광고 클레임 경계(활성 성분에만 설정)


@dataclass
class RoutineRecommendation:
    """추천 결과(로드맵 4.5). '제품 리스트'가 아니라 '루틴'."""
    referral: bool
    steps: list[RoutineStep] = field(default_factory=list)
    excluded_ko: list[str] = field(default_factory=list)   # 병용 금지로 제외된 조합
    warnings_ko: list[str] = field(default_factory=list)
    message_ko: str = ""                                    # 의뢰 등 상위 메시지


# --------------------------------------------------------------------------- #
# 기록 (로드맵 4.6). 민감정보 분리.
# --------------------------------------------------------------------------- #
@dataclass
class SensitiveBlock:
    """민감정보 컨테이너. 나중에 이 블록만 암호화/파기하면 되도록 분리(로드맵 6)."""
    photo_paths: list[str] = field(default_factory=list)   # 사진 9장 경로
    survey: Optional[SurveyResponse] = None


@dataclass
class AnalysisRecord:
    """단일 분석 세션 기록(로드맵 4.6)."""
    user_id: str
    captured_at: float = field(default_factory=lambda: time.time())
    quality: Optional[QualityReport] = None
    features: Optional[FeatureSet] = None
    classification: Optional[ClassificationResult] = None
    safety_gate: Optional[SafetyGateResult] = None
    recommendation: Optional[RoutineRecommendation] = None
    verification_label: Optional[str] = None   # 검증 라벨(있는 경우)
    verifier: Optional[str] = None             # 검증자(있는 경우)
    remarks: str = ""
    sensitive: SensitiveBlock = field(default_factory=SensitiveBlock)

    def to_api_response(self) -> dict:
        """소비자 경계용 정성 응답(로드맵 4.7 / 7).

        내부 임계값·가중치·raw evidence·의학 분류·민감정보는 노출하지 않는다.
        닫힌 중립 신호 allowlist와 행동 라우팅만 반환한다.
        """
        resp: dict = {"schema_version": "0.1.0"}

        def finalize() -> dict:
            _assert_consumer_response_safe(resp)
            return resp

        if self.quality is not None and not self.quality.passed:
            resp["status"] = "retake_requested"
            resp["reasons"] = self.quality.reasons
            return finalize()

        c = self.classification
        if c is not None:
            try:
                signal_code, signal_label = _CONSUMER_SIGNAL_ALLOWLIST[c.mechanism]
            except KeyError as exc:
                raise ValueError(f"소비자 신호 allowlist에 없는 내부 분류입니다: {c.mechanism!r}") from exc
            resp["assessment"] = {
                "signal": signal_code,
                "signal_label": signal_label,
                "confidence": c.confidence.label_ko,
                "multiple_signals": c.is_mixed,
            }
            if c.referral:
                resp["status"] = "referral"
                resp["referral_message"] = "화장품 안내 범위를 벗어날 수 있어 전문가 상담을 권장합니다."
                return finalize()

        g = self.safety_gate
        if g is not None:
            resp["tolerance_gate"] = {
                "level": g.band.label_ko,   # low/moderate/high → 소량/중간/높음 (raw cap 비노출)
                "guidance": {
                    DoseBand.LOW: "자극 가능성을 낮추기 위해 단순하고 보수적인 루틴으로 안내합니다.",
                    DoseBand.MODERATE: "피부 반응을 확인하며 단계적으로 도입합니다.",
                    DoseBand.HIGH: "피부 반응을 확인하며 권장 범위에서 시작합니다.",
                    DoseBand.FIXED: "정해진 사용 기준을 따릅니다.",
                    DoseBand.SKIP: "현재는 활성 성분을 추가하지 않습니다.",
                }[g.band],
            }

        r = self.recommendation
        if r is not None:
            resp["status"] = "ok"
            resp["routine"] = [
                {
                    "slot": s.slot,
                    "order": s.order,
                    "kind": s.kind,
                    "ingredient": s.display_ko,
                    "dose": s.dose_band.label_ko,
                    "frequency": s.frequency_ko,
                    "gradual_introduction": s.gradual,
                    "note": s.note_ko,
                    # 표시·광고 클레임 경계(활성 성분에만). 리포트/문구 검수용.
                    **({"claim_status": s.claim_flag.label_ko,
                        "claim_guidance": s.claim_flag.guidance_ko}
                       if s.claim_flag is not None else {}),
                }
                for s in r.steps
            ]
            resp["excluded_combinations"] = r.excluded_ko
            resp["warnings"] = r.warnings_ko
        return finalize()

    def to_storage_dict(self) -> dict:
        """DB 저장용 전체 dict(민감정보 포함). 내부용."""
        return asdict(self)
