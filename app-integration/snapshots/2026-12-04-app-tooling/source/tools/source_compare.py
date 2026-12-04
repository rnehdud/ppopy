"""운영자가 저장한 판매처·공식 PDF를 로컬에서 비교하는 검토 큐 생성기.

네트워크 요청이나 자사몰 크롤링을 하지 않는다. 원장에 고정된 표본과 운영자 판정을
읽어 비교 결과를 병합하며, 어느 출처도 자동 채택하지 않는다. 입력 PDF나 원장이
없으면 기존 원장·리포트를 쓰지 않고 중단한다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from skin_engine import config_loader
from skin_engine.catalog_build import (
    BuildContext,
    Matcher,
    build_product,
    category_base_terms,
    enrich_regulatory_strength,
    normalize,
    read_rows,
    split_ingredients,
)
from skin_engine.regulatory_notice import (
    classify_regulatory_strength,
    extract_notice_section,
    read_pdf_text,
)
from skin_engine.transcription_audit import (
    audit_catalog,
    load_external_lexicon,
    load_rules,
    order_plausibility_signals,
)
from tools.extract_snapshot import clean, extract


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "data" / "제품카탈로그_입력.xlsx"
DEFAULT_OFFICIAL_DIR = ROOT / "data" / "snapshots" / "official"
DEFAULT_OUTPUT = ROOT / "build" / "source_discrepancy.md"
DEFAULT_SELECTION = ROOT / "docs" / "launch_evidence" / "ledger" / "source_pilot_selection.json"
DEFAULT_QUEUE = ROOT / "docs" / "launch_evidence" / "ledger" / "source_review_queue.json"
DEFAULT_MFDS_ENTRIES = ROOT / "data" / "mfds_ingredients.json"

_OFFICIAL_NAME = re.compile(r"^official[-_](?P<product>.+?)(?:_(?P<part>\d+))?\.pdf$", re.I)
_INGREDIENT_HEADER = re.compile(
    r"(?:전\s*성분(?:\s*보기)?|(?:기재|표시|기재[ㆍ·]?표시)[^\n]{0,80}모든\s*성분|모든\s*성분|(?m:^\s*성분\s*$))",
    re.I,
)
_INGREDIENT_STOP = re.compile(
    r"(?:사용\s*할\s*때의?\s*주의사항|「?\s*화장품법」?\s*에\s*따른\s*기능성|기능성\s*화장품|품질보증기준|소비자상담|"
    r"화장품제조업자|제조국|내용물의\s*용량|사용방법|성분\s*목록은)",
    re.I,
)
_PALETTE_TERMS = {
    "salicylic_acid": ("살리실릭애씨드", "살리실산"),
    "niacinamide": ("나이아신아마이드",),
    "aha": ("글라이콜릭애씨드", "글리콜산", "락틱애씨드", "락트산", "만델릭애씨드", "만델산"),
    "cica": ("병풀추출물", "마데카소사이드", "아시아티코사이드", "마데카식애씨드", "아시아틱애씨드"),
    "panthenol": ("판테놀",),
    "ceramide": ("세라마이드",),
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _comparison_tokens(raw: str) -> list[str]:
    """비교용 표기 정규화. marker와 괄호 병기는 표기 차이로만 다룬다."""
    tokens: list[str] = []
    for token in split_ingredients(raw):
        cleaned = re.sub(r"(?:\*|\+)+$", "", token.strip()).strip("\"'“”‘’")
        normalized = normalize(cleaned)
        if normalized:
            tokens.append(normalized)
    return tokens


def _text_membership_key(value: str) -> str:
    """PDF letter-spacing과 문장부호 차이를 흡수하는 포함 검사 전용 키."""

    normalized = unicodedata.normalize("NFC", value or "").casefold()
    return re.sub(r"[^0-9a-z가-힣]+", "", normalized)


def _canonical_index(path: Path = DEFAULT_MFDS_ENTRIES) -> dict[str, str]:
    """식약처 canonical·alias를 같은 key로 연결한다. 파일 부재 시 조용히 추정하지 않는다."""

    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    index: dict[str, str] = {}
    for entry in payload.get("entries", []):
        canonical = str(entry.get("canonical") or "").strip()
        if not canonical:
            continue
        for term in [canonical, *entry.get("aliases", [])]:
            key = normalize(str(term))
            if key:
                index.setdefault(key, canonical)
    return index


def classify_ingredient_difference(market_raw: str, official_raw: str) -> str:
    """완전 추출된 두 전성분을 보수적인 검토 유형으로 분류한다."""
    market = _comparison_tokens(market_raw)
    official = _comparison_tokens(official_raw)
    if market == official:
        if unicodedata.normalize("NFC", market_raw).strip() == unicodedata.normalize("NFC", official_raw).strip():
            return "exact_match"
        return "notation_difference"
    market_count, official_count = Counter(market), Counter(official)
    if market_count == official_count:
        return "order_difference"
    symmetric = sum((market_count - official_count).values()) + sum((official_count - market_count).values())
    denominator = max(len(market), len(official), 1)
    changed = set((market_count - official_count).elements()) | set((official_count - market_count).elements())
    top_changed = denominator >= 10 and bool(changed & (set(market[:5]) | set(official[:5])))
    if (symmetric <= 3 or symmetric / denominator <= 0.05) and not top_changed:
        return "minor_set_difference"
    intersection = sum((market_count & official_count).values())
    union = sum((market_count | official_count).values()) or 1
    if intersection / union >= 0.75:
        return "possible_version_difference"
    return "major_set_difference"


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{label} 원장이 없어 중단합니다: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{label} 원장을 읽을 수 없어 중단합니다: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} 원장은 JSON 객체여야 합니다: {path}")
    return value


def _load_pilot_selection(path: Path = DEFAULT_SELECTION) -> dict[str, Any]:
    value = _load_json_object(path, "파일럿 선택")
    if value.get("selection_status") != "fixed_before_official_pdf_results":
        raise ValueError("결과 전 고정 상태가 아닌 파일럿 원장은 사용할 수 없습니다.")
    if not isinstance(value.get("selected_product_ids"), list):
        raise ValueError("파일럿 선택 원장에 selected_product_ids가 없습니다.")
    return value


def discover_official_files(official_dir: Path = DEFAULT_OFFICIAL_DIR) -> dict[str, list[Path]]:
    """NFD/NFC와 official-/official_를 흡수하고 _1/_2/_3을 한 제품으로 묶는다."""
    if not official_dir.is_dir():
        raise FileNotFoundError(f"공식 PDF 디렉터리가 없습니다: {official_dir}")
    grouped: dict[str, list[tuple[int, Path]]] = {}
    for path in official_dir.iterdir():
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue
        match = _OFFICIAL_NAME.match(unicodedata.normalize("NFC", path.name))
        if not match:
            continue
        product_id = match.group("product")
        part = int(match.group("part") or 0)
        grouped.setdefault(product_id, []).append((part, path))
    return {product_id: [path for _, path in sorted(parts)] for product_id, parts in grouped.items()}


def _compact_text(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", value or ""))


def _candidate_blocks(text: str) -> list[tuple[str, bool]]:
    """전성분 표제 주변의 후보 블록과 끝 표제 확인 여부를 반환한다."""
    blocks: list[tuple[str, bool]] = []
    for header in _INGREDIENT_HEADER.finditer(text):
        start = header.end()
        stop = _INGREDIENT_STOP.search(text, start)
        end = stop.start() if stop and stop.start() - start <= 12000 else min(len(text), start + 12000)
        raw = clean(text[start:end])
        if raw.count(",") >= 2:
            blocks.append((raw, bool(stop and stop.start() == end)))
    return blocks


def _extract_official_ingredients(paths: list[Path], text: str, market_raw: str) -> dict[str, Any]:
    """공식 PDF 증거를 완전 목록·제한적 포함·부분·이미지형으로 분리한다.

    페이지 본문에서 판매처 토큰을 모두 찾았다는 사실은 공식 목록의 역방향 포함이나 순서를
    증명하지 않는다. 따라서 그 경로는 ``complete``로 승격하지 않고 순위 추정에도 쓰지 않는다.
    """

    market_tokens = _comparison_tokens(market_raw)
    compact_market = _compact_text(market_raw)
    compact_official = _compact_text(text)
    if compact_market and compact_market in compact_official:
        return {
            "status": "complete",
            "method": "exact_market_sequence_in_official_text_layer",
            "evidence_grade": "exact_sequence_match",
            "order_verified": True,
            "set_equality_verified": True,
            "market_tokens_found_count": len(market_tokens),
            "market_tokens_total": len(market_tokens),
            "token_coverage_ratio": 1.0,
            "raw": market_raw,
            "reason": None,
        }

    normalized_market = _text_membership_key(market_raw)
    normalized_official = _text_membership_key(text)
    if normalized_market and normalized_market in normalized_official:
        return {
            "status": "complete",
            "method": "normalized_market_sequence_in_official_text_layer",
            "evidence_grade": "exact_sequence_match",
            "order_verified": True,
            "set_equality_verified": True,
            "market_tokens_found_count": len(market_tokens),
            "market_tokens_total": len(market_tokens),
            "token_coverage_ratio": 1.0,
            "raw": market_raw,
            "reason": "공백·문장부호만 정규화한 연속 순서열 일치",
        }

    # 기존 고시형 파서는 공식 페이지에도 동일한 표 구조가 있을 때만 보조 경로로 쓴다.
    if len(paths) == 1:
        try:
            parsed = extract(paths[0]).get("full_ingredients") or ""
        except Exception:
            parsed = ""
        if parsed:
            tokens = _comparison_tokens(parsed)
            overlap = sum((Counter(tokens) & Counter(market_tokens)).values()) / max(len(market_tokens), 1)
            if overlap >= 0.6:
                return {
                    "status": "complete",
                    "method": "structured_notice_parser",
                    "evidence_grade": "complete_official_sequence",
                    "order_verified": True,
                    "set_equality_verified": None,
                    "market_tokens_found_count": sum((Counter(tokens) & Counter(market_tokens)).values()),
                    "market_tokens_total": len(market_tokens),
                    "token_coverage_ratio": round(overlap, 4),
                    "raw": parsed,
                    "reason": None,
                }

    candidates: list[tuple[float, str, bool]] = []
    market_counter = Counter(market_tokens)
    for block, ended in _candidate_blocks(text):
        tokens = _comparison_tokens(block)
        if not tokens:
            continue
        overlap = sum((Counter(tokens) & market_counter).values()) / max(len(market_tokens), 1)
        implausible = sum(1 for token in tokens if len(token) > 80)
        completeness = 1.0 if ended else 0.0
        score = overlap + completeness * 0.1 - implausible * 0.05
        candidates.append((score, block, ended))
    if candidates:
        score, block, ended = max(candidates, key=lambda item: item[0])
        tokens = _comparison_tokens(block)
        overlap = sum((Counter(tokens) & market_counter).values()) / max(len(market_tokens), 1)
        plausible_count = 0.5 <= len(tokens) / max(len(market_tokens), 1) <= 1.5
        if ended and overlap >= 0.75 and plausible_count and all(len(token) <= 80 for token in tokens):
            return {
                "status": "complete",
                "method": "bounded_ingredient_section",
                "evidence_grade": "complete_official_sequence",
                "order_verified": True,
                "set_equality_verified": None,
                "market_tokens_found_count": sum((Counter(tokens) & market_counter).values()),
                "market_tokens_total": len(market_tokens),
                "token_coverage_ratio": round(overlap, 4),
                "raw": block,
                "reason": None,
            }

    body_key = _text_membership_key(text)
    found = [token for token in market_tokens if _text_membership_key(token) in body_key]
    missing = [token for token in market_tokens if _text_membership_key(token) not in body_key]
    duplicate_tokens = sorted(token for token, count in Counter(market_tokens).items() if count > 1)
    total = len(market_tokens)
    coverage = len(found) / max(total, 1)
    common = {
        "raw": None,
        "market_tokens_found_count": len(found),
        "market_tokens_total": total,
        "token_coverage_ratio": round(coverage, 4),
        "text_layer_missing_market_tokens": missing,
        "market_duplicate_tokens": duplicate_tokens,
        "order_verified": False,
        "set_equality_verified": False,
    }
    if total and coverage == 1.0 and not duplicate_tokens:
        return {
            **common,
            "status": "limited",
            "method": "page_body_token_membership",
            "evidence_grade": "all_market_tokens_found_order_unverified",
            "reason": (
                "판매처 토큰은 공식 페이지 본문에서 모두 찾았지만 공식 목록의 추가 토큰·경계·순서는 "
                "입증하지 못함"
            ),
        }
    if found:
        return {
            **common,
            "status": "partial",
            "method": "partial_page_body_token_membership",
            "evidence_grade": "partial_text_layer",
            "reason": (
                f"텍스트 레이어에서 판매처 토큰 {len(found)}/{total}개만 확인. 미발견은 실제 부재가 아니라 "
                "PDF 글자 겹침·결손일 수 있음"
            ),
        }
    return {
        **common,
        "status": "image_only",
        "method": "text_layer_unavailable_or_no_complete_section",
        "evidence_grade": "image_only",
        "reason": "공식 PDF에서 완전한 전성분 텍스트 블록을 찾지 못함. 이미지형 원문은 사람 확인/OCR 검토 필요",
    }


def _palette_differences(market_raw: str, official_raw: str) -> list[str]:
    market = set(_comparison_tokens(market_raw))
    official = set(_comparison_tokens(official_raw))
    changed = market ^ official
    affected = []
    for key, aliases in _PALETTE_TERMS.items():
        normalized_aliases = tuple(normalize(alias) for alias in aliases)
        if any(any(alias in token for alias in normalized_aliases) for token in changed):
            affected.append(key)
    return affected


def _token_dictionary_checks(
    market_only: Iterable[str],
    official_only: Iterable[str],
    *,
    lexicon: set[str],
    canonical_index: dict[str, str],
) -> dict[str, Any]:
    def describe(token: str) -> dict[str, Any]:
        return {
            "token": token,
            "registered": token in lexicon,
            "canonical": canonical_index.get(token),
        }

    market = [describe(token) for token in market_only]
    official = [describe(token) for token in official_only]
    equivalent: list[dict[str, str]] = []
    for left in market:
        for right in official:
            if left["canonical"] and left["canonical"] == right["canonical"]:
                equivalent.append(
                    {
                        "market_token": left["token"],
                        "official_token": right["token"],
                        "canonical": left["canonical"],
                    }
                )
    return {
        "market_only": market,
        "official_only": official,
        "canonical_equivalent_pairs": equivalent,
        "dictionary_miss_count": sum(not item["registered"] for item in [*market, *official]),
    }


def _catalog_context() -> BuildContext:
    schema = config_loader.load("product_catalog_schema")
    palette = config_loader.ingredient_palette()
    aliases = config_loader.load("ingredient_aliases")
    regulatory = config_loader.load("regulatory_limits")
    surfactants = config_loader.load("surfactant_classes")
    bases = schema["grading_rules"]["formulation_base_exclusions"]["common"]
    category_bases = category_base_terms(schema, regulatory, surfactants)
    return BuildContext(
        schema,
        palette,
        aliases,
        Matcher(aliases, bases, category_bases),
        preservative_anchors=regulatory["anchors"]["preservative"],
        claims=config_loader.load("label_claims"),
        avoidance=config_loader.load("avoidance_rules"),
        surfactants=surfactants,
        regulatory_notice=config_loader.load("regulatory_notice_rules"),
    )


def _decision_projection(row: dict[str, Any], ingredient_raw: str) -> dict[str, dict[str, Any]] | None:
    """현재 catalog_build가 매칭에 내보내는 필드만 읽기 전용으로 투영한다."""

    context = _catalog_context()
    candidate = dict(row)
    candidate["full_ingredients"] = ingredient_raw
    product = build_product(candidate, 0, context)
    if product is None:
        return None
    enrich_regulatory_strength([product], context)
    fields = ("present", "level", "matching_level", "confidence", "below_anchor")
    return {
        item["ingredient_key"]: {field: item.get(field) for field in fields}
        for item in product["product_ingredients"]
    }


def _decision_impact(row: dict[str, Any], market_raw: str, official_raw: str) -> dict[str, Any]:
    market = _decision_projection(row, market_raw)
    official = _decision_projection(row, official_raw)
    if market is None or official is None:
        return {
            "value": "judgment_pending",
            "changed_palette_keys": [],
            "reason": "catalog_build 투영 실패로 정책 판단이 필요함",
        }
    material_fields = ("present", "level", "matching_level")
    advisory_fields = ("confidence", "below_anchor")
    material: list[str] = []
    advisory: list[str] = []
    for key in sorted(set(market) | set(official)):
        before, after = market.get(key, {}), official.get(key, {})
        if any(before.get(field) != after.get(field) for field in material_fields):
            material.append(key)
        elif any(before.get(field) != after.get(field) for field in advisory_fields):
            advisory.append(key)
    if material:
        value = "material"
        reason = "현재 catalog_build의 presence/level/matching_level이 달라짐"
    elif advisory:
        value = "possible"
        reason = "현재 catalog_build의 confidence/below_anchor만 달라짐"
    else:
        value = "none"
        reason = "현재 6성분 매칭 투영과 제품 비의존 safety_gate 입력이 동일함"
    return {
        "value": value,
        "changed_palette_keys": material,
        "advisory_changed_palette_keys": advisory,
        "reason": reason,
        "scope_note": "향후 P2-A04 E2E·회피 규칙 KPI는 포함하지 않은 현재 catalog_build 수준 판정",
    }


def _qa_assessment(
    difference_type: str,
    affected: list[str],
    *,
    audit_codes: list[str],
    dictionary_miss_count: int,
    decision: dict[str, Any] | None,
) -> dict[str, Any]:
    if difference_type == "own_extraction_error":
        return {
            "detected": "yes",
            "code": "C7/first_ingredient_audit",
            "observed_preflight_codes": audit_codes,
            "needed_check": "owner_correct_catalog_from_saved_market_snapshot",
            "decision_impact": (decision or {}).get("value", "judgment_pending"),
            "decision_impact_reason": (decision or {}).get("reason"),
        }
    if difference_type == "source_order_plausibility_conflict":
        return {
            "detected": "partial",
            "code": "C5/order_plausibility",
            "observed_preflight_codes": audit_codes,
            "needed_check": "owner_decide_current_source_and_rank_evidence_policy",
            "decision_impact": (decision or {}).get("value", "judgment_pending"),
            "decision_impact_reason": (decision or {}).get("reason"),
        }
    if difference_type in {"exact_match", "notation_difference", "order_difference"}:
        return {
            "detected": "not_applicable",
            "code": "not_applicable",
            "observed_preflight_codes": audit_codes,
            "needed_check": "completed_cross_source_comparison",
            "decision_impact": "none",
        }
    if difference_type == "order_unverified":
        return {
            "detected": "no",
            "code": "not_applicable",
            "observed_preflight_codes": audit_codes,
            "needed_check": "complete_official_ingredient_sequence_or_targeted_human_order_review",
            "decision_impact": "unresolved_pending",
        }
    if difference_type in {"partial_text_layer", "image_only"}:
        return {
            "detected": "no",
            "code": "not_applicable",
            "observed_preflight_codes": audit_codes,
            "needed_check": (
                "human_visual_review_full_list"
                if difference_type == "image_only"
                else "human_visual_review_missing_text_layer_regions"
            ),
            "decision_impact": "unresolved_pending",
        }
    detected = "partial" if dictionary_miss_count else "no"
    return {
        "detected": detected,
        "code": "C1" if dictionary_miss_count else "not_applicable",
        "observed_preflight_codes": audit_codes,
        "needed_check": "cross_source_token_multiset_and_order_diff",
        "decision_impact": (decision or {}).get("value", "judgment_pending"),
        "decision_impact_reason": (decision or {}).get("reason"),
        "palette_keys_affected_by_raw_diff": affected,
    }


def _aha_review(text: str, category: str, source_label: str) -> dict[str, Any]:
    normalized = unicodedata.normalize("NFC", text)
    compact = _compact_text(normalized)
    aliases = [alias for alias in _PALETTE_TERMS["aha"] if _compact_text(alias) in compact]
    concentration_mentions: list[str] = []
    for alias in aliases:
        pattern = re.compile(
            rf"{re.escape(alias)}.{{0,35}}?(\d[\d,]*(?:\.\d+)?)\s*(ppm|ppb|%)|"
            rf"(\d[\d,]*(?:\.\d+)?)\s*(ppm|ppb|%).{{0,35}}?{re.escape(alias)}",
            re.I | re.S,
        )
        match = pattern.search(normalized)
        if match:
            concentration_mentions.append(re.sub(r"\s+", " ", match.group(0)).strip())
    ph_mentions = [re.sub(r"\s+", " ", match).strip() for match in re.findall(r"(?i)p\s*h\s*[:=]?\s*\d+(?:\.\d+)?(?:\s*[~-]\s*\d+(?:\.\d+)?)?", normalized)]
    rules = config_loader.load("regulatory_notice_rules")
    notice, complete = extract_notice_section(normalized, rules)
    regulatory = classify_regulatory_strength(
        notice,
        is_aha=bool(aliases),
        category=category,
        source=source_label,
        rules=rules,
        section_complete=complete,
        aha_pct=None,
    )
    return {
        "ingredient_names_found": aliases,
        "concentration_mentions": concentration_mentions,
        "exfoliation_text_found": "각질" in normalized or "exfol" in normalized.lower(),
        "ph_mentions": ph_mentions,
        "high_strength_phrase_found": bool(regulatory and regulatory.get("flag") == "high_strength"),
        "regulatory_notice": regulatory,
        "interpretation_note": (
            "고농도 문구의 부재는 완전한 필수 주의문구 섹션과 적용 조건이 확인된 경우에만 "
            "pH≥3.5·AHA≤10%의 경계 근거가 된다. 그 외에는 unknown이다."
        ),
    }


def compare_saved_sources(
    *,
    input_path: Path = DEFAULT_INPUT,
    official_dir: Path = DEFAULT_OFFICIAL_DIR,
    selection_path: Path = DEFAULT_SELECTION,
    queue_path: Path = DEFAULT_QUEUE,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """모든 입력을 먼저 검증하고 비교한다. 이 함수는 파일을 쓰지 않는다."""
    selection = _load_pilot_selection(selection_path)
    queue = _load_json_object(queue_path, "출처 검토")
    official_files = discover_official_files(official_dir)
    targeted = [item["product_id"] for item in queue.get("targeted_aha_reviews", [])]
    targets = list(dict.fromkeys([*selection["selected_product_ids"], *targeted]))
    missing = [product_id for product_id in targets if product_id not in official_files]
    if missing:
        raise FileNotFoundError(f"공식 PDF가 없는 대상이 있어 아무 파일도 쓰지 않습니다: {missing}")

    row_list = read_rows(input_path)
    rows = {row.get("product_id"): row for row in row_list}
    missing_rows = [product_id for product_id in targets if product_id not in rows]
    if missing_rows:
        raise ValueError(f"카탈로그 행이 없는 대상이 있어 중단합니다: {missing_rows}")

    audit_by_product = {result.product_id: result for result in audit_catalog(row_list)}
    external = load_external_lexicon(load_rules())
    lexicon = external[0] if external else set()
    canonical_index = _canonical_index()

    comparisons: list[dict[str, Any]] = []
    for product_id in targets:
        row = rows[product_id]
        paths = official_files[product_id]
        if not all(path.is_file() for path in paths):
            raise FileNotFoundError(f"공식 PDF 묶음이 완전하지 않습니다: {product_id}")
        text = "\n".join(read_pdf_text(path) for path in paths)
        catalog_raw = row.get("full_ingredients") or ""
        market_snapshot = ROOT / "data" / "snapshots" / str(row.get("source_snapshot") or "")
        market_source_raw = catalog_raw
        market_reextract_error: str | None = None
        if market_snapshot.is_file():
            try:
                market_source_raw = extract(market_snapshot).get("full_ingredients") or catalog_raw
            except Exception as exc:
                market_reextract_error = f"{type(exc).__name__}: {exc}"
        catalog_vs_market_source = classify_ingredient_difference(catalog_raw, market_source_raw)
        extraction = _extract_official_ingredients(paths, text, market_source_raw)
        official_raw = extraction.get("raw") or ""
        source_difference_type: str | None = None
        order_comparison: dict[str, Any] | None = None
        if extraction["status"] == "complete" and official_raw:
            source_difference_type = classify_ingredient_difference(market_source_raw, official_raw)
            difference_type = source_difference_type
            if extraction.get("evidence_grade") == "complete_official_sequence":
                extraction["set_equality_verified"] = source_difference_type in {
                    "exact_match",
                    "notation_difference",
                    "order_difference",
                }
            market_signals = order_plausibility_signals(row, split_ingredients(market_source_raw), load_rules())
            official_signals = order_plausibility_signals(row, split_ingredients(official_raw), load_rules())
            order_comparison = {
                "market_signals": market_signals,
                "official_signals": official_signals,
                "interpretation": (
                    "신호 차이는 어느 출처가 현행인지 확정하지 않는다. 버전·전사·순서 재배열 가능성을 사람이 판정한다."
                ),
            }
            source_keys = {item["reason_key"] for item in market_signals}
            official_keys = {item["reason_key"] for item in official_signals}
            strong_order_keys = {
                "order_plausibility_water_late",
                "order_plausibility_colorant_early",
                "order_plausibility_declared_pct_inversion",
            }
            if catalog_vs_market_source not in {"exact_match", "notation_difference"} and source_difference_type in {
                "exact_match",
                "notation_difference",
            }:
                difference_type = "own_extraction_error"
            elif (
                source_difference_type in {"possible_version_difference", "major_set_difference", "order_difference"}
                and bool(source_keys & strong_order_keys)
                and not bool(official_keys & strong_order_keys)
            ):
                difference_type = "source_order_plausibility_conflict"
        elif extraction.get("evidence_grade") == "all_market_tokens_found_order_unverified":
            difference_type = "order_unverified"
        else:
            difference_type = extraction.get("evidence_grade", "image_only")
        affected = _palette_differences(catalog_raw, official_raw) if official_raw else []
        source_affected = _palette_differences(market_source_raw, official_raw) if official_raw else []
        catalog_tokens = _comparison_tokens(catalog_raw)
        market_tokens = _comparison_tokens(market_source_raw)
        official_tokens = _comparison_tokens(official_raw)
        market_only = list((Counter(market_tokens) - Counter(official_tokens)).elements()) if official_raw else []
        official_only = list((Counter(official_tokens) - Counter(market_tokens)).elements()) if official_raw else []
        dictionary_checks = _token_dictionary_checks(
            market_only,
            official_only,
            lexicon=lexicon,
            canonical_index=canonical_index,
        )
        decision = (
            _decision_impact(row, catalog_raw, official_raw)
            if official_raw and difference_type not in {"exact_match", "notation_difference", "order_difference"}
            else None
        )
        if decision and difference_type == "source_order_plausibility_conflict":
            decision["scope_note"] = (
                decision.get("scope_note", "")
                + " · 현재 영향 없음은 판매처 순서의 타당성을 뜻하지 않으며, 순위 근거 정책은 P1-H02 대기"
            ).strip(" ·")
        audit_result = audit_by_product.get(product_id)
        audit_codes = sorted({finding.code for finding in audit_result.findings}) if audit_result else []
        qa = _qa_assessment(
            difference_type,
            affected,
            audit_codes=audit_codes,
            dictionary_miss_count=dictionary_checks["dictionary_miss_count"],
            decision=decision,
        )
        item: dict[str, Any] = {
            "product_id": product_id,
            "review_scope": "pilot_source_comparison" if product_id in selection["selected_product_ids"] else "aha_role",
            "status": (
                "unresolved"
                if difference_type in {"partial_text_layer", "image_only"}
                else "limited_review"
                if difference_type == "order_unverified"
                else "review"
            ),
            "difference_type": difference_type,
            "source_difference_type": source_difference_type,
            "catalog_vs_market_source": catalog_vs_market_source,
            "market_reextract_error": market_reextract_error,
            "market_snapshot": _display_path(market_snapshot),
            "market_snapshot_sha256": _sha256(market_snapshot) if market_snapshot.is_file() else None,
            "official_snapshots": [_display_path(path) for path in paths],
            "official_snapshot_sha256": [_sha256(path) for path in paths],
            "official_extraction": {key: value for key, value in extraction.items() if key != "raw"},
            "catalog_ingredient_count": len(catalog_tokens),
            "market_ingredient_count": len(market_tokens),
            "official_ingredient_count": len(official_tokens) if official_raw else None,
            "market_only_tokens": sorted(market_only)[:30],
            "official_only_tokens": sorted(official_only)[:30],
            "text_layer_missing_market_tokens": extraction.get("text_layer_missing_market_tokens", []),
            "dictionary_checks": dictionary_checks,
            "palette_keys_affected": affected,
            "source_palette_keys_affected": source_affected,
            "order_plausibility_comparison": order_comparison,
            "automatic_qa": qa,
            "decision_projection": decision,
            "owner_decision": None,
            "compared_on": date.today().isoformat(),
        }
        if product_id in targeted:
            item["aha_review"] = _aha_review(text, str(row.get("category") or ""), ",".join(item["official_snapshots"]))
        comparisons.append(item)
    return comparisons, selection, queue


def _pilot_summary(selection: dict[str, Any], comparisons: list[dict[str, Any]]) -> dict[str, Any]:
    selected = set(selection.get("selected_product_ids", []))
    pilot = [item for item in comparisons if item.get("product_id") in selected]

    def effective_difference_type(item: dict[str, Any]) -> str | None:
        # 이미지형/부분 텍스트 PDF라는 기계 추출 사실은 그대로 보존하되,
        # 운영자가 원문을 직접 끝까지 대조한 경우에는 그 사람 판정으로 파일럿 분모를 닫는다.
        # owner_decision만 있고 판정 유형이 없으면 의미를 추정하지 않고 원래 상태를 유지한다.
        owner_type = item.get("owner_resolved_difference_type")
        if item.get("owner_decision") is not None and owner_type:
            return str(owner_type)
        return item.get("difference_type")

    unresolved_types = {"partial_text_layer", "image_only"}
    unresolved = [item["product_id"] for item in pilot if effective_difference_type(item) in unresolved_types]
    limited = [item["product_id"] for item in pilot if effective_difference_type(item) == "order_unverified"]
    comparable = [
        item
        for item in pilot
        if effective_difference_type(item) not in {*unresolved_types, "order_unverified"}
    ]
    source_equivalent = [
        item
        for item in comparable
        if item.get("source_difference_type") in {"exact_match", "notation_difference"}
        or (
            item.get("source_difference_type") is None
            and effective_difference_type(item) in {"exact_match", "notation_difference"}
        )
    ]
    differences = [item for item in comparable if item not in source_equivalent]
    if unresolved:
        next_scope = "hold_additional_sampling_until_unresolved_pilot_items_are_closed"
        rationale = (
            "부분 텍스트·이미지형 원문 중 사람 판정까지 끝나지 않은 항목이 있어 "
            "0~1/2/3+ 불일치 규칙의 분모가 완성되지 않았다. "
            "추가 표본을 뽑지 말고 결손 구간을 사람이 확인한다. 본문 토큰 전수 발견도 공식 목록의 "
            "추가 토큰·순서를 입증하지 않으므로 완전 비교 분모와 분리한다."
        )
    elif len(differences) <= 1:
        next_scope = "reduce_to_risk_based_sampling"
        rationale = "완성된 10건에서 불일치가 0~1건이다."
    elif len(differences) == 2:
        next_scope = "add_random_10_after_new_pre_result_freeze"
        rationale = "완성된 10건에서 불일치가 2건이다. 새 표본도 결과 보기 전에 별도 원장으로 고정한다."
    else:
        next_scope = "recommend_full_verification"
        rationale = "완성된 10건에서 불일치가 3건 이상이다."
    return {
        "pilot_count": len(pilot),
        "comparable_count": len(comparable),
        "limited_comparable_count": len(limited),
        "limited_comparable_product_ids": limited,
        "exact_match_count": sum(effective_difference_type(item) == "exact_match" for item in comparable),
        "source_equivalent_count": len(source_equivalent),
        "own_extraction_error_count": sum(
            effective_difference_type(item) == "own_extraction_error" for item in comparable
        ),
        "difference_count": len(differences),
        "unresolved_count": len(unresolved),
        "unresolved_product_ids": unresolved,
        "evidence_grade_counts": dict(Counter(
            item.get("official_extraction", {}).get("evidence_grade", "unknown") for item in pilot
        )),
        "next_sampling_scope": next_scope,
        "rationale": rationale,
    }


def _merge_comparisons(
    queue: dict[str, Any],
    comparisons: Iterable[dict[str, Any]],
    selection: dict[str, Any],
) -> dict[str, Any]:
    merged = json.loads(json.dumps(queue, ensure_ascii=False))
    existing = merged.setdefault("comparisons", [])
    if not isinstance(existing, list):
        raise ValueError("출처 검토 원장의 comparisons는 배열이어야 합니다.")
    by_key = {
        (item.get("product_id"), item.get("review_scope")): index
        for index, item in enumerate(existing)
        if isinstance(item, dict)
    }
    for item in comparisons:
        key = (item.get("product_id"), item.get("review_scope"))
        if key in by_key:
            old = existing[by_key[key]]
            owner_fields = {name: value for name, value in old.items() if name.startswith("owner_") and value is not None}
            existing[by_key[key]] = {**item, **owner_fields}
        else:
            by_key[key] = len(existing)
            existing.append(item)
    merged["pilot_summary"] = _pilot_summary(selection, existing)
    merged["updated_on"] = date.today().isoformat()
    return merged


def _pilot_target_section(selection: dict[str, Any]) -> list[str]:
    lines = [
        "## 파일럿 대상 (결과 전 고정)",
        "",
        f"- 후보 목록 SHA-256: `{selection.get('candidate_list_sha256')}`",
        f"- 고정 seed: `{selection.get('seed')}`",
        "- 재추첨 금지: 이 목록은 공식 PDF 결과를 보기 전에 고정했다.",
        "",
    ]
    for index, product_id in enumerate(selection.get("selected_product_ids", []), start=1):
        lines.append(f"{index}. `{product_id}`")
    lines.append("")
    return lines


def render_report(
    comparisons: Iterable[dict[str, Any]] = (),
    selection: dict[str, Any] | None = None,
    queue: dict[str, Any] | None = None,
) -> str:
    """구조화 원장에서 사람이 읽는 파생 리포트를 렌더링한다."""
    if selection is None:
        selection = _load_pilot_selection()
    if queue is None:
        queue = _load_json_object(DEFAULT_QUEUE, "출처 검토")
    items = list(comparisons) or list(queue.get("comparisons", []))
    lines = [
        "# 2차 출처 전성분 불일치 리포트",
        "",
        "> 파생물 · 정본은 `docs/launch_evidence/ledger/source_review_queue.json`입니다. 어느 출처도 자동 채택하지 않으며 자사몰을 자동 크롤링하지 않습니다.",
        "",
        "## 운영자 선행 판정",
        "",
    ]
    for case in queue.get("operator_cases", []):
        lines += [
            f"### {case.get('product_id')} · `{case.get('status')}`",
            "",
            f"- 유형: `{case.get('difference_type')}`",
            f"- 관측: {case.get('observation')}",
            f"- 운영자 판정: `{case.get('owner_decision') or '대기'}`",
            f"- 다음: {case.get('next_action', '추가 행동 없음')}",
            "",
        ]
    lines.extend(_pilot_target_section(selection))
    summary = queue.get("pilot_summary")
    if summary:
        lines += [
            "## 파일럿 판독과 다음 범위",
            "",
            f"- 10건 중 비교 가능 `{summary.get('comparable_count')}`건: exact `{summary.get('exact_match_count')}`건, 불일치 `{summary.get('difference_count')}`건",
            f"- 제한 비교 `{summary.get('limited_comparable_count', 0)}`건: `{', '.join(summary.get('limited_comparable_product_ids', [])) or '없음'}` — 판매처 토큰 전수 발견만으로 공식 목록 집합·순서를 확정하지 않음",
            f"- 미해결 `{summary.get('unresolved_count')}`건: `{', '.join(summary.get('unresolved_product_ids', [])) or '없음'}`",
            f"- 다음 범위: `{summary.get('next_sampling_scope')}`",
            f"- 근거: {summary.get('rationale')}",
            "",
        ]
    lines += ["## 공식 PDF 비교 결과", ""]
    if not items:
        lines += ["비교 결과가 아직 없습니다. 입력 없이 이 리포트를 재생성하지 않습니다.", ""]
    for item in items:
        qa = item.get("automatic_qa", {})
        extraction = item.get("official_extraction", {})
        dictionary = item.get("dictionary_checks", {})
        decision = item.get("decision_projection") or {}
        lines += [
            f"### {item.get('product_id')} · `{item.get('difference_type')}`",
            "",
            f"- 상태: `{item.get('status')}` / 범위: `{item.get('review_scope')}`",
            f"- 판매처/공식 성분 수: `{item.get('market_ingredient_count')}` / `{item.get('official_ingredient_count')}`",
            f"- 공식 추출: `{extraction.get('evidence_grade', 'legacy_unknown')}` / `{extraction.get('method')}` — {extraction.get('reason') or '완전성 기준 통과'}",
            f"- 본문 토큰 포함: `{extraction.get('market_tokens_found_count', '—')}/{extraction.get('market_tokens_total', '—')}` / 순서 확인 `{extraction.get('order_verified', False)}` / 집합 동일 확인 `{extraction.get('set_equality_verified', False)}`",
            f"- 판매처만: `{', '.join(item.get('market_only_tokens', [])) or '없음/미산출'}`",
            f"- 공식만: `{', '.join(item.get('official_only_tokens', [])) or '없음/미산출'}`",
            f"- 텍스트 레이어 미발견(실제 부재 확정 아님): `{', '.join(item.get('text_layer_missing_market_tokens', [])) or '없음'}`",
            f"- 사전 미등록 차이 토큰: `{dictionary.get('dictionary_miss_count', 0)}` / canonical 동일쌍: `{len(dictionary.get('canonical_equivalent_pairs', []))}`",
            f"- 기존 QA 포착: `{qa.get('detected')}` / 코드: `{qa.get('code')}`",
            f"- 당시 preflight 관측 코드: `{', '.join(qa.get('observed_preflight_codes', [])) or '없음'}`",
            f"- 필요한 검사: `{qa.get('needed_check')}`",
            f"- 추천·안전 영향: `{qa.get('decision_impact')}` / 현재 투영 변화: `{', '.join(decision.get('changed_palette_keys', [])) or '없음/미산출'}` / 근거: {decision.get('reason') or qa.get('decision_impact_reason') or '원문 확인 대기'}",
            "- 최종 채택: `대기` — 운영자 원문 확인 전 자동 반영 금지",
            "",
        ]
        aha = item.get("aha_review")
        if aha:
            regulatory = aha.get("regulatory_notice") or {}
            lines += [
                "#### AHA 확인",
                "",
                f"- 성분명: `{', '.join(aha.get('ingredient_names_found', [])) or '텍스트에서 미확인'}`",
                f"- 농도 표기: `{'; '.join(aha.get('concentration_mentions', [])) or '미확인'}`",
                f"- 각질 관련 텍스트: `{aha.get('exfoliation_text_found')}` / pH: `{'; '.join(aha.get('ph_mentions', [])) or '미확인'}`",
                f"- 고농도 문구: `{aha.get('high_strength_phrase_found')}` / 규제강도: `{regulatory.get('flag', 'unknown')}`",
                f"- 해석: {aha.get('interpretation_note')}",
                "",
            ]
    lines += [
        "## 분류 규칙",
        "",
        "완전 목록은 `exact_match` · `notation_difference` · `order_difference` · `minor_set_difference` · `major_set_difference` · `possible_version_difference`로 비교한다. 제한 증거는 `order_unverified` · `partial_text_layer` · `image_only`로 분리한다. `all_market_tokens_found_order_unverified`는 판매처 토큰이 공식 페이지 본문에 모두 있었다는 뜻일 뿐 공식 목록의 집합 동일이나 순서를 뜻하지 않는다.",
        "",
    ]
    return "\n".join(lines)


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def generate(
    *,
    output_path: Path = DEFAULT_OUTPUT,
    comparisons: Iterable[dict[str, Any]],
    selection: dict[str, Any],
    queue: dict[str, Any],
    queue_path: Path = DEFAULT_QUEUE,
) -> Path:
    items = list(comparisons)
    if not items:
        raise ValueError("비교 입력이 0건이어서 원장과 리포트를 쓰지 않습니다.")
    merged = _merge_comparisons(queue, items, selection)
    report = render_report(selection=selection, queue=merged)
    _write_json_atomic(queue_path, merged)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--official-dir", type=Path, default=DEFAULT_OFFICIAL_DIR)
    parser.add_argument("--selection", type=Path, default=DEFAULT_SELECTION)
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    comparisons, selection, queue = compare_saved_sources(
        input_path=args.input,
        official_dir=args.official_dir,
        selection_path=args.selection,
        queue_path=args.queue,
    )
    result = generate(
        output_path=args.output,
        comparisons=comparisons,
        selection=selection,
        queue=queue,
        queue_path=args.queue,
    )
    print(f"Wrote {result} · {len(comparisons)} products compared; owner decisions remain pending")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
