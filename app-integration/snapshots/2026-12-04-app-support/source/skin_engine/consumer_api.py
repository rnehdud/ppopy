"""합성·테스트 전용 소비자 API 경계(P2-A13).

프론트엔드가 Python 코어의 내부 dataclass를 직접 알아야 하는 결합을 피하고,
제품 검색과 케어 결과의 닫힌 JSON 계약만 제공한다. 이 모듈은 저장소·계정·
네트워크 서버를 만들지 않는다. ``real_user`` 요청은 P3-A00 동의 gateway가
검증한 호출만 허용하고, 이 함수를 직접 호출하는 경로는 계속 fail-closed한다.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import Any, Mapping, Sequence
from urllib.parse import parse_qsl, urlparse

from .care_flow import CareIntake, run_care_flow
from .config_loader import ingredient_palette, load, safety_gate_rules
from .product_fulfillment import is_catalog_entry_eligible
from .catalog_verification import verification_status, database_recommendation_authorized
from .product_search import ProductSearchError, documents_from_catalog, search_products
from .schema import SurveyResponse


@dataclass
class ConsumerAPIError(ValueError):
    """외부 경계에서 닫힌 오류 코드와 HTTP 대응 상태를 함께 보존한다."""

    code: str
    message: str
    status: int = 400

    def __str__(self) -> str:
        return self.message


def _config() -> dict[str, Any]:
    return load("consumer_api")


def _require_object(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConsumerAPIError("invalid_type", f"{field}는 객체여야 합니다.")
    return value


def _require_exact_fields(value: Mapping[str, Any], allowed: Sequence[str], field: str) -> None:
    allowed_set = set(allowed)
    unknown = sorted(set(value) - allowed_set)
    missing = sorted(allowed_set - set(value))
    if unknown:
        raise ConsumerAPIError("unknown_field", f"{field}에 허용되지 않은 필드가 있습니다: {unknown}")
    if missing:
        raise ConsumerAPIError("missing_field", f"{field}에 필수 필드가 없습니다: {missing}")


def _unique_string_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ConsumerAPIError("invalid_type", f"{field}는 빈 문자열이 없는 문자열 배열이어야 합니다.")
    if len(value) != len(set(value)):
        raise ConsumerAPIError("duplicate_value", f"{field}에 중복 값이 있습니다.")
    return list(value)


_PROVENANCE_HASH = re.compile(r"[A-Fa-f0-9]{64}\Z")


def _public_catalog_source_url(value: object) -> str | None:
    """Keep only a non-personal public source that the saved-candidate contract accepts."""

    if not isinstance(value, str) or not value:
        return None
    parsed = urlparse(value)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    permitted_product_query = (
        len(query) == 1
        and query[0][0] == "goodsNo"
        and re.fullmatch(r"[A-Za-z0-9_-]{3,128}", query[0][1]) is not None
    )
    if (
        parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password
        or parsed.fragment or (query and not permitted_product_query)
    ):
        return None
    return value


def _catalog_provenance(product: Mapping[str, Any], evidence_status: str) -> tuple[str | None, str | None]:
    """Expose paired provenance only for a currently verified catalog candidate.

    The formulation hash identifies the captured ingredient version; it is not an
    ingredient list, a suitability result, or a recommendation authorization.
    """

    if evidence_status not in {"owner_verified", "automation_verified"}:
        return None, None
    source_url = _public_catalog_source_url(product.get("source_url"))
    ingredient_hash = product.get("normalized_ingredient_hash")
    if source_url is None or not isinstance(ingredient_hash, str) or not _PROVENANCE_HASH.fullmatch(ingredient_hash):
        return None, None
    return source_url, ingredient_hash


def search_catalog_products(query: str, catalog: dict[str, Any]) -> dict[str, Any]:
    """카탈로그 검색 후보를 반환하되 한 건이어도 자동 확정하지 않는다."""

    if not isinstance(query, str):
        raise ConsumerAPIError("invalid_type", "제품 검색어는 문자열이어야 합니다.")
    try:
        results = search_products(
            query,
            documents_from_catalog(catalog),
            limit=int(_config()["http"]["search_limit"]),
        )
    except ProductSearchError as exc:
        raise ConsumerAPIError("invalid_product_query", str(exc)) from exc

    product_by_id = {
        entry["product"]["product_id"]: entry
        for entry in catalog.get("products", [])
        if isinstance(entry, dict) and isinstance(entry.get("product"), dict)
    }
    candidates: list[dict[str, Any]] = []
    for result in results:
        product_id = result.candidate.product_id
        entry = product_by_id.get(product_id, {})
        product = entry.get("product", {})
        evidence_status = verification_status(entry)
        source_url, provenance_hash = _catalog_provenance(product, evidence_status)
        candidates.append(
            {
                "product_id": product_id,
                "brand": str(product.get("brand") or ""),
                "name": str(product.get("name") or result.candidate.label),
                "option": result.candidate.option,
                "category": str(product.get("category") or ""),
                "ingredient_evidence_status": evidence_status,
                "recommendation_eligible": bool(entry) and is_catalog_entry_eligible(entry),
                "requires_user_confirmation": True,
                "source_url": source_url,
                "provenance_hash": provenance_hash,
            }
        )
    return {
        "schema_version": _config()["request_schema_version"],
        "auto_confirmed": False,
        "candidates": candidates,
    }


def _survey_from_payload(value: Any, config: Mapping[str, Any]) -> SurveyResponse:
    survey = _require_object(value, "survey")
    _require_exact_fields(survey, config["allowed_survey_fields"], "survey")

    for field in ("irritation_history", "retinoid_in_use"):
        if type(survey[field]) is not bool:
            raise ConsumerAPIError("invalid_type", f"survey.{field}는 boolean이어야 합니다.")

    current_actives = _unique_string_list(survey["current_actives"], "survey.current_actives")
    unsupported = sorted(set(current_actives) - set(config["allowed_current_actives"]))
    if unsupported:
        raise ConsumerAPIError(
            "unsupported_value",
            f"survey.current_actives에 지원하지 않는 값이 있습니다: {unsupported}",
        )

    safety = safety_gate_rules()
    treatment_status = survey["dermatology_treatment_status"]
    allowed_treatment = safety["intake_policy"]["user_facing_status_values"]
    if treatment_status not in allowed_treatment:
        raise ConsumerAPIError(
            "unsupported_value",
            "survey.dermatology_treatment_status는 none, in_use, unknown 중 하나여야 합니다.",
        )

    tightness = survey["tightness_dryness_score"]
    scale_max = int(safety["tightness_dryness"]["scale_max"])
    if not isinstance(tightness, int) or isinstance(tightness, bool) or not 0 <= tightness <= scale_max:
        raise ConsumerAPIError(
            "unsupported_value",
            f"survey.tightness_dryness_score는 0~{scale_max} 정수여야 합니다.",
        )

    return SurveyResponse(
        irritation_history=survey["irritation_history"],
        current_actives=current_actives,
        retinoid_in_use=survey["retinoid_in_use"],
        dermatology_treatment_status=treatment_status,
        tightness_dryness_score=tightness,
    )


def _validate_care_request(payload: Any, *, _real_user_consent_gateway: bool = False):
    """Validate the complete intake without executing the engine or saving it.

    Local missing-state reviews reuse this boundary so malformed requests never
    become valid DEFER records. The analysis API retains its abstention policy.
    """
    config = _config()
    request = _require_object(payload, "request")
    # Optional versioned extension preserves the A04 request contract. Validated
    # by the protected gateway before storage; not a new learned policy input.
    observation = request.get("routine_observation")
    should_abstain = False
    if "routine_observation" in request:
        from .product_entry import validate_observation, observation_requires_abstention
        try:
            validate_observation(observation, request.get("confirmed_current_product_ids", []))
        except (TypeError, ValueError) as exc:
            raise ConsumerAPIError("invalid_routine_observation", str(exc)) from exc
        request = {k: v for k, v in request.items() if k != "routine_observation"}
        should_abstain = observation_requires_abstention(observation)
    _require_exact_fields(request, config["allowed_top_level_fields"], "request")

    if request["schema_version"] != config["request_schema_version"]:
        raise ConsumerAPIError("unsupported_schema", "지원하지 않는 요청 schema_version입니다.")

    deployment_context = request["deployment_context"]
    if deployment_context == "real_user" and (
        not config["real_user_via_consent_gateway_enabled"]
        or not _real_user_consent_gateway
    ):
        raise ConsumerAPIError(
            "real_user_disabled",
            "승인된 동의 버전의 보호 gateway 밖에서는 실제 사용자 요청을 처리할 수 없습니다.",
            status=403,
        )
    if deployment_context not in config["allowed_deployment_contexts"]:
        raise ConsumerAPIError("unsupported_context", "허용되지 않은 deployment_context입니다.")

    product_status = request["product_context_status"]
    if product_status not in config["allowed_product_context_statuses"]:
        raise ConsumerAPIError("unsupported_value", "허용되지 않은 product_context_status입니다.")
    product_ids = _unique_string_list(
        request["confirmed_current_product_ids"],
        "confirmed_current_product_ids",
    )
    if product_status == "unregistered" and product_ids:
        raise ConsumerAPIError(
            "inconsistent_product_context",
            "unregistered 상태에는 확인 제품 ID를 보낼 수 없습니다.",
        )

    priorities = _unique_string_list(request["care_priorities"], "care_priorities")
    allowed_priorities = {
        key
        for key in ingredient_palette()["care_priority_direction"]
        if not key.startswith("_")
    }
    unsupported_priorities = sorted(set(priorities) - allowed_priorities)
    if unsupported_priorities:
        raise ConsumerAPIError(
            "unsupported_value",
            f"지원하지 않는 care_priorities가 있습니다: {unsupported_priorities}",
        )

    aggravating_answers = _require_object(request["aggravating_answers"], "aggravating_answers")
    if any(not isinstance(key, str) for key in aggravating_answers):
        raise ConsumerAPIError("invalid_type", "aggravating_answers 키는 문자열이어야 합니다.")
    if any(type(value) is not bool for value in aggravating_answers.values()):
        raise ConsumerAPIError("invalid_type", "aggravating_answers 값은 boolean이어야 합니다.")

    # Validate the full request before treating an outcome as domain abstention.
    # Malformed/unauthorized requests must not be counted as valid abstentions.
    survey = _survey_from_payload(request["survey"], config)
    if observation is not None and observation["discomfort"] == "yes":
        # Preserve the existing conservative safety signal after type validation.
        survey = replace(survey, irritation_history=True)

    intake = CareIntake(
        survey=survey,
        care_priorities=priorities,
        aggravating_answers=dict(aggravating_answers),
        product_context_status=product_status,
        confirmed_current_product_ids=product_ids,
    )
    return config, intake, deployment_context, should_abstain


def analyze_care_request(
    payload: Any,
    catalog: dict[str, Any],
    *,
    _real_user_consent_gateway: bool = False,
) -> dict[str, Any]:
    """닫힌 JSON 요청을 기존 P2 케어 엔진에 연결한다.

    요청 원문을 응답·로그·전역 상태에 남기지 않는다. 실제 사용자 모드는
    동의 gateway 밖의 ``real_user`` 호출은 거부한다. 밑줄 인자는 공개 인증 수단이
    아니며, ``BetaPrivacyService``가 버전 동의·연령·운영 활성화를 검증한 뒤에만 쓴다.
    """

    config, intake, deployment_context, should_abstain = _validate_care_request(
        payload, _real_user_consent_gateway=_real_user_consent_gateway)
    if should_abstain:
        raise ConsumerAPIError("decision_abstained", "불편감 정보를 확인하지 못해 개인화 판단을 보류했습니다. 같은 질문을 다시 요구하지 않습니다.", status=422)
    # A local acquisition/overlay PASS is not real-user recommendation approval.
    if deployment_context == "real_user":
        catalog = {**catalog, "products": [e for e in catalog["products"]
                   if e.get("product", {}).get("verified_by_owner") is True
                   or database_recommendation_authorized(e)]}

    try:
        result = run_care_flow(
            intake,
            deployment_context=deployment_context,
            catalog=catalog,
            real_user_gate_authorized=_real_user_consent_gateway,
        ).to_api_response()
    except (TypeError, ValueError) as exc:
        raise ConsumerAPIError("invalid_request", str(exc)) from exc

    if result.get("schema_version") != config["care_response_schema_version"]:
        raise RuntimeError("care_flow 응답 schema_version이 consumer API 계약과 다릅니다.")
    return {
        "api_schema_version": config["request_schema_version"],
        "deployment_context": deployment_context,
        "persistence": "none",
        "result": result,
    }
