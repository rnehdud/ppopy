"""공식몰 후보를 중복·카탈로그 매칭·제품 버전 예외로 결정적 분류한다.

정확 토큰·제품명 후보를 비교해 source link와 AI 후속 처리를 분리한다. 문자 근사
일치를 버전 동일성으로 쓰지 않으며 ``verified_by_owner``와 손입력은 변경하지 않는다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from difflib import SequenceMatcher
import hashlib
import re
import unicodedata
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from skin_engine import config_loader
from skin_engine.ax.fact_validation import validate_full_ingredients
from skin_engine.catalog_build import split_ingredients
from skin_engine.product_search import documents_from_catalog, search_products


class ReviewTriageError(ValueError):
    """입력이나 보호 계약이 불완전하면 사전검증을 중단한다."""


def _compact(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(re.findall(r"[0-9a-z가-힣]+", normalized))


def _ingredient_hash(value: str) -> str:
    return hashlib.sha256("".join(value.split()).encode("utf-8")).hexdigest()


def _catalog_ingredient_text(entry: Mapping[str, Any]) -> str:
    values: list[str] = []
    for item in entry.get("ingredients_raw", []):
        if isinstance(item, Mapping) and isinstance(item.get("name_raw"), str):
            values.append(str(item.get("token_raw") or item["name_raw"]))
    return ", ".join(values)


def formula_tokens(text: str) -> tuple[str, ...]:
    """공백·Unicode만 정규화한다. 구분 경계, 숫자 쉼표, 소수점은 증거다.

    문자 유사도 99.5%도 긴 목록의 한 성분 누락을 숨길 수 있다. 성분명을 사전으로
    추측 교정하거나 괄호 함량을 지우는 것은 동일 버전 입증에 사용할 수 없다.
    """
    return tuple("".join(unicodedata.normalize("NFKC", token).casefold().split())
                 for token in split_ingredients(text))


def _formula_similarity(candidate_text: str, catalog_text: str) -> float:
    left = formula_tokens(candidate_text)
    right = formula_tokens(catalog_text)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def _source_brand(candidate: Mapping[str, Any], policy: Mapping[str, Any]) -> str:
    raw_url = str(candidate.get("ingredient_source_url") or "")
    host = (urlparse(raw_url).hostname or "").casefold()
    for configured, brand in policy["source_brand_by_domain"].items():
        domain = str(configured).casefold()
        if host == domain or host.endswith(f".{domain}"):
            return str(brand)
    raise ReviewTriageError(f"출처 브랜드를 결정할 수 없습니다: {raw_url}")


def _facts(candidate: Mapping[str, Any]) -> tuple[str, str]:
    facts = candidate.get("facts")
    if not isinstance(facts, Mapping):
        raise ReviewTriageError("후보 facts 객체가 필요합니다.")
    name = facts.get("product_name")
    ingredients = facts.get("full_ingredients")
    if not isinstance(name, str) or not name.strip():
        raise ReviewTriageError("후보 product_name이 필요합니다.")
    if not isinstance(ingredients, str) or not ingredients.strip():
        raise ReviewTriageError("후보 full_ingredients가 필요합니다.")
    return name.strip(), ingredients.strip()


def _candidate_preflight(
    candidate: Mapping[str, Any], fact_rules: Mapping[str, Any]
) -> tuple[bool, list[str]]:
    _, ingredients = _facts(candidate)
    errors = list(validate_full_ingredients(ingredients, fact_rules))
    if candidate.get("normalized_ingredient_hash") != _ingredient_hash(ingredients):
        errors.append("candidate_hash_mismatch")
    warnings = candidate.get("warnings")
    if not isinstance(warnings, list):
        errors.append("warnings_not_an_array")
    elif warnings:
        errors.append("extraction_warning_present")
    if candidate.get("ingredient_source_type") != "official_brand_public_factual":
        errors.append("source_type_not_approved_for_preverification")
    parsed = urlparse(str(candidate.get("ingredient_source_url") or ""))
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        errors.append("invalid_public_https_source")
    if not re.fullmatch(r"[0-9a-f]{64}", str(candidate.get("response_body_sha256") or "")):
        errors.append("response_evidence_hash_missing")
    try:
        observed = datetime.fromisoformat(str(candidate.get("source_obtained_at") or ""))
        if observed.tzinfo is None:
            errors.append("source_observation_timezone_missing")
    except ValueError:
        errors.append("source_observation_date_missing")
    if candidate.get("legal_source_status") != "operator_risk_accepted":
        errors.append("source_risk_acceptance_missing")
    if candidate.get("raw_ingredient_text") != ingredients:
        errors.append("raw_fact_text_mismatch")
    return not errors, sorted(set(errors))


def _duplicate_groups(
    candidates: Sequence[Mapping[str, Any]], policy: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], dict[int, str], int]:
    grouped: dict[tuple[str, str, str], list[tuple[int, Mapping[str, Any]]]] = defaultdict(list)
    for index, candidate in enumerate(candidates):
        name, _ = _facts(candidate)
        grouped[
            (
                _source_brand(candidate, policy),
                _compact(name),
                str(candidate.get("normalized_ingredient_hash") or ""),
            )
        ].append((index, candidate))

    output: list[dict[str, Any]] = []
    membership: dict[int, str] = {}
    collapsed_alias_rows = 0
    for ordinal, (_, members) in enumerate(sorted(grouped.items(), key=lambda item: item[0]), 1):
        group_id = f"candidate-group-{ordinal:03d}"
        def observation_time(pair):
            try:
                return datetime.fromisoformat(str(pair[1].get("source_obtained_at") or "")).timestamp()
            except (ValueError, OverflowError):
                return float("-inf")
        ordered = sorted(members, key=lambda pair: (-observation_time(pair), str(pair[1].get("ingredient_source_url") or "")))
        representative_index, representative = ordered[0]
        for index, _ in ordered:
            membership[index] = group_id
        collapsed_alias_rows += len(ordered) - 1
        name, _ = _facts(representative)
        output.append(
            {
                "group_id": group_id,
                "brand": _source_brand(representative, policy),
                "product_name": name,
                "normalized_ingredient_hash": representative.get("normalized_ingredient_hash"),
                "member_count": len(ordered),
                "representative_job_id": representative.get("job_id"),
                "job_ids": [item.get("job_id") for _, item in ordered],
                "source_urls": sorted({str(item.get("ingredient_source_url") or "") for _, item in ordered}),
                "deduplication_action": (
                    "consolidate_as_one_review_case_with_source_aliases"
                    if len(ordered) > 1
                    else "retain_single_review_case"
                ),
                "representative_input_index": representative_index,
            }
        )
    return output, membership, collapsed_alias_rows


def _same_formula_variant_groups(
    candidate_groups: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for item in candidate_groups:
        grouped[(str(item["brand"]), str(item["normalized_ingredient_hash"]))].append(item)
    return [
        {
            "brand": brand,
            "normalized_ingredient_hash": ingredient_hash,
            "group_ids": [str(item["group_id"]) for item in members],
            "product_names": [str(item["product_name"]) for item in members],
            "action": "retain_separate_products_and_review_shared_formula_as_one_evidence_cluster",
        }
        for (brand, ingredient_hash), members in sorted(grouped.items())
        if len(members) > 1
    ]


def build_review_triage_report(
    candidates: Sequence[Mapping[str, Any]],
    catalog: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    fact_rules: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """후보를 자동 처리 가능한 정상군과 사람 판단이 필요한 예외군으로 나눈다."""

    resolved_policy = dict(policy or config_loader.load("public_fact_review_triage"))
    protected = resolved_policy.get("protected_outputs")
    if protected != {
        "owner_verified": False,
        "recommendation_eligible": False,
        "catalog_write_performed": False,
    }:
        raise ReviewTriageError("사전검증 보호 출력은 모두 false여야 합니다.")
    if fact_rules is None:
        source_policy = config_loader.load("ingredient_source_policy")
        fact_rules = source_policy["branching_policy"]["automation_runner"]["field_extraction"][
            "full_ingredients"
        ]["fact_validation"]

    candidate_list = list(candidates)
    candidate_groups, membership, collapsed = _duplicate_groups(candidate_list, resolved_policy)
    group_by_id = {str(item["group_id"]): item for item in candidate_groups}
    representatives = {
        str(item["group_id"]): candidate_list[int(item["representative_input_index"])]
        for item in candidate_groups
    }

    catalog_products = catalog.get("products")
    if not isinstance(catalog_products, list):
        raise ReviewTriageError("catalog.products 배열이 필요합니다.")
    catalog_by_id = {
        str(entry.get("product", {}).get("product_id")): entry
        for entry in catalog_products
        if isinstance(entry, Mapping) and isinstance(entry.get("product"), Mapping)
    }
    documents = documents_from_catalog(dict(catalog))
    thresholds = resolved_policy["thresholds"]
    ready_name_min = float(thresholds["catalog_name_score_for_batch_attestation"])
    identity_name_min = float(thresholds["catalog_name_score_for_identity_exception"])
    drift_name_min = float(thresholds["catalog_name_score_for_version_drift"])

    evaluations: list[dict[str, Any]] = []
    for group_id in sorted(representatives):
        candidate = representatives[group_id]
        group = group_by_id[group_id]
        name, ingredients = _facts(candidate)
        brand = str(group["brand"])
        preflight_passed, errors = _candidate_preflight(candidate, fact_rules)
        version_hint = str(candidate.get("product_version_hint") or "")
        language_mapping_required = ("english_inci_requires_owner_mapping=true" in version_hint.casefold()
                                     or "actual_language=en" in version_hint.casefold())

        search_scores: dict[str, float] = {}
        for result in (search_products(f"{brand} {name}", documents, limit=len(documents)) if documents else ()):
            search_scores[result.candidate.product_id] = result.score

        matches: list[dict[str, Any]] = []
        for product_id, entry in catalog_by_id.items():
            product = entry["product"]
            if str(product.get("brand") or "") != brand:
                continue
            similarity = _formula_similarity(ingredients, _catalog_ingredient_text(entry))
            matches.append(
                {
                    "catalog_product_id": product_id,
                    "catalog_product_name": product.get("name"),
                    "catalog_verified_by_owner": bool(product.get("verified_by_owner")),
                    "name_score": round(search_scores.get(product_id, 0.0), 6),
                    "formula_similarity": round(similarity, 6),
                    "formula_exact": formula_tokens(ingredients) == formula_tokens(_catalog_ingredient_text(entry)),
                }
            )
        matches.sort(
            key=lambda item: (-item["name_score"], -item["formula_similarity"], item["catalog_product_id"])
        )
        best = matches[0] if matches else None
        formula_match = bool(best and best["formula_exact"])
        identity_tie = bool(best and len(matches) > 1 and matches[1]["name_score"] >= ready_name_min
                            and best["name_score"] - matches[1]["name_score"] <
                            float(thresholds.get("catalog_identity_margin_min", 0.05)))
        name_ready = bool(best and best["name_score"] >= ready_name_min)
        name_identity = bool(best and best["name_score"] >= identity_name_min)
        name_drift = bool(best and best["name_score"] >= drift_name_min)

        if not preflight_passed:
            decision = "invalid_candidate_exception"
            reason = "deterministic_source_preflight_failed"
        elif language_mapping_required:
            decision = "language_mapping_exception"
            reason = "english_inci_requires_korean_display_mapping"
        elif identity_tie:
            decision = "identity_mapping_exception"
            reason = "multiple_catalog_identities_need_version_or_option_evidence"
        elif formula_match and name_ready:
            if best and best["catalog_verified_by_owner"]:
                decision = "already_verified_consistency_check"
                reason = "catalog_identity_and_formula_consistent"
            else:
                decision = "automatic_source_link_ready"
                reason = "unique_catalog_identity_and_exact_ordered_formula_match"
        elif formula_match and name_identity:
            decision = "identity_mapping_exception"
            reason = "formula_matches_but_product_identity_score_is_not_high_enough"
        elif name_drift:
            decision = "product_version_exception"
            reason = "name_matches_but_formula_differs"
        else:
            decision = "new_product_draft_ready"
            reason = "no_existing_catalog_version_match"

        evaluations.append(
            {
                "group_id": group_id,
                "member_count": group["member_count"],
                "brand": brand,
                "product_name": name,
                "source_urls": group["source_urls"],
                "source_preflight_passed": preflight_passed,
                "source_preflight_errors": errors,
                "decision": decision,
                "reason": reason,
                "best_catalog_match": best,
                "catalog_match_alternatives": matches[:3],
                "catalog_identity_tie": identity_tie,
                **protected,
            }
        )

    decision_counts: dict[str, int] = defaultdict(int)
    for item in evaluations:
        decision_counts[str(item["decision"])] += 1
    formula_variants = _same_formula_variant_groups(candidate_groups)
    return {
        "policy_version": resolved_policy["version"],
        "mode": resolved_policy["mode"],
        "metrics": {
            "raw_candidate_count": len(candidate_list),
            "unique_review_case_count": len(candidate_groups),
            "exact_duplicate_alias_rows_collapsed": collapsed,
            "repeat_observation_rows": sum(int(g["member_count"]) - len(g["source_urls"]) for g in candidate_groups),
            "distinct_listing_alias_rows": sum(len(g["source_urls"]) - 1 for g in candidate_groups),
            "same_formula_variant_group_count": len(formula_variants),
            "decision_counts": dict(sorted(decision_counts.items())),
        },
        "candidate_groups": candidate_groups,
        "same_formula_variant_groups": formula_variants,
        "evaluations": evaluations,
        "owner_action": {
            "normal_queue": "자동 사실검증과 정확한 버전 연결은 AI가 기록하며 반복 owner 승인을 요구하지 않음",
            "exception_queue": [
                "identity_mapping_exception",
                "product_version_exception",
                "language_mapping_exception",
                "invalid_candidate_exception",
            ],
            "new_products": "AI가 별도 provenance 원장과 카탈로그 초안을 만들고 기술 검증을 수행. 손입력은 보존하며 예외만 운영자에게 전달",
        },
        "owner_verification_performed": False,
        "catalog_write_performed": False,
        "recommendation_eligibility_granted": False,
    }
