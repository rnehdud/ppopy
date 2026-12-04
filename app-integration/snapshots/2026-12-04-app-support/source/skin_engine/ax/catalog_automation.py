"""공식 후보의 자동 사실검증과 비파괴 카탈로그 제안을 만든다.

사전 등재는 성분명 해석 가능성 검사이지 제품의 성분 입증 자체가 아니다. 원문
hash·출처·확인일·추출 검증과 함께 쓰며, 기존 제품과의 버전 연결은 별도로 판정한다.
미해결 사전/언어/메타데이터는 먼저 AI 작업으로 남기고 정상 건은 owner 큐에 넣지 않는다.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from typing import Any

from skin_engine import config_loader
from skin_engine.ax.review_triage import build_review_triage_report, formula_tokens
from skin_engine.catalog_build import (BuildContext, Matcher, build_product,
    category_base_terms, normalize, split_ingredients)
from skin_engine.transcription_audit import audit_product, load_rules, build_prefix_truncation_index


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def create_build_context() -> BuildContext:
    schema = config_loader.load("product_catalog_schema")
    aliases = config_loader.load("ingredient_aliases")
    regulatory = config_loader.load("regulatory_limits")
    surfactants = config_loader.load("surfactant_classes")
    return BuildContext(schema, config_loader.ingredient_palette(), aliases,
        Matcher(aliases, schema["grading_rules"]["formulation_base_exclusions"]["common"],
                category_base_terms(schema, regulatory, surfactants)),
        preservative_anchors=regulatory["anchors"]["preservative"],
        claims=config_loader.load("label_claims"), avoidance=config_loader.load("avoidance_rules"),
        surfactants=surfactants, regulatory_notice=config_loader.load("regulatory_notice_rules"),
        source_policy=config_loader.load("ingredient_source_policy"),
        aha_role_overrides=config_loader.load("aha_role_owner_overrides"))


def classify_scope(name: str, policy: dict) -> tuple[str | None, bool]:
    text = name.casefold()
    if any(term.casefold() in text for term in policy["scope_exclusion_patterns"]):
        return None, False
    for rule in policy["category_rules"]:
        if any(term.casefold() in text for term in rule["patterns"]):
            return rule["category"], True
    return None, True


def build_automation_report(candidates: list[dict], catalog: dict, *,
        dictionary_terms: set[str], policy: dict | None = None,
        triage_policy: dict | None = None) -> dict:
    policy = policy or config_loader.load("catalog_automation")
    if not dictionary_terms:
        raise ValueError("독립 성분 사전 누락: 자동검증 중단")
    report = build_review_triage_report(candidates, catalog, policy=triage_policy)
    lexicon = {normalize(term) for term in dictionary_terms}
    rules = deepcopy(load_rules())
    # 후보 제안 계산은 반복되는 미등록 토큰에 대해 전체 사전 fuzzy 탐색을 하지 않는다.
    # 원문을 추측 수정하지 않으므로 정확 미등록 목록만으로 후속 AI 작업을 만들 수 있다.
    rules["lexicon"]["nearest_candidates"]["enabled"] = False
    prefix = build_prefix_truncation_index(lexicon, rules)
    context = create_build_context()
    evaluations = {e["group_id"]: e for e in report["evaluations"]}
    rows, proposals, source_links, ai_queue, owner_queue = [], [], [], [], []
    for group in report["candidate_groups"]:
        candidate = candidates[group["representative_input_index"]]
        evaluation = evaluations[group["group_id"]]
        facts = candidate["facts"]
        name, text = facts["product_name"], facts["full_ingredients"]
        category, in_scope = classify_scope(name, policy)
        raw_tokens = split_ingredients(text)
        unknown = [token for token in raw_tokens if normalize(token) not in lexicon]
        reasons = list(evaluation["source_preflight_errors"])
        if unknown:
            reasons.append("dictionary_mapping_needed")
        if len(raw_tokens) < policy["minimum_ingredient_tokens"]:
            reasons.append("ingredient_list_too_short")
        if in_scope and not category:
            reasons.append("category_evidence_needed")
        source_id = _digest(sorted(group["source_urls"]))[:16]
        pid = f"AUTO-{source_id}"
        draft = {"product_id": pid, "brand": group["brand"], "name": name,
            "category": category or "", "full_ingredients": text,
            "status": "active", "verified_by_owner": "false", "source_url": group["source_urls"][0],
            "ingredient_source_type": candidate["ingredient_source_type"],
            "source_obtained_at": candidate.get("source_obtained_at") or "",
            "source_access_method": candidate.get("source_access_method") or "",
            "legal_source_status": candidate.get("legal_source_status") or "",
            "operational_use_status": candidate.get("operational_use_status") or "",
            "ingredient_version_id": f"{pid}-{_digest(formula_tokens(text))[:16]}",
            "ingredient_status": "review_required"}
        audit = audit_product(draft, lexicon=lexicon, prefix_index=prefix, rules=rules)
        if not audit.preflight_passed:
            reasons.append("structural_ingredient_exception")
        verified = not reasons
        evidence = {"method": "automated_official_fact_check", "policy_version": policy["version"],
            "authorization_ref": policy["authorization_ref"],
            "source_urls": group["source_urls"], "observed_at": candidate.get("source_obtained_at"),
            "declared_volume_or_weight": facts.get("volume_or_weight"),
            "response_body_sha256": candidate.get("response_body_sha256"),
            "exact_ordered_token_sha256": _digest(formula_tokens(text)),
            "checks_passed": verified, "exceptions": sorted(set(reasons)),
            "scope": "current_official_listing_observation_not_all_historical_product_versions"}
        record = {"group_id": group["group_id"], "product_name": name, "brand": group["brand"],
            "source_urls": group["source_urls"], "listing_ids": group["job_ids"],
            "scope": "main_service" if in_scope else "research_only_outside_current_service_scope",
            "category": category, "unknown_tokens": unknown,
            "structural_findings": [asdict(f) for f in audit.findings],
            "verified_by_automation": verified, "verified_by_owner": False,
            "verification_evidence": evidence,
            "existing_catalog_link": evaluation["best_catalog_match"],
            "catalog_link_decision": evaluation["decision"],
            "recommendation_eligible": False,
            "serving_integration_task": policy["policy"]["serving_integration_task"]}
        rows.append(record)
        if category:
            compiled = build_product(draft, len(rows) + 1, context)
            if compiled:
                record["palette_evidence"] = [{k: ing.get(k) for k in
                    ("ingredient_key", "present", "level", "matching_level", "evidence_tier", "pct_value", "pct_source", "confidence")}
                    for ing in compiled["product_ingredients"] if ing.get("present")]
                record["coverage_cells"] = sorted({f"{i['ingredient_key']}:{i.get('matching_level') or i.get('level') or 'present'}"
                    for i in record["palette_evidence"]})
                proposals.append({"group_id": group["group_id"], "row": draft,
                    "verification_evidence": evidence, "compiled_preview": compiled,
                    "status": "automatically_verified_source" if verified else "ai_reconciliation_needed"})
        if evaluation["decision"] == "automatic_source_link_ready" and verified:
            source_links.append({"catalog_product_id": evaluation["best_catalog_match"]["catalog_product_id"],
                "group_id": group["group_id"], "additional_source_urls": group["source_urls"],
                "action": "append_evidence_without_replacing_human_values", "verification_evidence": evidence})
        if reasons or evaluation["decision"] == "language_mapping_exception":
            ai_queue.append({"group_id": group["group_id"], "product_name": name,
                "reasons": sorted(set(reasons + (["english_inci_mapping"] if evaluation["decision"] == "language_mapping_exception" else []))),
                "owner_action_required": False})
        if evaluation["decision"] in {"identity_mapping_exception", "product_version_exception"}:
            owner_queue.append({"group_id": group["group_id"], "product_name": name,
                "decision": evaluation["decision"], "catalog_match": evaluation["best_catalog_match"],
                "status": "ai_source_recheck_before_owner_escalation"})
    cells = Counter(cell for row in rows if row.get("verified_by_automation") for cell in row.get("coverage_cells", []))
    return {"policy_version": policy["version"], "authorization_ref": policy["authorization_ref"],
        "summary": {"raw_candidates": len(candidates), "review_cases": len(rows),
            "automatically_verified_source_cases": sum(r["verified_by_automation"] for r in rows),
            "main_service_drafts": len(proposals), "ai_reconciliation_cases": len(ai_queue),
            "source_links_ready": len(source_links), "version_identity_rechecks": len(owner_queue),
            "manual_attestations_performed": 0, "master_writes": 0,
            "verified_source_coverage_cells_not_serving_coverage": dict(cells)},
        "observations": rows, "catalog_proposals": proposals, "source_links": source_links,
        "ai_followup_queue": ai_queue, "material_exception_precheck_queue": owner_queue,
        "build_issues": [asdict(i) for i in context.issues],
        "normal_record_owner_action": "none",
        "limits": ["Official source verification is not laboratory confirmation of the manufacturer's formula.",
            "Research estimates do not replace published concentrations.",
            "P1-A32 consumer integration and regression tests are AI work, not a new owner approval gate."]}
