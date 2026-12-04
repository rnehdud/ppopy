"""제품 정본의 전성분 출처·법적 상태를 읽기 전용으로 감사한다.

법률 적합성을 자동 판정하지 않는다. ``ingredient_source_policy.json``의 운영자
위험 수용·통제 상태를 URL domain에 적용해 재검증 큐와 분포만 만든다. XLSX는 절대 수정하지 않는다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from skin_engine import config_loader
from skin_engine.catalog_build import ROOT, read_rows


DEFAULT_INPUT = ROOT / "data" / "제품카탈로그_입력.xlsx"
DEFAULT_JSON = ROOT / "build" / "catalog_source_audit.json"
DEFAULT_REPORT = ROOT / "build" / "catalog_source_audit.md"


def classify(url: str, policy: dict, row: dict | None = None) -> dict:
    domain = (urlparse(url).hostname or "").lower()
    selected = policy["default_policy"]
    rule_id = "default_policy"
    explicit_type = ((row or {}).get("ingredient_source_type") or "").strip()
    if explicit_type:
        explicit_rule = next(
            (
                rule
                for rule in policy.get("source_rules", [])
                if rule.get("ingredient_source_type") == explicit_type
            ),
            None,
        )
        if explicit_rule is None:
            raise ValueError(f"알 수 없는 ingredient_source_type: {explicit_type}")
        selected = explicit_rule
        rule_id = str(explicit_rule["id"])
    else:
        for rule in policy.get("source_rules", []):
            if domain and domain in {str(item).lower() for item in rule.get("match_domains", [])}:
                selected = rule
                rule_id = str(rule["id"])
                break
    explicit = row or {}
    return {
        "domain": domain or None,
        "rule_id": rule_id,
        "ingredient_source_type": selected.get("ingredient_source_type"),
        "legal_source_status": (explicit.get("legal_source_status") or "").strip() or selected.get("legal_source_status"),
        "ingredient_status": (explicit.get("ingredient_status") or "").strip() or selected.get("ingredient_status"),
        "operational_use_status": (explicit.get("operational_use_status") or "").strip() or selected.get("operational_use_status"),
        "new_commercial_master_ingestion_allowed": selected.get("new_commercial_master_ingestion_allowed", False),
    }


def audit(input_path: Path, policy: dict) -> dict:
    rows = read_rows(input_path)
    products = []
    for row in rows:
        product_id = (row.get("product_id") or "").strip()
        if not product_id or product_id.startswith("예시-"):
            continue
        result = classify((row.get("source_url") or "").strip(), policy, row)
        products.append({
            "product_id": product_id,
            "source_snapshot": (row.get("source_snapshot") or "").strip() or None,
            "verified_by_owner": str(row.get("verified_by_owner") or "").lower() == "true",
            **result,
        })

    def counts(key: str) -> dict[str, int]:
        return dict(sorted(Counter(str(item.get(key) or "unknown") for item in products).items()))

    return {
        "generated_at": date.today().isoformat(),
        "input": str(input_path.relative_to(ROOT) if input_path.is_relative_to(ROOT) else input_path),
        "input_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest(),
        "policy_version": policy["version"],
        "product_count": len(products),
        "owner_verified_count": sum(item["verified_by_owner"] for item in products),
        "counts": {
            "domain": counts("domain"),
            "ingredient_source_type": counts("ingredient_source_type"),
            "legal_source_status": counts("legal_source_status"),
            "ingredient_status": counts("ingredient_status"),
            "operational_use_status": counts("operational_use_status"),
        },
        "products": products,
    }


def render_markdown(result: dict) -> str:
    counts = result["counts"]
    lines = [
        "# 카탈로그 전성분 출처 감사",
        "",
        f"> 생성일: {result['generated_at']} · 입력 SHA-256: `{result['input_sha256']}` · 읽기 전용",
        "",
        "이 리포트는 법률 판단이 아니라 config에 기록된 운영자 위험 수용·통제 상태를 적용한 재검증 큐다.",
        "",
        f"- 제품: **{result['product_count']}건**",
        f"- owner 검증: **{result['owner_verified_count']}건**",
        f"- domain: `{json.dumps(counts['domain'], ensure_ascii=False, sort_keys=True)}`",
        f"- 전성분 출처 유형: `{json.dumps(counts['ingredient_source_type'], ensure_ascii=False, sort_keys=True)}`",
        f"- 법적 상태: `{json.dumps(counts['legal_source_status'], ensure_ascii=False, sort_keys=True)}`",
        f"- 전성분 상태: `{json.dumps(counts['ingredient_status'], ensure_ascii=False, sort_keys=True)}`",
        f"- 운영 사용 상태: `{json.dumps(counts['operational_use_status'], ensure_ascii=False, sort_keys=True)}`",
        "",
        "## 운영 결론",
        "",
        "- 기존 원문·스냅샷을 삭제하거나 덮어쓰지 않는다.",
        "- `reverify_required`는 추천·상업용 master 확정이 아니라 대체 출처 확인 대기다.",
        "- 공개·비로그인 페이지의 제품 사실정보는 P0-H03 위험 수용과 rate limit·중단 신호 통제 아래 수동/자동 관측할 수 있다.",
        "- 자동 관측 뒤에도 provenance·제품 버전·owner 검증·롤백 조건을 갖춘 레코드만 추천 자격을 얻는다.",
        "- 접근통제·차단 우회와 이미지·마케팅 문구·리뷰·사용자 Q&A 원문 수집은 금지한다.",
        "- 직접 구매·사용자 패키지는 별도 버전·사진·개인정보·사람 검증 게이트를 따른다.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)
    policy = config_loader.load("ingredient_source_policy")
    result = audit(args.input, policy)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.report.write_text(render_markdown(result), encoding="utf-8")
    print(f"제품 {result['product_count']}건 · owner 검증 {result['owner_verified_count']}건")
    print(json.dumps(result["counts"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
