"""P1-A06 전성분 전사 사전감사.

이 모듈은 전성분 텍스트의 구조적 이상을 찾아 사람 검토 순서를 정한다. 통과 결과는
``verified_by_owner``를 만들지 않으며 추천 자격을 부여하지 않는다. 공식 원문과 제품
옵션의 최종 대조는 운영자 작업이다.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from . import config_loader
from .bundle_split import split_bundle
from .catalog_build import ROOT, anchor_scan, normalize, read_rows, split_ingredients


@dataclass(frozen=True)
class AuditFinding:
    code: str
    severity: str
    message: str
    field: str = "full_ingredients"
    original_severity: str | None = None
    owner_resolution_status: str | None = None
    owner_resolution_ref: str | None = None
    reason_key: str | None = None
    position: int | None = None
    raw_token: str | None = None
    nearest_candidates: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProductAuditResult:
    product_id: str
    category: str
    form: str
    ingredient_count: int
    findings: tuple[AuditFinding, ...]
    preflight_passed: bool
    rules_version: str
    evidence_ref: str | None = None


def load_rules() -> dict[str, Any]:
    return config_loader.load("transcription_audit_rules")


def _apply_owner_resolutions(
    product_id: str,
    ingredient_text: str,
    findings: list[AuditFinding],
    rules: dict[str, Any],
) -> list[AuditFinding]:
    """현재 원문 해시에만 운영자 판정을 적용하고 원래 심각도를 보존한다.

    제품 전성분이 바뀐 뒤 과거 판정으로 새 C3/C4를 조용히 숨기지 않도록 해시가
    완전히 같을 때만 review를 해제한다. 이는 구조 신호 해제일 뿐 owner_verified나
    추천 자격 승격이 아니다.
    """

    resolution = rules.get("owner_resolutions", {}).get(product_id)
    if not resolution:
        return findings
    digest = hashlib.sha256((ingredient_text or "").encode("utf-8")).hexdigest()
    if digest != resolution.get("full_ingredients_sha256"):
        return findings
    resolved_codes = set(resolution.get("resolved_codes", []))
    updated: list[AuditFinding] = []
    for finding in findings:
        if finding.code not in resolved_codes or finding.severity != "review":
            updated.append(finding)
            continue
        updated.append(
            AuditFinding(
                code=finding.code,
                severity="info",
                message=f"{finding.message} · 운영자 정상 판정으로 review 해제: {resolution['reason']}",
                field=finding.field,
                original_severity=finding.severity,
                owner_resolution_status="resolved_normal",
                owner_resolution_ref=resolution.get("evidence_ref"),
                reason_key=finding.reason_key,
                position=finding.position,
                raw_token=finding.raw_token,
                nearest_candidates=finding.nearest_candidates,
            )
        )
    return updated


def _catalog_rows(path: Path) -> list[dict[str, str]]:
    return [
        row
        for row in read_rows(path)
        if row.get("product_id")
        and not row["product_id"].startswith("예시-")
        and not row["product_id"].lower().startswith("example-")
    ]


def _external_lexicon_path(rules: dict[str, Any]) -> Path:
    return ROOT / rules.get("lexicon", {}).get("path", "data/mfds_ingredient_lexicon.json")


def load_external_lexicon(rules: dict[str, Any] | None = None) -> tuple[set[str], dict[str, Any]] | None:
    """추적 가능한 식약처 compact 사전을 읽는다. 인증값이나 원응답은 필요하지 않다."""

    resolved = rules or load_rules()
    path = _external_lexicon_path(resolved)
    if not path.is_file():
        if resolved.get("lexicon", {}).get("missing_is_error"):
            raise FileNotFoundError(f"외부 성분 사전이 없습니다: {path}")
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    terms = payload.get("terms")
    meta = payload.get("_meta") or {}
    if not isinstance(terms, list) or not all(isinstance(term, str) for term in terms):
        raise ValueError(f"외부 성분 사전 구조가 올바르지 않습니다: {path}")
    return {normalize(term) for term in terms if normalize(term)}, meta


def build_lexicon(
    rows: Iterable[dict[str, str]],
    rules: dict[str, Any] | None = None,
    *,
    external_terms: Iterable[str] | None = None,
) -> set[str]:
    """식약처 외부 기준선을 우선하고, 없을 때만 개발용 카탈로그 사전을 사용한다.

    외부 미등록은 오타 확정이 아니다. 이 사전은 사람의 공식 제품 원문 대조를 대체하지
    않으며, ``external_terms``는 네트워크 없는 고정 테스트에서만 주입한다.
    """

    resolved = rules or load_rules()
    external = load_external_lexicon(resolved) if external_terms is None else None
    if external_terms is not None:
        tokens = {normalize(term) for term in external_terms if normalize(term)}
    elif external is not None:
        tokens = external[0]
    else:
        tokens = {
            normalize(name)
            for row in rows
            for name in split_ingredients(row.get("full_ingredients", ""))
            if normalize(name)
        }
    for item in resolved.get("prohibited_ingredients", []):
        tokens.update(normalize(alias) for alias in item.get("aliases", []))
    return tokens


def build_prefix_truncation_index(
    lexicon: Iterable[str], rules: dict[str, Any]
) -> dict[str, tuple[str, ...]]:
    """말미 1~N자가 빠진 긴 토큰에 소수의 외부 사전 후보만 연결한다.

    후보는 자동 교정값이 아니다. 여러 후보가 있으면 그대로 보여 주고 원문 대조를 요구한다.
    """

    spec = rules.get("lexicon", {}).get("prefix_truncation", {})
    if not spec.get("enabled"):
        return {}
    min_length = int(spec.get("min_token_length", 6))
    max_missing = int(spec.get("max_missing_chars", 3))
    max_candidates = int(spec.get("max_candidate_count", 3))
    candidates: dict[str, set[str]] = {}
    for term in lexicon:
        normalized = normalize(term)
        for missing in range(1, max_missing + 1):
            if len(normalized) - missing < min_length:
                continue
            candidates.setdefault(normalized[:-missing], set()).add(normalized)
    return {
        prefix: tuple(sorted(values))
        for prefix, values in candidates.items()
        if 1 <= len(values) <= max_candidates
    }


def nearest_dictionary_candidates(
    token: str,
    lexicon: Iterable[str],
    rules: dict[str, Any],
) -> tuple[str, ...]:
    """사전 미등록 토큰의 검토 후보를 제안하되 자동 교정하지 않는다.

    편집 유사도는 오타 가능성을 좁히는 힌트일 뿐 canonical 판정이 아니다. 정상 신원료나
    긴 복합명에도 가까운 기존 용어가 나올 수 있으므로 C1의 info 정책은 바꾸지 않는다.
    """

    spec = rules.get("lexicon", {}).get("nearest_candidates", {})
    if not spec.get("enabled", True) or not token:
        return ()
    return tuple(
        difflib.get_close_matches(
            token,
            sorted(set(lexicon)),
            n=int(spec.get("max_candidate_count", 3)),
            cutoff=float(spec.get("similarity_cutoff", 0.82)),
        )
    )


def _is_water_like(name: str, rules: dict[str, Any]) -> bool:
    spec = rules["first_ingredient_check"]
    raw = (name or "").strip()
    if any(marker in raw for marker in spec.get("label_contamination_markers", [])):
        return False
    value = normalize(raw)
    if value in {normalize(item) for item in spec.get("exact", [])}:
        return True
    # 함량 괄호는 normalize에서 제거되므로 `토마토수(680,000 ppm)`도 안전하게 판정된다.
    return any(value.endswith(normalize(suffix)) for suffix in spec.get("accepted_suffixes", []))


def _is_aqueous(first: str, form: str, rules: dict[str, Any]) -> bool:
    spec = rules["aqueous_detection"]
    if spec.get("first_ingredient_can_override_form") and _is_water_like(first, rules):
        return True
    if form in spec.get("anhydrous_forms", []):
        return False
    return form in spec.get("forms", [])


def _prohibited_hits(names: list[str], rules: dict[str, Any]) -> list[str]:
    present = {normalize(name) for name in names}
    hits: list[str] = []
    for item in rules.get("prohibited_ingredients", []):
        aliases = {normalize(alias) for alias in item.get("aliases", [])}
        if present & aliases:
            hits.append(item["canonical"])
    return hits


def order_plausibility_signals(
    row: dict[str, str],
    names: list[str] | None = None,
    rules: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """저장 순서의 내부 정합성을 관측한다. 어떤 신호도 오류 확정이나 자동 강등이 아니다."""

    resolved = rules or load_rules()
    spec = resolved.get("order_plausibility", {})
    if not spec.get("enabled", False):
        return []
    ingredients = names if names is not None else split_ingredients(row.get("full_ingredients", ""))
    if not ingredients:
        return []
    normalized = [normalize(item) for item in ingredients]
    category = (row.get("category") or "").strip()
    form = (row.get("form") or "").strip()
    signals: list[dict[str, Any]] = []

    water_terms = {normalize(item) for item in spec.get("water_exact", [])}
    water_positions = [index + 1 for index, token in enumerate(normalized) if token in water_terms]
    if (
        water_positions
        and form in spec.get("aqueous_forms", [])
        and form not in spec.get("anhydrous_forms", [])
    ):
        position = water_positions[0]
        threshold = max(
            int(spec.get("water_late_min_position", 10)),
            math.ceil(len(ingredients) * float(spec.get("water_late_fraction_min", 0.4))),
        )
        if position >= threshold:
            signals.append(
                {
                    "signal": "S1_water_late",
                    "reason_key": "order_plausibility_water_late",
                    "position": position,
                    "token": ingredients[position - 1],
                    "message": f"수성 제형에서 물 계열이 {position}/{len(ingredients)} 위치에 있습니다.",
                }
            )

    pct_pattern = re.compile(r"(?<![\d,])(\d+(?:\.\d+)?)\s*%")
    declared: list[tuple[int, float, str]] = []
    for position, token in enumerate(ingredients, start=1):
        match = pct_pattern.search(token)
        if match:
            declared.append((position, float(match.group(1)), token))
    later_min = float(spec.get("direct_pct_later_min", 1.0))
    for left, right in zip(declared, declared[1:]):
        if right[1] >= later_min and left[1] + 1e-12 < right[1]:
            signals.append(
                {
                    "signal": "S2_declared_pct_inversion",
                    "reason_key": "order_plausibility_declared_pct_inversion",
                    "position": right[0],
                    "token": right[2],
                    "message": f"직접 표기 {left[1]:g}%가 {right[1]:g}%보다 앞에 있어 순서 역전 후보입니다.",
                }
            )
            break

    if category not in spec.get("colorant_exempt_categories", []):
        colorants = {normalize(item) for item in spec.get("colorants", [])}
        max_position = int(spec.get("colorant_early_max_position", 6))
        max_fraction = float(spec.get("colorant_early_fraction_max", 0.2))
        for position, token in enumerate(normalized, start=1):
            if token in colorants and position <= max_position and position / len(ingredients) <= max_fraction:
                signals.append(
                    {
                        "signal": "S3_colorant_early",
                        "reason_key": "order_plausibility_colorant_early",
                        "position": position,
                        "token": ingredients[position - 1],
                        "message": f"비선케어 제품에서 착색제 후보 `{ingredients[position - 1]}`가 {position}/{len(ingredients)} 위치에 있습니다.",
                    }
                )

    regulatory = config_loader.load("regulatory_limits")
    tier1 = regulatory["anchors"]["preservative"]["tier1"]["items"]
    anchor_terms: dict[str, str] = {}
    for item in tier1:
        for term in [item["name"], *item.get("aliases", [])]:
            anchor_terms[normalize(term)] = item["name"]
    anchor_max = int(spec.get("tier1_anchor_early_max_position", 3))
    for position, token in enumerate(normalized, start=1):
        if token in anchor_terms and position <= anchor_max:
            signals.append(
                {
                    "signal": "S4_tier1_anchor_early",
                    "reason_key": "order_plausibility_tier1_anchor_early",
                    "position": position,
                    "token": ingredients[position - 1],
                    "message": f"법정 한도 tier1 앵커 `{anchor_terms[token]}`가 {position}/{len(ingredients)} 위치에 있습니다.",
                }
            )
            break
    return signals


def compare_snapshot_value(
    *, current: str, reextracted: str, previous_auto: str | None
) -> AuditFinding | None:
    """C7 3자 비교. 값을 수정하지 않고 변경의 성격만 반환한다."""

    if current == reextracted:
        return None
    if previous_auto is not None and current == previous_auto:
        return AuditFinding("C7", "review", "자동 재추출 결과가 직전 자동값과 달라졌습니다.")
    return AuditFinding("C7", "info", "현재 값은 직전 자동값과 달라 사람 편집으로 보존합니다.")


def _bundle_ingredient_groups(row: dict[str, str]) -> list[list[str]] | None:
    """P1-A07 승인 경계만 감사에서 구성품별로 본다.

    부모 행은 서로 다른 구성품의 공통 성분을 C6 전사 중복으로 오인하지 않도록
    virtual group으로 검사한다. 자식 행은 이미 한 구성품만 담으므로 일반 단일 행
    검사 경로를 그대로 쓴다.
    """
    rules = config_loader.load("bundle_split_rules")
    pid = row.get("product_id", "")
    target = next(
        (
            item
            for key in ("targets", "supplemental_marker_regressions")
            for item in rules.get(key, [])
            if item.get("parent_product_id") == pid
        ),
        None,
    )
    if target is None:
        return None
    proposal = split_bundle(row.get("full_ingredients", ""), target)
    if not proposal.accepted_for_owner_review:
        return None
    return [split_ingredients(component.ingredient_text_raw) for component in proposal.components]


def audit_product(
    row: dict[str, str],
    *,
    lexicon: set[str],
    prefix_index: dict[str, tuple[str, ...]] | None = None,
    rules: dict[str, Any] | None = None,
    snapshot_values: tuple[str, str | None] | None = None,
    ingredient_groups: list[list[str]] | None = None,
) -> ProductAuditResult:
    resolved = rules or load_rules()
    thresholds = resolved["thresholds"]
    pid = (row.get("product_id") or "").strip()
    category = (row.get("category") or "").strip()
    form = (row.get("form") or "").strip()
    groups = ingredient_groups or [split_ingredients(row.get("full_ingredients", ""))]
    names = [name for group in groups for name in group]
    normalized = [normalize(name) for name in names]
    findings: list[AuditFinding] = []
    truncation_candidates = prefix_index or build_prefix_truncation_index(lexicon, resolved)

    unknown_positions = {index for index, token in enumerate(normalized) if token and token not in lexicon}
    short_allowlist = {normalize(token) for token in resolved.get("short_token_allowlist", [])}
    short_positions = {
        index
        for index, token in enumerate(normalized)
        if token
        and len(token) < thresholds["normalized_token_length_min"]
        and token not in short_allowlist
    }
    long_positions = {
        index
        for index, token in enumerate(normalized)
        if len(token) > thresholds["normalized_token_length_max"]
    }
    abnormal_positions = short_positions | long_positions
    for index in sorted(unknown_positions):
        candidates = truncation_candidates.get(normalized[index], ())
        nearest = nearest_dictionary_candidates(normalized[index], lexicon, resolved)
        severity = "review" if index in abnormal_positions or candidates else "info"
        message = f"외부 사전 미등록 토큰 위치 {index + 1}: `{names[index]}`"
        if candidates:
            message += " · 말미 절단 후보 " + ", ".join(f"`{item}`" for item in candidates)
        if nearest:
            message += " · 근접 후보 " + ", ".join(f"`{item}`" for item in nearest)
        findings.append(
            AuditFinding(
                "C1",
                severity,
                message,
                reason_key="dictionary_miss",
                position=index + 1,
                raw_token=names[index],
                nearest_candidates=nearest,
            )
        )
    for index in sorted(abnormal_positions):
        # 짧은 조각은 현재 카탈로그에서 만든 순환 사전에 이미 들어 있어도 review다.
        # 실제로 `글리`와 `소듐`이 사전에 등록된 탓에 C1은 놓쳤지만 구조상 완결되지 않은
        # 토큰이라는 사실은 변하지 않는다. 긴 토큰은 복합 성분명일 수 있어 기존 정책 유지.
        severity = "review" if index in short_positions or index in unknown_positions else "info"
        kind = "허용목록 밖 짧은 토큰" if index in short_positions else "긴 토큰"
        findings.append(
            AuditFinding(
                "C2",
                severity,
                f"{kind} 위치 {index + 1}: `{names[index]}` ({len(normalized[index])}자)",
            )
        )

    regulatory = config_loader.load("regulatory_limits")
    notice = config_loader.load("regulatory_notice_rules")
    rinse_off_categories = notice.get("complete_notice_requirements", {}).get(
        "rinse_off_categories", []
    )
    product_usage = "rinse_off" if category in rinse_off_categories else "other"
    anchor_rank, _, _, _ = anchor_scan(
        names,
        regulatory["anchors"]["preservative"],
        category,
        product_usage=product_usage,
    )
    first = names[0] if names else ""
    if names and anchor_rank is None and _is_aqueous(first, form, resolved):
        findings.append(
            AuditFinding(
                "C3",
                "review",
                "수성 제형에서 법정·보조 앵커가 검출되지 않았습니다. 잘림·표기 변형·대체 보존 시스템을 검토하세요.",
            )
        )

    median = resolved.get("category_ingredient_count_medians", {}).get(category)
    if median is not None and len(names) < median * thresholds["category_median_fraction_min"]:
        findings.append(AuditFinding("C4", "review", f"성분 {len(names)}개로 카테고리 중앙값 {median}개의 하한 미만입니다."))

    first_spec = resolved["first_ingredient_check"]
    if names and category in first_spec.get("categories", []) and not _is_water_like(first, resolved):
        findings.append(AuditFinding("C5", "review", "수성 카테고리의 첫 성분이 물 계열로 인식되지 않습니다."))

    for group_index, group in enumerate(groups, start=1):
        for signal in order_plausibility_signals(row, group, resolved):
            component = f"구성품 {group_index} · " if len(groups) > 1 else ""
            findings.append(
                AuditFinding(
                    "C5",
                    resolved["order_plausibility"].get("severity", "info"),
                    component + signal["message"] + " · detect-only",
                    reason_key=signal["reason_key"],
                    position=signal["position"],
                    raw_token=signal["token"],
                )
            )

    duplicate_sets = [
        {token for token, count in Counter(normalize(name) for name in group).items() if token and count > 1}
        for group in groups
    ]
    duplicates = sorted(set().union(*duplicate_sets)) if duplicate_sets else []
    if duplicates:
        findings.append(AuditFinding("C6", "review", f"정규화 기준 중복 성분 {len(duplicates)}종"))

    if snapshot_values is not None:
        reextracted, previous_auto = snapshot_values
        finding = compare_snapshot_value(
            current=row.get("full_ingredients", ""),
            reextracted=reextracted,
            previous_auto=previous_auto,
        )
        if finding:
            findings.append(finding)

    hits = _prohibited_hits(names, resolved)
    if hits:
        findings.append(AuditFinding("C8", "blocking", "배합금지 목록 검출: " + ", ".join(hits)))

    findings = _apply_owner_resolutions(
        pid,
        row.get("full_ingredients", ""),
        findings,
        resolved,
    )

    severity_order = {name: index for index, name in enumerate(resolved["severity_order"])}
    findings.sort(key=lambda item: (-severity_order[item.severity], item.code, item.message))
    preflight_passed = not any(item.severity in {"blocking", "review"} for item in findings)
    return ProductAuditResult(
        product_id=pid,
        category=category,
        form=form,
        ingredient_count=len(names),
        findings=tuple(findings),
        preflight_passed=preflight_passed,
        rules_version=resolved["version"],
        evidence_ref=(row.get("source_snapshot") or "").strip() or None,
    )


def audit_catalog(
    rows: list[dict[str, str]],
    rules: dict[str, Any] | None = None,
    *,
    snapshot_values: dict[str, tuple[str, str | None]] | None = None,
) -> list[ProductAuditResult]:
    resolved = rules or load_rules()
    lexicon = build_lexicon(rows, resolved)
    prefix_index = build_prefix_truncation_index(lexicon, resolved)
    return [
        audit_product(
            row,
            lexicon=lexicon,
            prefix_index=prefix_index,
            rules=resolved,
            snapshot_values=(snapshot_values or {}).get(row.get("product_id", "")),
            ingredient_groups=_bundle_ingredient_groups(row),
        )
        for row in rows
    ]


def extract_snapshot_comparisons(
    rows: list[dict[str, str]],
    *,
    snapshot_dir: Path = ROOT / "data" / "snapshots",
    auto_prev_path: Path = ROOT / "docs" / "launch_evidence" / "ledger" / "auto_prev.json",
) -> tuple[dict[str, tuple[str, str | None]], dict[str, int]]:
    """C7용 스냅샷 재추출값을 모은다. 원본·엑셀은 수정하지 않는다."""

    from tools.extract_snapshot import extract

    previous: list[dict[str, Any]] = []
    if auto_prev_path.exists():
        loaded = json.loads(auto_prev_path.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            previous = [item for item in loaded if isinstance(item, dict)]
    previous_by_pid = {str(item.get("product_id") or ""): item for item in previous}
    previous_by_snapshot = {str(item.get("source_snapshot") or ""): item for item in previous}

    comparisons: dict[str, tuple[str, str | None]] = {}
    coverage = Counter()
    for row in rows:
        pid = row.get("product_id", "")
        # P1-A07 자식 행은 부모 PDF 전체가 아니라 guarded write가 보존한 구성품별
        # sources[].raw_ingredients가 C7 비교 원문이다. 부모 PDF를 다시 추출해 자식
        # 성분과 비교하면 모든 자식이 사람 편집처럼 보이는 거짓 양성이 생긴다.
        if row.get("parent_product_id"):
            try:
                sources = json.loads(row.get("sources") or "[]")
            except json.JSONDecodeError:
                coverage["bundle_component_source_invalid"] += 1
                continue
            component_source = next(
                (
                    source
                    for source in sources
                    if isinstance(source, dict)
                    and source.get("comparison_type") == "bundle_split_from_parent"
                    and isinstance(source.get("raw_ingredients"), str)
                ),
                None,
            )
            if component_source is None:
                coverage["bundle_component_source_missing"] += 1
                continue
            raw = component_source["raw_ingredients"]
            comparisons[pid] = (raw, raw)
            coverage["bundle_component_compared"] += 1
            continue
        named = snapshot_dir / row.get("source_snapshot", "")
        fallback = snapshot_dir / f"oy-{pid.rsplit('-', 1)[-1]}.pdf"
        path = named if named.is_file() else fallback
        if not path.is_file():
            coverage["missing_snapshot"] += 1
            continue
        try:
            extracted = extract(path).get("full_ingredients") or ""
        except Exception:  # 개별 PDF 실패가 나머지 감사를 막으면 안 된다.
            coverage["extract_error"] += 1
            continue
        prev = previous_by_pid.get(pid) or previous_by_snapshot.get(row.get("source_snapshot", "")) or {}
        comparisons[pid] = (str(extracted), prev.get("full_ingredients"))
        coverage["compared"] += 1
    return comparisons, dict(coverage)


def _load_fixture_rows(path: Path) -> list[dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [{**payload["template"], **case} for case in payload["cases"]]


def _apply_fixture_mutation(row: dict[str, str], operation: str) -> dict[str, str]:
    changed = dict(row)
    names = split_ingredients(row["full_ingredients"])
    if operation == "remove_comma":
        names[1] = names[1] + names.pop(2)
    elif operation == "truncate_tail":
        names = names[:9]
    elif operation == "remove_first":
        names = names[1:]
    elif operation == "duplicate_token":
        names.append(names[3])
    elif operation == "one_character_typo":
        names[5] = names[5][:-1] + "두"
    else:
        raise ValueError(f"알 수 없는 변형: {operation}")
    changed["full_ingredients"] = ", ".join(names)
    return changed


def evaluate_fixture_suite(
    golden_path: Path,
    mutations_path: Path,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """사전 고정된 구조 회귀·변형 검출 기준을 수치로 평가한다."""

    resolved = rules or load_rules()
    rows = _load_fixture_rows(golden_path)
    mutations = json.loads(mutations_path.read_text(encoding="utf-8"))
    lexicon = build_lexicon(rows, resolved)
    severity_rank = {name: index for index, name in enumerate(resolved["severity_order"])}

    detected = total = 0
    for operation in mutations["operations"]:
        for row in rows:
            total += 1
            result = audit_product(
                _apply_fixture_mutation(row, operation["id"]),
                lexicon=lexicon,
                rules=resolved,
            )
            codes = {finding.code for finding in result.findings}
            minimum = severity_rank[operation["minimum_severity"]]
            if set(operation["expected_codes"]).issubset(codes) and any(
                severity_rank[finding.severity] >= minimum for finding in result.findings
            ):
                detected += 1

    originals = [audit_product(row, lexicon=lexicon, rules=resolved) for row in rows]
    false_positives = sum(not result.preflight_passed for result in originals)
    prohibited_misses = 0
    for case in mutations["prohibited_cases"]:
        row = {**rows[0], **case}
        row["full_ingredients"] += ", " + case["ingredient"]
        result = audit_product(row, lexicon=lexicon, rules=resolved)
        if not any(f.code == "C8" and f.severity == "blocking" for f in result.findings):
            prohibited_misses += 1

    thresholds = resolved["thresholds"]
    metrics = {
        "golden_cases": len(rows),
        "golden_preflight_passes": sum(result.preflight_passed for result in originals),
        "injected_cases": total,
        "injected_detected": detected,
        "injected_error_detection_rate": detected / total if total else 0,
        "normal_review_false_positive_rate": false_positives / len(rows) if rows else 0,
        "prohibited_misses": prohibited_misses,
    }
    metrics["passed"] = (
        metrics["golden_cases"] == thresholds["golden_cases_required"]
        and metrics["golden_preflight_passes"] == metrics["golden_cases"]
        and metrics["injected_error_detection_rate"] >= thresholds["injected_error_detection_rate_min"]
        and metrics["normal_review_false_positive_rate"] <= thresholds["normal_review_false_positive_rate_max"]
        and metrics["prohibited_misses"] <= thresholds["prohibited_misses_max"]
    )
    return metrics


def summarize(results: Iterable[ProductAuditResult]) -> dict[str, Any]:
    result_list = list(results)
    severity_counts = Counter(f.severity for result in result_list for f in result.findings)
    code_counts = Counter(f.code for result in result_list for f in result.findings)
    product_severity = Counter()
    for result in result_list:
        levels = {finding.severity for finding in result.findings}
        if "blocking" in levels:
            product_severity["blocking"] += 1
        elif "review" in levels:
            product_severity["review"] += 1
        else:
            product_severity["preflight_passed"] += 1
    return {
        "products": len(result_list),
        "product_status_counts": dict(product_severity),
        "finding_severity_counts": dict(severity_counts),
        "finding_code_counts": dict(code_counts),
        "owner_resolved_findings": sum(
            finding.owner_resolution_status == "resolved_normal"
            for result in result_list
            for finding in result.findings
        ),
    }


def render_report(
    results: list[ProductAuditResult],
    input_path: Path,
    *,
    fixture_metrics: dict[str, Any] | None = None,
    snapshot_coverage: dict[str, int] | None = None,
) -> str:
    summary = summarize(results)
    rules = load_rules()
    external = load_external_lexicon(rules)
    if external is None:
        lexicon_notice = (
            "> ⚠️ 외부 사전이 없어 현재 카탈로그를 개발용 기준선으로 사용했습니다. "
            "이미 들어간 오타·잘림을 정답으로 받아들일 수 있습니다."
        )
    else:
        meta = external[1]
        lexicon_notice = (
            f"> C1 기준선: 식약처 외부 사전 {meta.get('term_count', len(external[0])):,}개 용어 · "
            f"기준일 {meta.get('data_as_of', rules['lexicon'].get('data_as_of', '—'))}. "
            "미등록만으로 오타를 확정하지 않습니다."
        )
    lines = [
        "# 전성분 전사 사전감사 리포트",
        "",
        f"> 생성: {date.today().isoformat()} · 입력 `{input_path}` · 규칙 {results[0].rules_version if results else '—'}",
        "> 자동 통과는 구조적 오류 신호가 없다는 뜻이며, 운영자 원문 대조나 추천 자격을 대체하지 않습니다.",
        lexicon_notice,
        "",
        f"- 제품 {summary['products']}건",
        f"- blocking {summary['product_status_counts'].get('blocking', 0)}건",
        f"- review {summary['product_status_counts'].get('review', 0)}건",
        f"- 사전감사 통과 {summary['product_status_counts'].get('preflight_passed', 0)}건",
        f"- 운영자 정상 판정으로 review 해제 {summary['owner_resolved_findings']}건 (원래 규칙·심각도 보존)",
        "",
        "## 규칙별 발견",
        "",
        "| 규칙 | 발견 수 |",
        "|---|---:|",
    ]
    for code in [f"C{i}" for i in range(1, 9)]:
        lines.append(f"| {code} | {summary['finding_code_counts'].get(code, 0)} |")

    if fixture_metrics:
        lines += [
            "",
            "## 사전 고정 회귀·변형 검증",
            "",
            f"- 구조 회귀: {fixture_metrics['golden_preflight_passes']}/{fixture_metrics['golden_cases']}",
            f"- 주입 오류 검출: {fixture_metrics['injected_detected']}/{fixture_metrics['injected_cases']} "
            f"({fixture_metrics['injected_error_detection_rate']:.1%})",
            f"- 정상 구조 review 오탐: {fixture_metrics['normal_review_false_positive_rate']:.1%}",
            f"- 배합금지 테스트 누락: {fixture_metrics['prohibited_misses']}건",
            f"- 고정 기준 통과: {'예' if fixture_metrics['passed'] else '아니오'}",
            "",
            "> 이 20건은 검사기 구조 회귀용이며 실제 제품 원문 정확성의 사람 정답셋이 아닙니다.",
        ]
    if snapshot_coverage is not None:
        lines += [
            "",
            "## C7 스냅샷 재추출 범위",
            "",
            f"- 대조 {snapshot_coverage.get('compared', 0)}건",
            f"- 스냅샷 누락 {snapshot_coverage.get('missing_snapshot', 0)}건",
            f"- 추출 오류 {snapshot_coverage.get('extract_error', 0)}건",
            "",
            "> 같은 PDF를 같은 계열 파서로 재추출한 대조이므로 사람의 시각적 원문 대조를 대체하지 않습니다.",
        ]

    for severity in ("blocking", "review", "info"):
        lines += ["", f"## {severity}", ""]
        selected = [
            (result, finding)
            for result in results
            for finding in result.findings
            if finding.severity == severity
        ]
        selected.sort(key=lambda item: (item[1].code, item[0].product_id, item[1].message))
        if not selected:
            lines.append("없음")
            continue
        lines += ["| product_id | 규칙 | 내용 | 근거 참조 |", "|---|---|---|---|"]
        for result, finding in selected:
            lines.append(
                f"| {result.product_id} | {finding.code} | {finding.message} | {result.evidence_ref or '—'} |"
            )

    lines += [
        "",
        "## 해석 제한",
        "",
        "- C1 외부 사전 미등록은 신규·표기 변형·사전 최신성 차이일 수 있으므로 단독으로는 info입니다. 소수의 말미 절단 후보나 구조 이상이 함께 있을 때만 review이며 후보를 자동 교정하지 않습니다.",
        "- C3~C6은 오류 의심 신호이며 실제 오류 확정이 아닙니다.",
        "- C7은 재추출값이 제공될 때만 실행되며 사람 수정값은 절대 덮어쓰지 않습니다.",
        "- 운영자 정상 판정은 현재 전성분 SHA-256과 규칙 코드가 모두 맞을 때만 적용합니다. 원문이 바뀌면 과거 해제는 자동 만료됩니다.",
        "- 운영자 확인 전 `verified_by_owner=false`와 추천 비노출 상태를 유지합니다.",
    ]
    return "\n".join(lines) + "\n"


def render_order_plausibility_report(
    results: list[ProductAuditResult], input_path: Path
) -> str:
    selected = [
        (result, finding)
        for result in results
        for finding in result.findings
        if (finding.reason_key or "").startswith("order_plausibility_")
    ]
    counts = Counter(finding.reason_key for _, finding in selected)
    products = {result.product_id for result, _ in selected}
    lines = [
        "# 전성분 순서 정합성 관측",
        "",
        f"> 생성 {date.today().isoformat()} · 입력 `{input_path}` · detect-only",
        "> 신호는 함량순 위반 확정이 아니며 등급·추천 자격·출처를 자동 변경하지 않습니다.",
        "",
        f"- 전체 제품: `{len(results)}`건",
        f"- 신호 제품: `{len(products)}`건",
        f"- 총 신호: `{len(selected)}`건",
        "",
        "| 신호 | 건수 |",
        "|---|---:|",
    ]
    for key in sorted(counts):
        lines.append(f"| `{key}` | {counts[key]} |")
    lines += [
        "",
        "## 제품별 관측",
        "",
        "| product_id | 위치 | 신호 | 내용 |",
        "|---|---:|---|---|",
    ]
    for result, finding in sorted(selected, key=lambda item: (item[0].product_id, item[1].reason_key or "")):
        lines.append(
            f"| {result.product_id} | {finding.position or '—'} | `{finding.reason_key}` | {finding.message} |"
        )
    lines += [
        "",
        "## 제한",
        "",
        "- 1% 이하 성분은 순서를 달리 기재할 수 있으므로 직접 표기 역전은 뒤 성분이 1% 이상일 때만 관측합니다.",
        "- 식물수·무수 제형·색조 기능·구성품 경계 때문에 정상 제품도 신호가 날 수 있습니다.",
        "- 임계와 심각도는 사람 판정 전 변경하지 않으며 현재 모든 신규 신호는 info입니다.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data" / "제품카탈로그_입력.xlsx")
    parser.add_argument("--report", action="store_true", help="build/transcription_audit.md 생성")
    parser.add_argument("--report-path", type=Path, default=ROOT / "build" / "transcription_audit.md")
    parser.add_argument("--json-path", type=Path, default=ROOT / "build" / "transcription_audit.json")
    parser.add_argument("--with-snapshots", action="store_true", help="C7 스냅샷 3자 비교 실행")
    parser.add_argument("--order-report", action="store_true", help="build/order_plausibility.md 생성")
    parser.add_argument(
        "--order-report-path", type=Path, default=ROOT / "build" / "order_plausibility.md"
    )
    parser.add_argument(
        "--goldens", type=Path, default=ROOT / "tests" / "fixtures" / "transcription_goldens.json"
    )
    parser.add_argument(
        "--mutations", type=Path, default=ROOT / "tests" / "fixtures" / "transcription_mutations.json"
    )
    args = parser.parse_args(argv)

    rows = _catalog_rows(args.input)
    comparisons: dict[str, tuple[str, str | None]] = {}
    snapshot_coverage: dict[str, int] | None = None
    if args.with_snapshots:
        comparisons, snapshot_coverage = extract_snapshot_comparisons(rows)
    results = audit_catalog(rows, snapshot_values=comparisons)
    fixture_metrics = evaluate_fixture_suite(args.goldens, args.mutations)
    payload = {
        "generated_at": date.today().isoformat(),
        "rules_version": load_rules()["version"],
        "summary": summarize(results),
        "fixture_metrics": fixture_metrics,
        "snapshot_coverage": snapshot_coverage,
        "results": [asdict(result) for result in results],
    }
    args.json_path.parent.mkdir(parents=True, exist_ok=True)
    args.json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report:
        args.report_path.write_text(
            render_report(
                results,
                args.input,
                fixture_metrics=fixture_metrics,
                snapshot_coverage=snapshot_coverage,
            ),
            encoding="utf-8",
        )
    if args.order_report:
        args.order_report_path.write_text(
            render_order_plausibility_report(results, args.input),
            encoding="utf-8",
        )
    print(json.dumps(payload["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
