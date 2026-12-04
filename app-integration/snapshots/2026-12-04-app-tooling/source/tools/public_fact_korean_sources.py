"""한국 지역 공식 출처의 언어·사실 필드를 확인하고 legacy 대체 후보를 보존한다.

전용 config의 명시 URL만 기존 저빈도 collector로 읽는다. 새 도메인은 기존 공식
사실정보 rule을 상속하되 host/query를 좁히며, HTTP·차단·속도 정책은 바꾸지 않는다.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from skin_engine import config_loader
from skin_engine.ax.review_triage import formula_tokens
from tools.public_fact_collector import (
    PublicFactCollector, CollectionPolicyError, _atomic_write_json, _decode_html, _normalize_text,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "skin_engine/config/public_fact_korean_sources.json"


def scoped_html(html: str, selector: str | None) -> str:
    if selector is None:
        return html
    # 숨겨진 원문 모달은 공개 HTML의 일부다. 원문이 없으면 전체 본문으로 fallback
    # 하지 않아 상품평·추천상품의 성분을 잘못 수집하지 않는다.
    matches = BeautifulSoup(html, "html.parser").select(selector)
    if len(matches) != 1:
        raise CollectionPolicyError(f"사실 필드 범위가 유일하지 않습니다: {selector} ({len(matches)})")
    return str(matches[0])


def source_policy(config: dict[str, Any]) -> dict[str, Any]:
    policy = copy.deepcopy(config_loader.load("ingredient_source_policy"))
    base = next(r for r in policy["source_rules"] if r["id"] == "official_brand_public_factual")
    existing = {r["id"] for r in policy["source_rules"]}
    for source in config["additional_sources"]:
        if source["id"] in existing or not source["match_domains"]:
            raise CollectionPolicyError("추가 source는 새 ID와 명시 host가 필요합니다.")
        rule = copy.deepcopy(base)
        rule.update(source)
        policy["source_rules"].append(rule)
    return policy


class ScopedCollector(PublicFactCollector):
    scope: str | None = None
    field_selectors: dict[str, str] | None = None

    def _extract_facts(self, html: str, extractors: Any) -> Any:
        selected_html = scoped_html(html, self.scope)
        expected_fields = {field: spec['expected_text'] for field, spec in extractors.items()
                           if isinstance(spec, dict) and 'expected_text' in spec}
        if expected_fields and not self.field_selectors:
            raise CollectionPolicyError("고정 사실값 대조에는 명시된 scope 필드 selector가 필요합니다.")
        if not self.field_selectors:
            return super()._extract_facts(selected_html, extractors)
        self._validate_extractors(extractors)
        if set(self.field_selectors) != set(extractors):
            raise CollectionPolicyError("범위 필드와 manifest 사실 필드가 일치해야 합니다.")
        for field, expected in expected_fields.items():
            if not isinstance(expected, str) or not expected.strip() or len(_normalize_text(expected)) > self.runner['field_extraction'][field]['max_characters']:
                raise CollectionPolicyError("고정 사실값은 해당 필드 길이 제한 내의 문자열이어야 합니다.")
        soup = BeautifulSoup(selected_html, "html.parser")
        facts, warnings = {}, []
        for field, selector in self.field_selectors.items():
            nodes = soup.select(selector)
            if len(nodes) != 1:
                if field in expected_fields:
                    raise CollectionPolicyError(f"고정 사실값 필드 범위가 유일하지 않습니다: {field} ({len(nodes)})")
                warnings.append(f"{field}:scope_not_unique:{len(nodes)}")
                continue
            value = _normalize_text(nodes[0].get_text(" ", strip=True))
            specification = extractors[field]
            if field in expected_fields and value != _normalize_text(expected_fields[field]):
                # Volume is normally optional; omitting a mismatched bound
                # would still create a candidate for the wrong selected SKU.
                raise CollectionPolicyError(f"범위 고정 사실값 불일치: {field}")
            if specification.get("kind") == "exact_text" and value != _normalize_text(specification["value"]):
                warnings.append(f"{field}:expected_text_mismatch")
                continue
            if len(value) > self.runner["field_extraction"][field]["max_characters"]:
                warnings.append(f"{field}:over_max_characters")
            elif value:
                facts[field] = value
        return facts, warnings


def _scope_inspection_bounds(job: dict[str, Any]) -> tuple[int, str]:
    limit = job.get("maximum_inspected_scopes")
    selector = job.get("html_scope_css")
    if type(limit) is not int or limit < 1 or not selector or not job.get("scope_field_selectors"):
        raise CollectionPolicyError("복수 scope 진단에는 명시 범위·필드·양수 상한이 필요합니다.")
    return limit, selector


def inspect_scope_candidates(collector: ScopedCollector, html: str, job: dict[str, Any]) -> dict[str, Any]:
    """Diagnose each explicit factual notice without selecting a product/version.

    This is opt-in inspection evidence, never a collection candidate or a reason
    to relax scoped_html's exactly-one rule. No surrounding text is retained.
    """
    limit, selector = _scope_inspection_bounds(job)
    matches = BeautifulSoup(html, "html.parser").select(selector)
    diagnostic = {"status": "diagnostic_only", "selector": selector,
                  "scope_count": len(matches), "maximum_scopes": limit, "scopes": [],
                  "product_version_selected": False, "recommendation_eligibility_granted": False}
    if len(matches) > limit:
        diagnostic["status"] = "scope_limit_exceeded"
        return diagnostic
    previous_scope, previous_fields = collector.scope, collector.field_selectors
    try:
        collector.scope = None
        collector.field_selectors = job["scope_field_selectors"]
        for index, node in enumerate(matches):
            facts, warnings = collector._extract_facts(str(node), job["fact_extractors"])
            diagnostic["scopes"].append({"scope_index": index, "facts": facts, "warnings": warnings})
    finally:
        collector.scope, collector.field_selectors = previous_scope, previous_fields
    return diagnostic


def inspect_page(collector: PublicFactCollector, job: dict[str, Any]) -> dict[str, Any]:
    if job.get("inspect_scope_candidates"):
        _scope_inspection_bounds(job)
    _, domain = collector._validate_job(job)
    with collector.group_transaction(domain):
        return _inspect_page_unlocked(collector, job)


def _inspect_page_unlocked(collector: PublicFactCollector, job: dict[str, Any]) -> dict[str, Any]:
    if job.get("inspect_scope_candidates"):
        _scope_inspection_bounds(job)
    _, domain = collector._validate_job(job)
    state = collector._state()
    availability = collector._availability(state, domain)
    record: dict[str, Any] = {"url": job["url"], "obtained_at": datetime.now(timezone.utc).isoformat()}
    if availability != "active":
        return {**record, "status": f"deferred_domain_{availability}"}
    _, robots = collector._check_robots(state, job["url"], domain)
    result = collector._fetch(state, domain, job["url"])
    if result is None:
        collector._save_state(state)
        return {**record, "status": "fetch_not_completed"}
    signal = collector._handle_response_signal(state, domain, result, url=job["url"])
    collector._save_state(state)
    record["requested_at"] = record.pop("obtained_at")
    record.update(obtained_at=datetime.now(timezone.utc).isoformat(), http_status=result.status_code, robots_status=robots, response_body_sha256=hashlib.sha256(result.body).hexdigest())
    if 300 <= result.status_code < 400:
        record["redirect_location"] = result.headers.get("Location", result.headers.get("location"))
    if signal:
        return {**record, "status": signal}
    html = _decode_html(result)
    soup = BeautifulSoup(html, "html.parser")
    record["html_lang"] = soup.html.get("lang") if soup.html else None
    record["alternate_locales"] = [
        {"hreflang": tag.get("hreflang"), "href": tag.get("href")}
        for tag in soup.select("link[hreflang]")
    ]
    record["korean_locale_links"] = sorted({
        tag.get("href") for tag in soup.select("a[href]")
        if re.search(r"/(?:ko|kr)(?:-kr)?(?:/|$)", str(tag.get("href")))
    })
    # 구조 진단은 명시된 표제와 DOM 메타데이터만 보존한다. 이웃 텍스트는
    # 사실값/후기/광고 여부를 아직 검증하지 않았으므로 여기서는 저장하지 않는다.
    inspection_labels = job.get("inspection_labels", [])
    if not isinstance(inspection_labels, list):
        raise CollectionPolicyError("구조 진단 label은 허용 사실 필드의 정확 label이어야 합니다.")
    if inspection_labels:
        allowed_labels = {
            label
            for contract in collector.runner["field_extraction"].values()
            for label in contract.get("allowed_labels", [])
        }
        if any(not isinstance(label, str) or label not in allowed_labels for label in inspection_labels):
            raise CollectionPolicyError("구조 진단 label은 허용 사실 필드의 정확 label이어야 합니다.")
    labels = {"전성분", "Ingredients", "제품명", "용량", *inspection_labels}
    scopes = []
    for node in soup.find_all(string=True):
        text = node.strip()
        if text not in labels:
            continue
        parent = node.parent
        # 구조가 깊은 공식 고시도 범위를 정할 수 있게 태그/속성만 더 거슬러
        # 올라간다. 조상 본문(리뷰·마케팅 포함 가능)은 저장하지 않는다.
        ancestors = [{"tag": t.name, "id": t.get("id"), "class": t.get("class")}
                     for t in ([parent] + list(parent.parents))[:6] if t.name != "[document]"]
        next_elements = []
        for nxt in parent.next_siblings:
            if getattr(nxt, "name", None):
                next_elements.append({"tag": nxt.name, "id": nxt.get("id"), "class": nxt.get("class")})
            if len(next_elements) >= 2:
                break
        scopes.append({"label": text, "ancestors": ancestors, "following": next_elements})
    record.update(status="inspected", fact_scope_structure=scopes)
    if job.get("inspect_scope_candidates"):
        if not isinstance(collector, ScopedCollector):
            raise CollectionPolicyError("사실 필드 진단에는 ScopedCollector가 필요합니다.")
        record["scope_candidate_inspection"] = inspect_scope_candidates(collector, html, job)
    return record


def run(
    config_path: Path,
    inspect_only: bool = False,
    selected: list[str] | None = None,
    output_dir_override: str | None = None,
) -> dict[str, Any]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if output_dir_override is not None:
        config["output_dir"] = output_dir_override
    output = ROOT / config["output_dir"]
    output.mkdir(parents=True, exist_ok=True)
    collector = ScopedCollector(source_policy(config), state_path=ROOT / config["state_path"])
    jobs = [j for j in config["jobs"] if (not selected or j["job_id"] in selected) and (inspect_only or not j.get("inspection_only"))]
    aggregate: dict[str, Any] = {"generated_at": datetime.now(timezone.utc).isoformat(), "results": [], "candidates": [], "inspections": [], "catalog_write_performed": False, "owner_verification_performed": False, "recommendation_eligibility_granted": False}
    for job in jobs:
        if inspect_only:
            result = inspect_page(collector, job)
            aggregate["inspections"].append(result)
        else:
            collector.scope = job.get("html_scope_css")
            collector.field_selectors = job.get("scope_field_selectors")
            try:
                result = collector.collect({"version": 1, "jobs": [job]})
            except CollectionPolicyError as exc:
                result = {"results": [{"job_id": job["job_id"], "status": "fact_scope_error", "reason": str(exc)}], "candidates": []}
            aggregate["results"].extend(result["results"])
            for candidate in result["candidates"]:
                candidate["extraction_scope"] = {"html_scope_css": collector.scope, "field_selectors": collector.field_selectors}
            aggregate["candidates"].extend(result["candidates"])
        suffix = "inspect" if inspect_only else "facts"
        # 각 응답은 job ID + 취득시각으로 보존해 재실행이 기존 근거를 덮어쓰지 않는다.
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        _atomic_write_json(output / "captures" / f"{job['job_id']}-{timestamp}-{suffix}.json", result)
        _atomic_write_json(output / f"{'inspection' if inspect_only else 'result'}.json", aggregate)
        print(job["job_id"], result.get("status", [r["status"] for r in result.get("results", [])]), flush=True)
    return aggregate


def rebuild(config_path: Path) -> dict[str, Any]:
    """네트워크 없이 job별 최신 캡처를 조합한다. 이전 캡처는 모두 남는다."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    output = ROOT / config["output_dir"]
    latest: dict[str, tuple[str, dict[str, Any], dict[str, Any] | None]] = {}
    for path in sorted((output / "captures").glob("*-facts.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        candidate_by_job = {row["job_id"]: row for row in payload["candidates"]}
        for row in payload["results"]:
            job = row["job_id"]
            latest[job] = (str(path.relative_to(ROOT)), row, candidate_by_job.get(job))
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "capture_paths": [record[0] for record in latest.values()],
        "results": [record[1] for record in latest.values()],
        "candidates": [record[2] for record in latest.values() if record[2]],
        "catalog_write_performed": False,
        "owner_verification_performed": False,
        "recommendation_eligibility_granted": False,
    }
    _atomic_write_json(output / "result.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--rebuild", action="store_true", help="네트워크 없이 최신 캡처 결과 재조합")
    parser.add_argument("--job", action="append")
    parser.add_argument("--output-dir", help="canary별 build 하위 출력 경로 override")
    parser.add_argument("--ledger", type=Path, help="재조합 결과·원문·catalog 대조를 추적 원장에 보존")
    args = parser.parse_args()
    if args.output_dir:
        override = Path(args.output_dir)
        if override.is_absolute() or ".." in override.parts or not str(override).startswith("build/"):
            raise ValueError("output-dir은 저장소의 build/ 하위 상대 경로여야 합니다.")
    if args.rebuild:
        if args.output_dir:
            raise ValueError("output-dir override는 network canary 실행에만 사용할 수 있습니다.")
        result = rebuild(args.config)
    else:
        result = run(
            args.config,
            inspect_only=args.inspect,
            selected=args.job,
            output_dir_override=args.output_dir,
        )
    if args.ledger:
        catalog = json.loads((ROOT / "build/catalog.json").read_text())
        by_id = {entry["product"]["product_id"]: entry for entry in catalog["products"]}
        comparisons = []
        for candidate in result.get("candidates", []):
            entry = by_id.get(candidate["product_id"])
            if entry is None:
                continue
            official = formula_tokens(candidate["facts"]["full_ingredients"])
            previous = formula_tokens(", ".join(item.get("token_raw") or item["name_raw"] for item in entry["ingredients_raw"]))
            comparisons.append({"job_id": candidate["job_id"], "catalog_product_id": candidate["product_id"],
                "exact_ordered_formula": official == previous,
                "official_token_count": len(official), "catalog_token_count": len(previous),
                "official_only_tokens": [token for token in official if token not in previous],
                "catalog_only_tokens": [token for token in previous if token not in official],
                "same_tokens_different_order": official != previous and sorted(official) == sorted(previous),
                "master_write": False})
        _atomic_write_json(args.ledger, {"result": result, "comparisons": comparisons,
            "configuration": json.loads(args.config.read_text()),
            "catalog_sha256": hashlib.sha256((ROOT / "build/catalog.json").read_bytes()).hexdigest()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
