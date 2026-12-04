"""사용자 보유 제품을 안전하게 식별·검토하기 위한 상태 기반 resolver.

검색 전용 MVP에서는 제품명 검색만 활성화한다. 이 모듈은 검색 정확도를
주장하지 않으며, 어느 후보 경로도
사용자 확인과 유효한 전성분 검증을 건너뛰어 추천 가능 상태로 만들 수 없게 한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable

from . import config_loader


class ResolutionError(ValueError):
    """허용되지 않은 상태 전이나 확인되지 않은 자동 확정을 거부한다."""


@dataclass(frozen=True)
class ProductCandidate:
    """외부 DB·내부 카탈로그·검색이 만든 후보. 후보 자체는 확정값이 아니다."""

    product_id: str
    label: str
    option: str
    source: str
    evidence_ref: str


@dataclass(frozen=True)
class IngredientEvidence:
    """전성분 원문과 출처. OCR·자동값은 owner_verified가 될 수 없다."""

    raw_ingredients: str
    source: str
    evidence_ref: str
    normalized_ingredients: tuple[str, ...] = ()
    owner_modified: bool = False
    owner_verified: bool = False
    verified_by_automation: bool = False


@dataclass(frozen=True)
class ReviewItem:
    reason: str
    detail: str = ""
    evidence_source: str | None = None
    evidence_ref: str | None = None


@dataclass(frozen=True)
class ProductResolution:
    """제품 한 건의 상태와, 자동값을 재현할 수 있는 최소한의 근거 참조."""

    capture_id: str
    status: str
    candidates: tuple[ProductCandidate, ...] = ()
    confirmed_candidate: ProductCandidate | None = None
    ingredient_evidence: IngredientEvidence | None = None
    review_queue: tuple[ReviewItem, ...] = ()
    next_action: str | None = None
    history: tuple[str, ...] = ()

    @property
    def recommendation_eligible(self) -> bool:
        return self.status == load_rules()["status"]["recommendation_eligible"]


def load_rules() -> dict[str, Any]:
    return config_loader.load("product_resolver_rules")


def _status(rules: dict[str, Any], name: str) -> str:
    try:
        return rules["status"][name]
    except KeyError as exc:
        raise ResolutionError(f"resolver config에 없는 상태입니다: {name}") from exc


def _transition(
    resolution: ProductResolution,
    target: str,
    rules: dict[str, Any],
    event: str,
    **changes: Any,
) -> ProductResolution:
    """config의 상태 전이 외에는 상태를 올리지 않는다."""

    allowed = rules.get("allowed_transitions", {}).get(resolution.status, [])
    if target not in allowed:
        raise ResolutionError(f"허용되지 않은 상태 전이: {resolution.status} -> {target} ({event})")
    return replace(
        resolution,
        status=target,
        history=resolution.history + (event,),
        **changes,
    )


def _review_item(
    rules: dict[str, Any],
    reason: str,
    detail: str = "",
    *,
    evidence_source: str | None = None,
    evidence_ref: str | None = None,
) -> ReviewItem:
    if reason not in rules.get("review_reasons", []):
        raise ResolutionError(f"resolver config에 없는 검토 사유입니다: {reason}")
    if bool(evidence_source) != bool(evidence_ref):
        raise ResolutionError("검토 근거는 source와 evidence_ref를 함께 기록해야 합니다.")
    if evidence_source and evidence_source not in rules.get("ingredient_sources", {}):
        raise ResolutionError(f"검토 근거의 지원하지 않는 전성분 출처입니다: {evidence_source}")
    return ReviewItem(
        reason=reason,
        detail=detail,
        evidence_source=evidence_source,
        evidence_ref=evidence_ref,
    )


def start_resolution(capture_id: str, rules: dict[str, Any] | None = None) -> ProductResolution:
    """제품 입력 시작. capture_id는 기존 저장 계약과의 호환을 위한 입력 세션 ID다."""

    resolved_rules = rules or load_rules()
    if not capture_id:
        raise ResolutionError("capture_id는 비어 있을 수 없습니다.")
    input_started = _status(resolved_rules, "input_started")
    return ProductResolution(capture_id=capture_id, status=input_started, history=("product_input_started",))


def record_lookup(
    resolution: ProductResolution,
    pathway: str,
    candidates: Iterable[ProductCandidate],
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """제품명 검색 결과를 기록한다. 후보가 하나여도 자동 확정하지 않는다."""

    resolved_rules = rules or load_rules()
    path = resolved_rules.get("lookup_paths", {}).get(pathway)
    if not isinstance(path, dict):
        raise ResolutionError(f"지원하지 않는 조회 경로입니다: {pathway}")
    if not path.get("mvp_enabled", False):
        raise ResolutionError(f"MVP에서 비활성화된 조회 경로입니다: {pathway}")
    candidate_tuple = tuple(candidates)
    ids = [candidate.product_id for candidate in candidate_tuple]
    if len(ids) != len(set(ids)):
        raise ResolutionError("한 조회 결과에 같은 product_id 후보가 중복됐습니다.")
    expected_source = path.get("candidate_source")
    if any(candidate.source != expected_source for candidate in candidate_tuple):
        raise ResolutionError(f"{pathway} 후보의 source는 {expected_source!r}여야 합니다.")

    if candidate_tuple:
        return _transition(
            resolution,
            _status(resolved_rules, "candidates_found"),
            resolved_rules,
            f"{pathway}_candidates_found",
            candidates=candidate_tuple,
            next_action="user_confirm_candidate",
        )

    fallback = path.get("on_no_candidates", {})
    review_reason = fallback.get("review_reason")
    review_queue = resolution.review_queue
    if review_reason:
        review_queue = review_queue + (_review_item(resolved_rules, review_reason),)
    return _transition(
        resolution,
        _status(resolved_rules, fallback["next_status"]),
        resolved_rules,
        f"{pathway}_no_candidates",
        next_action=fallback["next_action"],
        review_queue=review_queue,
    )


def confirm_candidate(
    resolution: ProductResolution,
    product_id: str,
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """사용자가 옵션까지 확인한 후보만 identity_confirmed로 만든다."""

    resolved_rules = rules or load_rules()
    if resolved_rules["recommendation_policy"].get("automatic_candidate_confirmation_allowed"):
        raise ResolutionError("이 resolver는 사용자 확인 없는 자동 확정을 허용하도록 구성하면 안 됩니다.")
    selected = next((candidate for candidate in resolution.candidates if candidate.product_id == product_id), None)
    if selected is None:
        raise ResolutionError("사용자가 선택한 product_id가 후보 목록에 없습니다.")
    return _transition(
        resolution,
        _status(resolved_rules, "identity_confirmed"),
        resolved_rules,
        "user_confirmed_candidate",
        confirmed_candidate=selected,
        next_action="acquire_ingredient_evidence",
    )


def register_manual_identity(
    resolution: ProductResolution,
    product_id: str,
    label: str,
    option: str,
    evidence_ref: str,
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """후보 DB에 없는 제품을 사용자가 직접 적은 경우. 운영자 검토를 나중에 건너뛸 수 없다."""

    resolved_rules = rules or load_rules()
    if not all((product_id, label, evidence_ref)):
        raise ResolutionError("수동 식별에는 product_id, label, evidence_ref가 필요합니다.")
    manual = resolved_rules["manual_identity"]
    candidate = ProductCandidate(
        product_id=product_id,
        label=label,
        option=option,
        source=manual["candidate_source"],
        evidence_ref=evidence_ref,
    )
    return _transition(
        resolution,
        _status(resolved_rules, "identity_confirmed"),
        resolved_rules,
        "user_registered_manual_identity",
        candidates=(candidate,),
        confirmed_candidate=candidate,
        next_action="resolve_official_ingredient_source",
    )


def attach_ingredient_evidence(
    resolution: ProductResolution,
    raw_ingredients: str,
    source: str,
    evidence_ref: str,
    *,
    automatic: bool,
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """공식 출처·뒷면 OCR·수기 전성분을 추가한다.

    owner_modified 전성분을 자동값으로 바꾸려 하면 기존 값을 보존하고 검토 큐로 보낸다.
    """

    resolved_rules = rules or load_rules()
    if source not in resolved_rules.get("ingredient_sources", {}):
        raise ResolutionError(f"지원하지 않는 전성분 출처입니다: {source}")
    if not raw_ingredients.strip() or not evidence_ref:
        raise ResolutionError("전성분 원문과 evidence_ref가 필요합니다.")
    previous = resolution.ingredient_evidence
    policy = resolved_rules["recommendation_policy"]
    if previous and previous.owner_modified and automatic:
        if policy.get("automatic_overwrite_of_owner_modified_ingredients_allowed"):
            raise ResolutionError("사람 수정값 자동 덮어쓰기를 허용하도록 구성하면 안 됩니다.")
        return queue_for_review(
            resolution,
            "owner_value_conflict",
            "자동 전성분 값이 운영자 수정값과 충돌했습니다. 기존 값을 보존합니다.",
            evidence_source=source,
            evidence_ref=evidence_ref,
            rules=resolved_rules,
        )
    evidence = IngredientEvidence(raw_ingredients=raw_ingredients, source=source, evidence_ref=evidence_ref)
    return _transition(
        resolution,
        _status(resolved_rules, "ingredients_acquired"),
        resolved_rules,
        f"ingredient_evidence_attached:{source}",
        ingredient_evidence=evidence,
        next_action="normalize_ingredients",
    )


def normalize_ingredients(
    resolution: ProductResolution,
    normalized_ingredients: Iterable[str],
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """전성분 원문을 사전 키로 정규화한 결과를 붙인다. 빈 결과는 검토 큐로 보낸다."""

    resolved_rules = rules or load_rules()
    if resolution.ingredient_evidence is None:
        raise ResolutionError("전성분 근거 없이 정규화할 수 없습니다.")
    normalized = tuple(item for item in normalized_ingredients if item)
    if not normalized:
        return queue_for_review(
            resolution,
            "normalization_failed",
            "정규화된 전성분이 비어 있어 운영자 검토가 필요합니다.",
            rules=resolved_rules,
        )
    evidence = replace(resolution.ingredient_evidence, normalized_ingredients=normalized)
    return _transition(
        resolution,
        _status(resolved_rules, "ingredients_normalized"),
        resolved_rules,
        "ingredients_normalized",
        ingredient_evidence=evidence,
        next_action="owner_verify_ingredients",
    )


def queue_for_review(
    resolution: ProductResolution,
    reason: str,
    detail: str = "",
    *,
    evidence_source: str | None = None,
    evidence_ref: str | None = None,
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """자동 경로가 불확실하면 추천 대신 운영자 검토 큐로 보낸다."""

    resolved_rules = rules or load_rules()
    return _transition(
        resolution,
        _status(resolved_rules, "review_queued"),
        resolved_rules,
        f"review_queued:{reason}",
        review_queue=resolution.review_queue
        + (
            _review_item(
                resolved_rules,
                reason,
                detail,
                evidence_source=evidence_source,
                evidence_ref=evidence_ref,
            ),
        ),
        next_action="owner_review",
    )


def apply_owner_verification(
    resolution: ProductResolution,
    *,
    owner_modified: bool,
    rules: dict[str, Any] | None = None,
) -> ProductResolution:
    """운영자가 원문·옵션을 대조한 뒤에만 실행할 수 있는 입력 반영 함수."""

    resolved_rules = rules or load_rules()
    if resolution.confirmed_candidate is None or resolution.ingredient_evidence is None:
        raise ResolutionError("식별과 전성분 근거가 모두 있어야 운영자 검증을 기록할 수 있습니다.")
    if not resolution.ingredient_evidence.normalized_ingredients:
        raise ResolutionError("정규화되지 않은 전성분은 운영자 검증 완료로 올릴 수 없습니다.")
    evidence = replace(
        resolution.ingredient_evidence,
        owner_modified=owner_modified,
        owner_verified=True,
    )
    return _transition(
        resolution,
        _status(resolved_rules, "owner_verified"),
        resolved_rules,
        "owner_verified_ingredients",
        ingredient_evidence=evidence,
        next_action="evaluate_recommendation_eligibility",
    )


def evaluate_recommendation_eligibility(
    resolution: ProductResolution,
    rules: dict[str, Any] | None = None,
    *, catalog_entry: dict | None = None,
) -> ProductResolution:
    """모든 필수 조건을 만족할 때만 추천 레이어에 전달한다."""

    resolved_rules = rules or load_rules()
    policy = resolved_rules["recommendation_policy"]
    evidence = resolution.ingredient_evidence
    automated = False
    if catalog_entry and evidence and resolution.confirmed_candidate:
        from .catalog_verification import automation_verified
        from .ax.review_triage import formula_tokens, _catalog_ingredient_text
        from .product_search import documents_from_catalog
        automated = (
            policy.get("accepts_validated_automation", False)
            and not evidence.owner_modified
            and resolution.confirmed_candidate.product_id == catalog_entry.get("product", {}).get("product_id")
            and resolution.confirmed_candidate.source != resolved_rules["manual_identity"]["candidate_source"]
            and automation_verified(catalog_entry)
            and resolution.confirmed_candidate.option == documents_from_catalog({"products": [catalog_entry]})[0].option
            and formula_tokens(evidence.raw_ingredients) == formula_tokens(_catalog_ingredient_text(catalog_entry))
            and evidence.normalized_ingredients == tuple(i["name_normalized"] for i in catalog_entry["ingredients_raw"])
        )
    if policy.get("requires_identity_confirmed") and resolution.confirmed_candidate is None:
        raise ResolutionError("식별 미확정 제품은 추천 가능 상태가 될 수 없습니다.")
    if policy.get("requires_normalized_ingredients") and not (evidence and evidence.normalized_ingredients):
        raise ResolutionError("정규화 전성분이 없는 제품은 추천 가능 상태가 될 수 없습니다.")
    if policy.get("requires_owner_verified") and not (evidence and evidence.owner_verified) and not automated:
        raise ResolutionError("운영자 검증 전 제품은 추천 가능 상태가 될 수 없습니다.")
    if (
        policy.get("manual_identity_requires_owner_review")
        and resolution.confirmed_candidate
        and resolution.confirmed_candidate.source == resolved_rules["manual_identity"]["candidate_source"]
        and not evidence.owner_verified
    ):
        raise ResolutionError("수동 식별 제품은 운영자 검증 전 추천 가능 상태가 될 수 없습니다.")
    return _transition(
        resolution,
        _status(resolved_rules, "recommendation_eligible"),
        resolved_rules,
        "recommendation_eligibility_confirmed",
        ingredient_evidence=replace(evidence, verified_by_automation=True) if automated else evidence,
        next_action=None,
    )
