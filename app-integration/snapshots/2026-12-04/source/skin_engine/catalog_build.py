"""WP0.5 카탈로그 빌드 — data/products.csv → 정규화 카탈로그 + 역인덱스.

설계 전제 (ROADMAP.md WP0.5):
- 손입력 정본은 CSV 하나뿐이고, 이 스크립트의 산출물은 전부 재생성 가능한 파생물이다.
- 전성분 원문(ingredients_raw)을 통째로 보존하므로, 팔레트가 확장되거나 등급 규칙이
  바뀌어도 제품을 재조사하지 않고 재빌드만 하면 된다.
- 역인덱스는 WP2.3 조회용 캐시일 뿐 진단 레이어(WP2.1)의 대체물이 아니다(원칙 9).

임계값·목록은 전부 config JSON에 있고 여기에 하드코딩하지 않는다.

사용법:
    python -m skin_engine.catalog_build
    python -m skin_engine.catalog_build --input data/products.sample.csv --outdir build/sample
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from . import config_loader
from .catalog_verification import catalog_verified, automation_verified
from .regulatory_notice import (
    classify_regulatory_strength,
    extract_notice_section,
    read_pdf_text as read_notice_pdf_text,
    resolve_snapshot_path,
)

ROOT = Path(__file__).resolve().parent.parent
PALETTE_KEYS_ORDER = ["salicylic_acid", "niacinamide", "aha", "cica", "panthenol", "ceramide"]

_PAREN = re.compile(r"[（(\[][^）)\]]*[）)\]]")
_STRIP = re.compile(r"[\s\-·・,]")
_INGREDIENT_MARKER_SUFFIX = re.compile(r"(?P<base>.*?)(?P<marker>(?:\*|\+)+)$")
_NAMED_PAREN_CONCENTRATION = re.compile(
    r"[（(]\s*(?P<inner>[^()（）]*[A-Za-z가-힣])\s*"
    r"(?P<value>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>ppm|ppb|%)\s*[）)]",
    re.I,
)


# ---------------------------------------------------------------- 정규화/매칭

def normalize(name: str) -> str:
    """표기 변형을 흡수한 비교용 키."""
    s = _PAREN.sub("", name or "")
    # 원문 각주 marker(*, +, **, *+)는 성분명 자체가 아니다. marker는 원문 토큰과
    # 별도 필드에 보존하되, 사전·팔레트 대조에서는 제외한다. 그래야 빌리프처럼
    # `유칼립투스잎추출물*+`가 존재하지 않는 성분으로 C1에 걸리지 않는다.
    s = _INGREDIENT_MARKER_SUFFIX.sub(r"\g<base>", s)
    s = _STRIP.sub("", s)
    return s.strip().lower()


def separate_ingredient_marker(token: str) -> tuple[str, str | None]:
    """원문 토큰의 끝 marker를 성분명과 분리하되 원문을 버리지 않는다."""
    raw = (token or "").strip()
    match = _INGREDIENT_MARKER_SUFFIX.match(raw)
    if not match:
        return raw, None
    return match.group("base").strip(), match.group("marker")


class Matcher:
    """전성분 표기 → 팔레트 키. 규칙은 ingredient_aliases.json이 소유한다.

    제형 베이스 제외는 카테고리별로 다르다(결정 ⑮): 공통 목록 + 카테고리 추가 목록.
    클렌저는 계면활성제를, 선크림은 자외선차단성분을 추가로 제외한다 —
    해당 성분군이 함량 상위를 구조적으로 점유해 활성 성분을 아래로 밀기 때문.
    """

    def __init__(self, aliases: dict, common_bases: list[str],
                 category_bases: dict[str, set[str]] | None = None):
        self.exact: dict[str, str] = {}
        self.contains: list[tuple[str, str]] = []
        for key, spec in aliases["aliases"].items():
            for a in spec.get("exact", []):
                self.exact[normalize(a)] = key
            for c in spec.get("contains", []):
                self.contains.append((normalize(c), key))
        self.common_bases = {normalize(b) for b in common_bases}
        self.category_bases = category_bases or {}

    def palette_key(self, name: str) -> str | None:
        n = normalize(name)
        if n in self.exact:
            return self.exact[n]
        for frag, key in self.contains:
            if frag and frag in n:
                return key
        return None

    def is_base(self, name: str, category: str = "") -> bool:
        n = normalize(name)
        if n in self.common_bases:
            return True
        extra = self.category_bases.get(category)
        if not extra:
            return False
        # 카테고리 추가 목록은 부분 일치를 허용한다(계면활성제·필터는 표기 변형이 많음)
        return any(frag and frag in n for frag in extra)


def category_base_terms(schema: dict, regulatory: dict, surfactants: dict) -> dict[str, set[str]]:
    """카테고리별 추가 제외 성분 용어를 config에서 수집한다(결정 ⑮)."""
    out: dict[str, set[str]] = {}

    # 클렌저 — 계면활성제 전체
    terms: set[str] = set()
    for spec in surfactants.get("classes", {}).values():
        det = spec.get("detection")
        if isinstance(det, dict):
            for v in list(det.get("exact", [])) + list(det.get("contains", [])):
                terms.add(normalize(v))
    soap = surfactants.get("soap_base_determination", {})
    for item in soap.get("fatty_acids", []) + soap.get("alkali", []):
        terms.add(normalize(item["name"]))
    for item in soap.get("explicit_soap_salts", {}).get("items", []):
        terms.add(normalize(item))
    out["cleanser"] = {t for t in terms if t}

    # 선크림 — 자외선차단성분 27종
    uv = regulatory.get("functional_ingredients", {}).get("자외선차단", {}).get("ingredients", [])
    out["sunscreen"] = {normalize(i["name"]) for i in uv if i.get("name")}
    return out


# ---------------------------------------------------------------- 입력 파싱

@dataclass
class Issue:
    row: int
    product_id: str
    level: str  # error | warning | info
    message: str


@dataclass
class BuildContext:
    schema: dict
    palette: dict
    aliases: dict
    matcher: Matcher
    preservative_anchors: dict = field(default_factory=dict)
    claims: dict = field(default_factory=dict)
    avoidance: dict = field(default_factory=dict)
    surfactants: dict = field(default_factory=dict)
    regulatory_notice: dict = field(default_factory=dict)
    source_policy: dict = field(default_factory=dict)
    aha_role_overrides: dict = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    def err(self, row, pid, msg):
        self.issues.append(Issue(row, pid, "error", msg))

    def warn(self, row, pid, msg):
        self.issues.append(Issue(row, pid, "warning", msg))

    def info(self, row, pid, msg):
        self.issues.append(Issue(row, pid, "info", msg))


def parse_kv_list(raw: str) -> dict[str, str]:
    """'a=1;b=2' → {'a': '1', 'b': '2'}. 빈 값은 {}."""
    out = {}
    for part in (raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            out[part] = ""
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def source_provenance_fields(row: dict, normalized_names: list[str], policy: dict) -> dict:
    """기존 source URL을 비파괴적으로 분류한다.

    법률 적합성을 계산하는 함수가 아니다. config의 보수 상태를 catalog 파생물에
    노출해, legacy 출처가 검증 제품처럼 보이는 것을 막기 위한 provenance adapter다.
    """
    url = (row.get("source_url") or "").strip()
    domain = (urlparse(url).hostname or "").lower()
    selected = policy.get("default_policy", {})
    explicit_type = (row.get("ingredient_source_type") or "").strip()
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
    else:
        for rule in policy.get("source_rules", []):
            domains = {str(item).lower() for item in rule.get("match_domains", [])}
            if domain and domain in domains:
                selected = rule
                break
    normalized_hash = hashlib.sha256("\x1f".join(normalized_names).encode("utf-8")).hexdigest()

    # 정본 XLSX의 명시 상태는 운영자 승인 원장이 적용된 결과다. URL 도메인 규칙은
    # 신규·미분류 행의 보수적 기본값이고, 이미 승인된 패키지 관측을 다시
    # owner_verification_required/internal_review_only로 강등하면 승인 결과와 파생물의
    # 상태가 달라진다. 따라서 명시값을 우선하되 빈 값만 정책 기본값으로 채운다.
    explicit_status = {
        key: (row.get(key) or "").strip() or None
        for key in ("ingredient_status", "legal_source_status", "operational_use_status")
    }
    return {
        "ingredient_version_id": (row.get("ingredient_version_id") or "").strip() or None,
        "ingredient_version_observed_at": (row.get("ingredient_version_observed_at") or row.get("source_obtained_at") or row.get("collected_at") or "").strip() or None,
        "ingredient_version_valid_from": (row.get("ingredient_version_valid_from") or "").strip() or None,
        "ingredient_version_valid_to": (row.get("ingredient_version_valid_to") or "").strip() or None,
        "ingredient_source_type": selected.get("ingredient_source_type"),
        "ingredient_source_name": (row.get("ingredient_source_name") or "").strip() or None,
        "source_access_method": (row.get("source_access_method") or "").strip() or "manual_browser",
        "source_obtained_at": (row.get("source_obtained_at") or row.get("collected_at") or "").strip() or None,
        "source_verified_at": (row.get("source_verified_at") or row.get("verified_at") or "").strip() or None,
        "source_verified_by": (row.get("source_verified_by") or "").strip() or None,
        "source_confidence": (row.get("source_confidence") or "").strip() or None,
        "ingredient_status": explicit_status["ingredient_status"] or selected.get("ingredient_status"),
        "legal_source_status": explicit_status["legal_source_status"] or selected.get("legal_source_status"),
        "operational_use_status": explicit_status["operational_use_status"] or selected.get("operational_use_status"),
        "normalized_ingredient_hash": (
            (row.get("normalized_ingredient_hash") or "").strip() or normalized_hash
        ),
    }


def parse_json_cell(value: str, field_name: str, expected_type: type, default):
    """XLSX의 provenance JSON 셀을 fail-closed로 읽는다.

    빈 셀만 기본값으로 허용한다. 손상된 JSON을 빈 배열/객체로 조용히 바꾸면 원문·출처
    이력이 사라진 채 빌드가 성공하므로, 파싱 또는 타입 오류는 즉시 중단한다.
    """

    raw = (value or "").strip()
    if not raw:
        return default
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} JSON 파싱 실패: {exc}") from exc
    if not isinstance(parsed, expected_type):
        raise ValueError(
            f"{field_name} 타입 오류: {expected_type.__name__} 필요, {type(parsed).__name__} 수신"
        )
    return parsed


def parse_pct(value: str) -> tuple[float | None, str]:
    """'5.0%:active' → (5.0, 'active'). 기준 미표기는 unknown."""
    basis = "unknown"
    if ":" in value:
        value, basis = value.split(":", 1)
        basis = basis.strip() or "unknown"
    value = value.strip().rstrip("%").strip()
    try:
        return float(value), basis
    except ValueError:
        return None, basis


def split_ingredients(raw: str) -> list[str]:
    """전성분 원문 → 성분 리스트.

    쉼표로 나누되 두 가지 예외를 지킨다:
    - 괄호 안 쉼표는 구분자가 아니다.
    - 숫자 사이 쉼표도 구분자가 아니다. '1,2-헥산다이올', '1,3-부틸렌글라이콜'처럼
      성분명 자체에 쉼표가 들어가는 경우가 흔하다(이걸 놓치면 성분이 둘로 쪼개진다).
    """
    s = raw or ""
    items, buf, depth = [], [], 0
    for i, ch in enumerate(s):
        if ch in "（([":
            depth += 1
        elif ch in "）)]":
            depth = max(0, depth - 1)
        if ch in ",，" and depth == 0:
            prev = s[i - 1] if i > 0 else ""
            nxt = s[i + 1] if i + 1 < len(s) else ""
            if prev.isdigit() and nxt.isdigit():  # 1,2-헥산다이올
                buf.append(ch)
                continue
            items.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        items.append("".join(buf).strip())
    return [i for i in items if i]


def to_bool(v: str, default: bool = False) -> bool:
    s = (v or "").strip().lower()
    if s in ("true", "1", "y", "yes", "예", "o"):
        return True
    if s in ("false", "0", "n", "no", "아니오", "x"):
        return False
    return default



# ---------------------------------------------------------------- 병기 함량 (ppm/ppb)

_PPM = re.compile(r"[（(]\s*([\d,]+(?:\.\d+)?)\s*(ppm|ppb|%)\s*[）)]", re.I)


def named_parenthetical_concentration(name: str) -> dict | None:
    """`암모늄락테이트(락틱애씨드 12%)`처럼 이름이 포함된 병기를 검출한다.

    관계가 염-산 환산인지 원료-활성분 함유인지는 자동 판정하지 않는다. 따라서 값은
    `pct_value` 경로로 넘기지 않고 검토 메타데이터로만 보존한다.
    """
    match = _NAMED_PAREN_CONCENTRATION.search(name or "")
    if not match:
        return None
    outer = re.split(r"[（(]", name or "", maxsplit=1)[0].strip()
    return {
        "raw": match.group(0),
        "outer_ingredient": outer,
        "inner_ingredient": match.group("inner").strip(),
        "value": float(match.group("value").replace(",", "")),
        "unit": match.group("unit").lower(),
        "relation": "undetermined",
        "review_status": "review",
    }


def declared_from_ingredient_name(name: str) -> tuple[float | None, str | None]:
    """`소듐하이알루로네이트(1,000ppm)` → (0.1, 'label_ppm')

    ⭐ 2026-08-03 신설. 전성분 표시는 함량을 요구하지 않지만, **일부 제조사가 괄호로
    ppm/ppb 를 병기**한다(웰라쥬·이즈앤트리·브링그린·아누아 등 실측). 이건 제조사가
    스스로 밝힌 수치이므로 `manufacturer_declared` 급 증거다 — 순위 추정보다 훨씬 낫다.

    ⚠️ 단위 함정: 1 ppm = 0.0001%, 1 ppb = 0.0000001%. 썸바이미 세럼의 `3,150 ppb` 는
    0.000315% 로, 제품명이 'AHA'를 내세워도 실질 배합량은 무의미한 수준이다.
    이 변환을 안 하면 ppb 제품을 고농도로 오인한다.
    """
    m = _PPM.search(name or "")
    if not m:
        return None, None
    val = float(m.group(1).replace(",", ""))
    unit = m.group(2).lower()
    if unit == "ppm":
        return val / 10_000, "label_ppm"
    if unit == "ppb":
        return val / 10_000_000, "label_ppb"
    return val, "label_pct"


def detect_aha_subtype(names: list[str], aliases: dict) -> str | None:
    """전성분에서 AHA 종류를 읽는다. 여러 개면 **팔레트 우선순위 상위 하나**.

    `aha_subtype` 은 지금까지 손입력이었는데, 성분명에 그대로 적혀 있어 자동으로 잡힌다.
    """
    order = aliases.get("aha_subtypes_order") or ["glycolic", "lactic", "mandelic", "malic", "tartaric"]
    table = {"glycolic": ["글라이콜릭애씨드", "글리콜릭애씨드"],
             "lactic": ["락틱애씨드", "젖산", "암모늄락테이트"],
             "mandelic": ["만델릭애씨드"],
             "malic": ["말릭애씨드"],
             "tartaric": ["타타릭애씨드", "타르타릭애씨드"]}
    norm = [normalize(n) for n in names]
    found = [k for k in order
             if any(any(normalize(t) in n for t in table.get(k, [])) for n in norm)]
    return "+".join(found) if found else None


# ---------------------------------------------------------------- 등급 판정

def _applicable_anchor_limit(
    item: dict,
    *,
    category: str = "",
    product_usage: str | None = None,
) -> float | None:
    """원문 조건을 축약하지 않고 현재 제품에 적용되는 한도를 선택한다."""

    limit = item.get("limit_by_category", {}).get(category, item.get("limit_pct"))
    for condition in item.get("conditional_limits", []):
        when = condition.get("when") or {}
        if when.get("category") not in (None, category):
            continue
        if when.get("product_usage") not in (None, product_usage):
            continue
        limit = condition.get("limit_pct", limit)
    return float(limit) if limit is not None else None


def anchor_scan(
    names: list[str],
    anchors_cfg: dict,
    category: str = "",
    *,
    product_usage: str | None = None,
) -> tuple[int | None, str | None, float | None, str | None]:
    """가장 앞선 tier1 앵커를 찾고, 없으면 tier2로 폴백.

    반환: (원문 순위, 앵커명, 한도%, 사용한 tier)
    """
    norm = [normalize(n) for n in names]
    for tier in ("tier1", "tier2"):
        best = None
        for item in anchors_cfg.get(tier, {}).get("items", []):
            # 앵커 별칭은 팔레트 성분 별칭과 성격이 다르므로 각 규제 항목에 붙인다.
            # 반환명은 canonical `name`으로 고정해 감사 로그가 표기 변형에 흔들리지 않는다.
            targets = {
                normalize(candidate)
                for candidate in [item["name"], *item.get("aliases", [])]
                if normalize(candidate)
            }
            for idx, n in enumerate(norm):
                if any(n == target or target in n for target in targets):
                    if best is None or idx < best[0]:
                        # 같은 앵커라도 제품 유형별 법정 한도가 다를 수 있다. 원문 한도를
                        # 버킷으로 내리지 않고 해당 제품에 실제 적용되는 값을 쓴다.
                        limit = _applicable_anchor_limit(
                            item,
                            category=category,
                            product_usage=product_usage,
                        )
                        # limit_filter_pct는 신규 원료군 확장 검토 기준이다. 승인된 성분의
                        # 조건부 원문 한도(예: rinse-off 2.5%)를 런타임에서 자르지 않는다.
                        if limit is None:
                            break
                        best = (idx, item["name"], limit)
                    break
        if best:
            return best[0] + 1, best[1], best[2], tier
    return None, None, None, None


def level_from_pct(
    key: str,
    pct: float,
    thresholds: dict,
    role_thresholds: dict | None = None,
    aha_subtype: str | None = None,
) -> str | None:
    if key == "aha" and role_thresholds:
        role = role_thresholds.get("aha") or {}
        # 산별 임계는 근거가 채워진 경우에만 default를 대체한다. 현재 P1-H02
        # 결정은 구조만 열고 모두 null로 두었으므로 기존 2.0 결과가 그대로다.
        minimum = role.get("default", role.get("min_pct_for_active_role"))
        by_acid = role.get("by_acid") or {}
        for subtype in (aha_subtype or "").split("+"):
            acid_specific = by_acid.get(f"{subtype}_acid")
            if acid_specific is not None:
                minimum = acid_specific
                break
        if minimum is not None:
            return "high" if pct >= float(minimum) else "low"
    t = thresholds.get(key) or {}
    hi, mid = t.get("high"), t.get("mid")
    if hi is None or mid is None:
        return None  # 경계 미정 → 순위 추정으로 폴백
    if pct >= hi:
        return "high"
    if pct >= mid:
        return "mid"
    return "low"


def level_from_rank(relative_rank: float, below_anchor: bool, rules: dict) -> str:
    hi = rules["high"].get("max_relative_rank", 0.25)
    md = rules["mid"].get("max_relative_rank", 0.55)
    if below_anchor:
        return "low"
    if relative_rank <= hi:
        return "high"
    if relative_rank <= md:
        return "mid"
    return "low"


_ORDER = ["low", "mid", "high"]
_CONFIDENCE_ORDER = ["low", "mid", "high"]


def downgrade(level: str) -> str:
    i = _ORDER.index(level)
    return _ORDER[max(0, i - 1)]


def downgrade_confidence(confidence: str) -> str:
    """직접 표기 농도가 설정한 유의미 하한보다 낮을 때만 한 단계 낮춘다."""
    i = _CONFIDENCE_ORDER.index(confidence)
    return _CONFIDENCE_ORDER[max(0, i - 1)]


def aha_irritation_flag(
    *,
    activity_status: str | None,
    ph_value: float | None,
    regulatory_strength: dict | None,
    ph_policy: dict,
    regulatory_notice: dict,
) -> str:
    """AHA의 pH 근거 부족과 저pH 위험을 같은 conservative 축에 보존한다.

    `bounded`는 pH의 하한만 안다는 뜻이지 정확한 pH를 안다는 뜻이 아니다. 따라서
    unknown만 비교하면 기존 conservative 레코드를 standard로 바꾸는 회귀가 생긴다.
    저pH 경계값은 AHA 주의사항 고시 config를 단일 정본으로 사용한다.
    """
    conservative_statuses = set(
        ph_policy.get("irritation_conservative_activity_statuses", ["unknown", "bounded"])
    )
    high_flag = ph_policy.get("regulatory_high_strength_flag", "high_strength")
    low_ph_cutoff = float(
        regulatory_notice["applicability"]["high_strength_ph_exclusive_upper"]
    )
    if activity_status in conservative_statuses:
        return "conservative"
    if ph_value is not None and ph_value < low_ph_cutoff:
        return "conservative"
    if regulatory_strength and regulatory_strength.get("flag") == high_flag:
        return "conservative"
    return "standard"


def collapse_aha_role_level(level: str | None) -> str | None:
    """순위 추정의 mid/high를 '활성 역할 가능' high 한 단계로 합친다."""
    if level in ("mid", "high"):
        return "high"
    return level


def grading_mode(palette: dict, key: str) -> str:
    """성분별 등급 방식.

    ``graded_if_concentration_else_presence``는 농도 근거가 있는 레코드만 등급을
    유지한다. 순수 ``presence``와 구분해야 미공개 살리실산을 임의 농도 등급이나
    효능 채택 후보로 승격하지 않는다.
    """
    return (palette["ingredients"].get(key) or {}).get("catalog_grading_mode", "graded")


def consumer_concentration_projection(
    *,
    ingredient_key: str,
    mode: str,
    evidence_tier: str | None,
    pct_value: float | None,
    pct_basis: str | None,
    level: str | None,
    matching_level: str | None,
    schema: dict,
) -> dict:
    """Project catalog evidence into the fail-closed consumer boundary.

    Rank and anchor estimates remain in the catalog for audit and Track B work,
    but they never become a known consumer strength. A declared raw-material or
    complex amount is also preserved without treating it as an active amount.
    """

    policy = schema["consumer_concentration_projection"]
    knowledge_status = policy["knowledge_status_by_evidence_tier"].get(
        evidence_tier or "", "unknown"
    )
    direct_basis = pct_basis in policy["consumer_comparable_bases"]
    has_direct_amount = (
        pct_value is not None
        and knowledge_status in policy["known_knowledge_statuses"]
    )

    if mode == "presence":
        consumer_level = "present"
        consumer_matching_level = "present"
        strength_status = "not_required_for_presence"
    elif has_direct_amount and direct_basis and level in _ORDER:
        consumer_level = level
        consumer_matching_level = (
            matching_level if matching_level in _ORDER else level
        )
        strength_status = "known_strength"
    else:
        consumer_level = None
        consumer_matching_level = "unknown_strength"
        strength_status = "unknown_strength"

    return {
        "concentration_knowledge_status": knowledge_status,
        "consumer_strength_status": strength_status,
        "consumer_level": consumer_level,
        "consumer_matching_level": consumer_matching_level,
        "consumer_concentration_basis": pct_basis,
    }


# ---------------------------------------------------------------- 제품 처리

# ------------------------------------------------- 표시 클레임 · 가격 · 제형 (2026-08-03)

def parse_claims(raw: str, category: str, ctx: BuildContext,
                 rownum: int, pid: str) -> tuple[list[str], list[str]]:
    """`저자극테스트;논코메도제닉` → (인식된 키 목록, 미인식 원문 목록).

    미인식 값은 버리지 않고 그대로 돌려준다. 나중에 label_claims.json에 키를 추가하면
    **재수집 없이 재빌드만으로 살아나야** 하기 때문(전성분 원문 보존과 같은 원칙).
    """
    specs = ctx.claims.get("claims", {})
    lookup = {}
    for key, spec in specs.items():
        lookup[normalize(key)] = key
        for a in spec.get("aliases", []):
            lookup[normalize(a)] = key

    known, unknown = [], []
    for part in (raw or "").replace(",", ";").split(";"):
        part = part.strip()
        if not part:
            continue
        key = lookup.get(normalize(part))
        if not key:
            unknown.append(part)
            continue
        if key in known:
            continue
        known.append(key)
        applies = specs[key].get("applies_to")
        if applies and category not in applies:
            ctx.warn(rownum, pid, f"클레임 '{part}'({key})는 {applies} 카테고리용인데 "
                                  f"'{category}'에 입력되어 있습니다 — 확인 필요")
    if unknown:
        ctx.warn(rownum, pid, f"인식하지 못한 표시 클레임: {', '.join(unknown)} — "
                              f"원문은 보존했습니다. label_claims.json에 키를 추가하면 재빌드로 반영됩니다")
    return known, unknown


def claim_evidence_records(claims: list[str], ctx: BuildContext) -> list[dict]:
    """Keep label claims tied to their stated product and endpoint scope."""

    specs = ctx.claims.get("claims", {})
    return [
        {
            "claim_key": key,
            "evidence_scope": specs[key].get(
                "evidence_scope", "exact_product_declared"
            ),
            "test_type": specs[key].get("test_type", "not_applicable"),
            "endpoint_status": specs[key].get(
                "endpoint_status", "not_applicable"
            ),
            "verification_status": "manufacturer_declared_unverified",
            "finished_product_evidence": (
                specs[key].get("evidence_scope") == "exact_product_study"
            ),
        }
        for key in claims
    ]


def _hits(names: list[str], spec: dict) -> list[str]:
    """cross_checks 한 항목의 매칭 성분명을 돌려준다. must_not_match가 우선한다."""
    exclude = [normalize(x) for x in spec.get("must_not_match", [])]
    exact = {normalize(x) for x in spec.get("exact", [])}
    frags = [normalize(x) for x in spec.get("contains", [])]
    out = []
    for nm in names:
        n = normalize(nm)
        if any(e and e in n for e in exclude):
            continue  # 세틸알코올을 에탄올로 오인하는 류를 여기서 막는다
        if n in exact or any(f and f in n for f in frags):
            out.append(nm)
    return out


def claim_cross_checks(claims: list[str], names: list[str], ctx: BuildContext,
                       rownum: int, pid: str) -> list[dict]:
    """표시 클레임 ↔ 전성분 모순 검출.

    클레임을 랭킹에 쓰지 않기로 했어도 이 검사는 남긴다 — 손입력 오류를 잡아주고,
    드물게 제조사 표기 오류도 잡힌다.
    """
    cc = ctx.claims.get("cross_checks", {})
    specs = ctx.claims.get("claims", {})
    found = []
    for key in claims:
        target = specs.get(key, {}).get("cross_check")
        if not target or target not in cc:
            continue
        spec = cc[target]
        if spec.get("source") == "avoidance_rules.comedogenic.ingredients":
            risk = spec.get("risk_filter", "high")
            terms = []
            for item in ctx.avoidance.get("comedogenic", {}).get("ingredients", []):
                if item.get("risk") == risk:
                    terms += [item["name"]] + list(item.get("aliases", []))
            spec = {"exact": terms}
        hit = _hits(names, spec)
        if hit:
            found.append({"claim": key, "conflicting_ingredients": hit})
            ctx.warn(rownum, pid, f"⚠️ 표기 모순 — '{specs[key]['label_ko']}' 표기인데 "
                                  f"전성분에 {', '.join(hit[:4])} 이(가) 있습니다. [본인] 확인 필요")
    return found


def claim_tension_checks(claims: list[str], names: list[str], ctx: BuildContext,
                         rownum: int, pid: str) -> list[dict]:
    """표시 클레임과 처방 사이의 약한 긴장 신호를 정보로만 기록한다.

    직접 모순인 ``claim_conflicts``와 분리한다. 완제품 시험 결과는 개별 성분만으로
    반박할 수 없으므로 배제·랭킹·안전 게이트에는 연결하지 않는다.
    """
    cfg = ctx.claims.get("irritant_tension_checks", {})
    target_claims = [key for key in claims if key in cfg.get("claim_keys", [])]
    if not target_claims:
        return []

    detected: list[dict] = []
    cross_checks = ctx.claims.get("cross_checks", {})
    for signal in cfg.get("signals", []):
        kind = signal.get("type")
        hit: list[str] = []
        if kind == "ethanol_top_rank":
            max_rank = int(signal["max_rank"])
            hit = _hits(names[:max_rank], cross_checks.get("alcohol_ingredients", {}))
        elif kind == "sulfate_surfactant_top_rank":
            max_rank = int(signal["max_rank"])
            spec = (
                ctx.surfactants.get("classes", {})
                .get("sulfate_anionic", {})
                .get("detection", {})
            )
            hit = _hits(names[:max_rank], spec if isinstance(spec, dict) else {})
        elif kind == "essential_oil_count":
            hit = _hits(names, signal.get("detection", {}))
            if len(hit) < int(signal["min"]):
                hit = []
        if hit:
            detected.append({"signal": kind, "ingredients": hit})

    if not detected:
        return []

    record = {"claims": target_claims, "signals": detected, "severity": "info"}
    labels = [ctx.claims.get("claims", {}).get(key, {}).get("label_ko", key) for key in target_claims]
    ctx.info(
        rownum,
        pid,
        "표시-처방 긴장 신호 — "
        f"{', '.join(labels)} 표기와 {', '.join(item['signal'] for item in detected)}가 함께 있습니다. "
        "완제품 시험을 부정하거나 제품을 배제하는 근거가 아니며 owner 확인용 정보입니다.",
    )
    return [record]


def parse_volume(raw: str) -> tuple[float | None, float | None, list[float]]:
    """`100+60` → (총량 160, 본품 100, [100.0, 60.0]).

    국내 스킨케어는 본품+리필 구성(100+60, 50+25, 30+30)이 표준 판매 형태다. 구성을
    그대로 적게 하고 **총량과 본품 용량을 둘 다 보존**한다 — 나중에 "리필 제외 기준으로
    다시 계산"하고 싶어져도 재수집이 필요 없도록(전성분 원문 보존과 같은 원칙).
    """
    s = (raw or "").strip().replace(",", "").replace("ml", "").replace("g", "")
    if not s:
        return None, None, []
    parts = []
    for chunk in s.split("+"):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            parts.append(float(chunk))
        except ValueError:
            return None, None, []
    if not parts:
        return None, None, []
    return sum(parts), parts[0], parts


def derive_price_tier(row: dict, category: str, schema: dict, ctx: BuildContext,
                      rownum: int, pid: str) -> tuple[str | None, str, float | None, dict]:
    """(price_tier, 산출 근거, 원/ml, 용량 정보). 손입력이 있으면 손입력이 이긴다."""
    manual = (row.get("price_tier") or "").strip() or None

    def num(col):
        v = (row.get(col) or "").strip().replace(",", "").replace("원", "")
        if not v:
            return None
        try:
            return float(v)
        except ValueError:
            ctx.warn(rownum, pid, f"{col} '{row.get(col)}' 를 숫자로 읽지 못했습니다")
            return None

    total, primary, parts = parse_volume(row.get("volume_ml", ""))
    if (row.get("volume_ml") or "").strip() and total is None:
        ctx.warn(rownum, pid, f"volume_ml '{row.get('volume_ml')}' 를 읽지 못했습니다 "
                              f"(숫자 또는 `100+60` 형태)")
    vol_info = {"volume_ml": total, "volume_ml_primary": primary,
                "volume_components": parts if len(parts) > 1 else []}

    ptd_basis = (schema.get("price_tier_derivation", {}).get("collection_rule", {})
                 .get("price_per_ml_basis", {}).get("value", "total"))
    vol = primary if ptd_basis == "primary" else total

    price = num("price_krw")
    per_ml = round(price / vol, 2) if vol and price and vol > 0 else None

    derived = None
    ptd = schema.get("price_tier_derivation", {})
    if per_ml is not None:
        t = ptd.get("thresholds", {}).get(category)
        if t:
            derived = "low" if per_ml <= t["low_max"] else ("mid" if per_ml <= t["mid_max"] else "high")
            # 경계에 붙어 있으면 가격이 조금만 움직여도 tier가 뒤집힌다 → [본인] 판단 신호.
            # ⚠️ 만능은 아니다. 할인율이 커서 정가와 실판매가가 다른 tier에 있는 경우는
            #    정가를 저장하지 않으므로 감지할 수 없다.
            bw = ptd.get("collection_rule", {}).get("boundary_warning", {})
            if bw.get("enabled"):
                m = bw.get("margin_ratio", 0.2)
                for label, edge in (("low/mid", t["low_max"]), ("mid/high", t["mid_max"])):
                    if edge and abs(per_ml - edge) / edge <= m:
                        ctx.warn(rownum, pid, f"price_tier: {per_ml}원/ml 가 {label} 경계({edge})에서 "
                                              f"{abs(per_ml-edge)/edge*100:.0f}% 안쪽입니다 — "
                                              f"세일가/정가에 따라 등급이 뒤집힐 수 있으니 [본인] 확인 권장")
                        break
        else:
            ctx.warn(rownum, pid, f"price_tier 자동 산출 경계가 '{category}'에 정의되어 있지 않습니다")

    if manual and derived and manual != derived:
        ctx.warn(rownum, pid, f"price_tier: 손입력({manual})과 단가 기준 산출({derived}, {per_ml}원/ml)이 "
                              f"다릅니다 — 손입력을 사용합니다")
    if manual:
        return manual, "manual", per_ml, vol_info
    return derived, ("derived" if derived else "unknown"), per_ml, vol_info


def check_form(form: str, category: str, reported: dict, schema: dict,
               ctx: BuildContext, rownum: int, pid: str) -> None:
    """제형 유효성 + 기능성 살리실릭애씨드 제형 제약(별표 4) 경고."""
    values = schema["collections"]["products"]["form"]["values"]
    if form and form not in values:
        ctx.warn(rownum, pid, f"form '{form}' 이 허용값 {values} 에 없습니다")
        return
    fc = schema.get("functional_form_constraint", {})
    allowed = fc.get("allowed_forms", [])
    if category == "cleanser" and "salicylic_acid" in reported and form and form not in allowed:
        ctx.warn(rownum, pid, f"⚠️ 살리실릭애씨드 기능성 보고인데 제형이 '{form}' 입니다. "
                              f"[별표 4]는 인체세정용 {'·'.join(allowed)}에 한해 인정합니다 — "
                              f"제형 표기 또는 기능성 표기를 [본인] 확인해 주세요")


def build_product(row: dict, rownum: int, ctx: BuildContext) -> dict | None:
    pid = (row.get("product_id") or "").strip()
    if not pid:
        ctx.err(rownum, "", "product_id 누락 — 행을 건너뜁니다")
        return None

    grading = ctx.schema["grading_rules"]
    cats = ctx.schema["collections"]["products"]["category"]["values"]

    category = (row.get("category") or "").strip()
    if category not in cats:
        ctx.err(rownum, pid, f"category '{category}' 가 허용값 {cats} 에 없습니다 — 행을 건너뜁니다")
        return None

    names = split_ingredients(row.get("full_ingredients", ""))
    if not names:
        ctx.err(rownum, pid, "full_ingredients 가 비어 있습니다 — 행을 건너뜁니다")
        return None

    # --- ingredients_raw: 전성분 전체 보존 (확장성의 핵심)
    raw_rows, eff_pos = [], 0
    for i, nm in enumerate(names, start=1):
        name_raw, marker_raw = separate_ingredient_marker(nm)
        paren_concentration = named_parenthetical_concentration(name_raw)
        is_base = ctx.matcher.is_base(name_raw, category)
        if not is_base:
            eff_pos += 1
        raw_rows.append({
            "position": i,
            "name_raw": name_raw,
            "marker_raw": marker_raw,
            "token_raw": nm,
            "name_normalized": normalize(name_raw),
            "is_formulation_base": is_base,
            "effective_position": None if is_base else eff_pos,
            "palette_key": ctx.matcher.palette_key(name_raw),
            "parenthetical_concentration": paren_concentration,
        })
        if paren_concentration:
            ctx.warn(
                rownum,
                pid,
                f"이름 포함 괄호 농도 검출('{paren_concentration['raw']}') — "
                "바깥 성분과의 관계를 자동 판정하지 않고 review로 남깁니다",
            )
    eff_count = eff_pos
    if eff_count == 0:
        ctx.err(rownum, pid, "제형 베이스를 제외하고 나면 성분이 없습니다 — 행을 건너뜁니다")
        return None

    # 전성분이 짧으면 relative_rank의 해상도가 급격히 나빠진다(5종이면 0.2 단위).
    min_eff = grading["rank_thresholds"].get("min_effective_count", 10)
    short_list = eff_count < min_eff
    if short_list:
        ctx.warn(rownum, pid, f"제형 베이스 제외 후 성분이 {eff_count}종뿐 — 순위 해상도가 낮아 등급 신뢰도를 낮춥니다")

    rinse_off_categories = set(
        ctx.regulatory_notice.get("complete_notice_requirements", {}).get(
            "rinse_off_categories", []
        )
    )
    product_usage = "rinse_off" if category in rinse_off_categories else "other"
    anchor_rank, anchor_name, anchor_limit, anchor_tier = anchor_scan(
        names,
        ctx.preservative_anchors or grading["anchors"],
        category,
        product_usage=product_usage,
    )
    if anchor_rank is None:
        ctx.warn(
            rownum,
            pid,
            "법정·보조 앵커를 찾지 못했습니다 — 잘림·표기 변형·대체 보존 시스템을 검토하고, "
            "순위 기반 등급 신뢰도는 low로 유지합니다",
        )
    elif anchor_tier == "tier2":
        ctx.warn(rownum, pid, f"tier2 앵커('{anchor_name}')만 발견 — 1% 경계가 확정적이지 않아 신뢰도를 낮춥니다")

    declared = {k: parse_pct(v) for k, v in parse_kv_list(row.get("declared_pct", "")).items()}
    reported = {k: parse_pct(v) for k, v in parse_kv_list(row.get("functional_report", "")).items()}
    overrides = parse_kv_list(row.get("owner_override", ""))

    for src, label in ((declared, "declared_pct"), (reported, "functional_report"), (overrides, "owner_override")):
        for k in src:
            if k not in ctx.palette["ingredients"]:
                ctx.err(rownum, pid, f"{label} 의 성분 키 '{k}' 를 팔레트에서 찾을 수 없습니다")

    ph = None
    ph_source = "unknown"
    for col, tag in (("ph_measured", "owner_measured"), ("ph_declared", "manufacturer")):
        v = (row.get(col) or "").strip()
        if v:
            try:
                ph, ph_source = float(v), tag
                break
            except ValueError:
                ctx.warn(rownum, pid, f"{col} '{v}' 를 숫자로 읽지 못했습니다")
    ph_override = grading.get("ph_rules", {}).get("source_overrides", {}).get(pid)
    if ph_override and ph is not None:
        expected = ph_override.get("expected_value")
        if expected is None or abs(float(expected) - ph) < 1e-9:
            ph_source = ph_override["source"]
        else:
            ctx.warn(
                rownum,
                pid,
                f"pH 출처 override 예상값({expected})과 현재 값({ph})이 달라 출처를 바꾸지 않았습니다",
            )

    # --- product_ingredients: 팔레트 성분별 최종 판정
    found: dict[str, dict] = {}
    for r in raw_rows:
        key = r["palette_key"]
        if key and key not in found:
            found[key] = r

    if "aha" in found:
        hits = {r["name_raw"] for r in raw_rows if r["palette_key"] == "aha"}
        if len(hits) > 1:
            ctx.warn(rownum, pid, f"AHA가 복수 검출({', '.join(sorted(hits))}) — 팔레트는 택1이므로 [본인] 확인 필요")
        # 복수 AHA 각각에 직접 병기 농도가 있으면 10% 고시가 합산인지 개별인지가
        # 실제 판정에 영향을 줄 수 있다. 현재 팔레트는 AHA를 하나로 압축하므로
        # 합산하지도, 한 성분에 귀속시키지도 않고 P1-H02의 규제 자문 트리거만 남긴다.
        direct_aha_pcts = [
            (r["name_raw"], *declared_from_ingredient_name(r["name_raw"]))
            for r in raw_rows
            if r["palette_key"] == "aha" and declared_from_ingredient_name(r["name_raw"])[0] is not None
        ]
        if len(direct_aha_pcts) >= 2:
            rendered = ", ".join(f"{name}={pct:g}%" for name, pct, _ in direct_aha_pcts)
            ctx.warn(
                rownum,
                pid,
                "복수 AHA에 각각 직접 병기 농도 검출(" + rendered + ") — "
                "AHA 10% 합산/개별 해석이 실제 판정에 영향을 줄 수 있으므로 P1-H02 #12 규제 자문 전 "
                "합산 판정·자동 역추론을 하지 않습니다",
            )

    ings = []
    for key in PALETTE_KEYS_ORDER:
        rec = {
            "ingredient_key": key, "present": key in found, "rank_position": None,
            "effective_rank": None, "relative_rank": None, "evidence_tier": None,
            "pct_value": None, "pct_basis": None, "pct_source": None,
            "below_anchor": None, "anchor_used": anchor_name, "anchor_limit_pct": anchor_limit,
            "level": None, "matching_level": None, "confidence": "low",
            "pct_below_meaningful_threshold": None,
            "pct_threshold_used": None,
            "pct_threshold_status": None,
            "catalog_grading_mode": grading_mode(ctx.palette, key),
            "activity": None, "irritation_flag": None, "owner_override": None,
            "aha_subtype": ((row.get("aha_subtype") or "").strip()
                            or detect_aha_subtype(names, ctx.aliases)) if key == "aha" else None,
        }
        if key not in found:
            ings.append(rec)
            continue

        r = found[key]
        rec["rank_position"] = r["position"]
        rec["effective_rank"] = r["effective_position"]
        if r["effective_position"] is not None:
            rec["relative_rank"] = round(r["effective_position"] / eff_count, 4)
        rec["below_anchor"] = bool(anchor_rank and r["position"] > anchor_rank)

        rank_level = None
        if rec["relative_rank"] is not None:
            rank_level = level_from_rank(rec["relative_rank"], rec["below_anchor"], grading["rank_thresholds"])
            if key == "aha":
                rank_level = collapse_aha_role_level(rank_level)

        conc = grading["concentration_thresholds"]
        role_thresholds = grading.get("role_threshold", {})
        level, tier, conf = None, "rank_estimated", "low"

        label_pct, label_src = declared_from_ingredient_name(r["name_raw"])

        if key in reported and reported[key][0] is not None:
            pct, basis = reported[key]
            rec.update(pct_value=pct, pct_basis="active", pct_source="functional_report")
            level, tier, conf = level_from_pct(
                key, pct, conc, role_thresholds, rec.get("aha_subtype")
            ) or rank_level, "functional_report", "high"
        elif label_pct is not None and key not in declared:
            # ⭐ 전성분에 제조사가 병기한 ppm/ppb. 순위 추정보다 강한 근거다.
            label_basis = "raw_material" if key == "cica" else "active"
            rec.update(pct_value=label_pct, pct_basis=label_basis, pct_source=label_src)
            level = level_from_pct(
                key, label_pct, conc, role_thresholds, rec.get("aha_subtype")
            ) if label_basis == "active" else None
            tier, conf = "manufacturer_declared", "mid"
            if level is None:
                level, tier, conf = rank_level, "rank_estimated", "low"
            elif level == "low" and label_pct < 0.01:
                ctx.warn(rownum, pid, f"{key}: 병기 함량 {label_pct:.6g}% — 표시용 극미량입니다 "
                                      f"(원문 '{r['name_raw'][:30]}')")
        elif key in declared and declared[key][0] is not None:
            pct, basis = declared[key]
            rec.update(pct_value=pct, pct_basis=basis, pct_source="manufacturer_declared")
            tier = "manufacturer_declared"
            if basis == "active":
                level = level_from_pct(
                    key, pct, conc, role_thresholds, rec.get("aha_subtype")
                )
                conf = "mid" if level else "low"
                if level is None:
                    level, tier = rank_level, "rank_estimated"
                    ctx.warn(rownum, pid, f"{key}: 농도({pct}%)는 있으나 등급 경계가 미정이라 순위 추정으로 폴백했습니다")
            else:
                level, conf = rank_level, "low"
                rec["level_evidence_tier"] = "rank_estimated"
                ctx.warn(rownum, pid, f"{key}: 표기 농도 기준이 '{basis}' 라 활성 기준으로 환산할 수 없습니다 — 표기 수치는 보존하고 등급은 순위 연구값으로만 유지")
            if level and rank_level and level != rank_level:
                ctx.warn(rownum, pid, f"{key}: 표기 농도 등급({level})과 순위 추정 등급({rank_level})이 어긋납니다 — [본인] 확인 필요")
        else:
            level = rank_level
            if anchor_tier == "tier1":
                hi = grading["rank_thresholds"]["high"].get("max_relative_rank", 0.25)
                md = grading["rank_thresholds"]["mid"].get("max_relative_rank", 0.55)
                margin = min(abs(rec["relative_rank"] - hi), abs(rec["relative_rank"] - md)) if rec["relative_rank"] is not None else 0
                conf = "high" if margin > 0.05 else "mid"
            elif anchor_tier == "tier2":
                conf = "low"

        # 순위 추정에 의존하는 판정만 짧은 전성분의 영향을 받는다(농도 확보분은 무관)
        if short_list and tier == "rank_estimated" and conf != "low":
            conf = "mid" if conf == "high" else "low"

        # 결정 ⑪ — presence 모드 성분은 등급을 매기지 않고 포함 여부만 본다.
        # 배합량이 워낙 낮아(시카·세라마이드) 3등급으로 가르는 것이 허수이기 때문.
        mode = grading_mode(ctx.palette, key)
        if mode == "presence":
            # 숫자-only ppm/ppb 병기는 이 성분의 직접 함량 근거다. 시카·세라마이드는
            # 의도적으로 등급 대신 present만 쓰므로 threshold 부재로 rank_estimated로
            # 되돌리면 `pct_value`와 `evidence_tier`가 모순된다.
            if rec.get("pct_value") is not None and str(rec.get("pct_source") or "").startswith("label_"):
                tier = "manufacturer_declared"
            # 직접 표기는 포함 사실의 근거이지만, 제조사 자기신고의 기본 confidence는
            # evidence hierarchy대로 mid다. functional_report만 high를 유지한다.
            level, conf = "present", "high" if tier == "functional_report" else "mid"
        elif mode == "graded_if_concentration_else_presence" and tier == "rank_estimated":
            level, conf = "present", "mid"

        rec.update(evidence_tier=tier, level=level, confidence=conf)

        if key in overrides:
            ov = overrides[key]
            if mode == "presence" or (mode == "graded_if_concentration_else_presence" and tier == "rank_estimated"):
                # presence 성분에 등급 override는 의미가 없다 — 포함 여부만 다루므로
                if ov not in ("present", "absent"):
                    ctx.warn(rownum, pid, f"{key}: 포함 여부만 판정하는 성분이라 등급 override('{ov}')는 "
                                          f"적용하지 않습니다(present/absent만 유효)")
                    ov = None
            elif key == "aha" and ov not in ("low", "high"):
                ctx.warn(rownum, pid, f"aha는 role_threshold 기반 low/high만 허용하므로 "
                                      f"owner_override '{ov}'를 적용하지 않습니다")
                ov = None
            elif ov not in _ORDER:
                ctx.warn(rownum, pid, f"{key}: owner_override '{ov}' 가 유효한 등급이 아닙니다")
                ov = None
            if ov:
                rec.update(owner_override=ov, level=ov, confidence="high")

        # 원문에 있던 극미량 표기는 지우지 않는다. 다만 이 값이 실제 케어 성분의
        # 유의미한 농도라는 강한 인상을 주지 않도록 provisional 하한 아래에서는
        # confidence만 한 단계 내린다. 사람이 직접 준 override는 자동값으로 바꾸지 않는다.
        meaningful = grading.get("pct_meaningful_threshold", {})
        threshold = meaningful.get("value")
        if rec.get("pct_value") is not None and rec.get("pct_basis") == "active" and threshold is not None:
            rec["pct_threshold_used"] = float(threshold)
            rec["pct_threshold_status"] = meaningful.get("status", "provisional")
            rec["pct_below_meaningful_threshold"] = rec["pct_value"] < float(threshold)
            if rec["pct_below_meaningful_threshold"]:
                if rec.get("owner_override") is None:
                    rec["confidence"] = downgrade_confidence(rec["confidence"])
                ctx.warn(
                    rownum,
                    pid,
                    f"{key}: 표기 농도 {rec['pct_value']:.6g}%가 유의미 하한 {float(threshold):g}% 미만 — "
                    "원문 값은 보존하고 confidence만 보수적으로 낮춥니다",
                )

        # pH는 농도라는 사실을 바꾸지 않는다. concentration-only `level`은 보존하고,
        # 실제 조회 캐시가 읽는 `matching_level`에서 기존의 보수적 한 단계 하향을
        # 유지한다. 구조를 고쳐도 pH 미상 제품이 더 강하게 추천되지 않는다.
        matching_level = rec["level"]
        ph_policy = grading["ph_rules"]["aha_unknown_ph_policy"]
        if key == "aha":
            ph_is_exact = ph_source in grading["ph_rules"].get(
                "exact_sources", ["owner_measured", "manufacturer"]
            )
            if ph is None or not ph_is_exact:
                rec["activity"] = {
                    "ph_value": ph,
                    "ph_source": ph_source,
                    "ph_lower_bound": None,
                    "ph_bound_source": None,
                    "activity_status": "unknown",
                    "note": (
                        "입력값은 범위의 보수적 추정치이므로 정확한 pH로 취급하지 않습니다."
                        if ph is not None else
                        "AHA 활성도는 pH 의존적이므로 pH 미상 상태에서는 확정하지 않습니다."
                    ),
                }
                if matching_level in _ORDER and ph_policy.get("enabled", True):
                    matching_level = downgrade(matching_level)
                ctx.warn(
                    rownum,
                    pid,
                    "AHA 함유인데 정확한 pH 미확보 — 농도 level은 보존하고 matching_level과 "
                    "irritation_flag에서 보수적으로 처리합니다",
                )
            else:
                rec["activity"] = {
                    "ph_value": ph,
                    "ph_source": ph_source,
                    "ph_lower_bound": None,
                    "ph_bound_source": None,
                    "activity_status": "known",
                    "note": "pH 근거를 활성도·자극 판단 입력으로 사용합니다.",
                }
            rec["irritation_flag"] = aha_irritation_flag(
                activity_status=rec["activity"].get("activity_status"),
                ph_value=ph,
                regulatory_strength=None,
                ph_policy=ph_policy,
                regulatory_notice=ctx.regulatory_notice,
            )
        rec["matching_level"] = matching_level

        ings.append(rec)

    # --- 결정 ⑰: 주 산 성분 판정 → 조건부 AHA(시트릭애씨드 등) 취급 결정
    aha_rec = next((i for i in ings if i["ingredient_key"] == "aha"), None)
    aha_role_owner_decision = None
    role_override = ctx.aha_role_overrides.get("decisions", {}).get(pid)
    if role_override:
        if not aha_rec or not aha_rec.get("present"):
            ctx.err(rownum, pid, "AHA 역할 owner 결정이 있으나 AHA 성분을 찾지 못했습니다")
        else:
            active_role = bool(role_override.get("active_aha_role"))
            before_level = aha_rec.get("level")
            before_matching = aha_rec.get("matching_level")
            aha_rec["level_before_owner_role"] = before_level
            aha_rec["matching_level_before_owner_role"] = before_matching
            # `active_aha_role=false`를 low로 두면 저강도 AHA 제품 후보에 남는다.
            # 운영자의 판정은 "약한 AHA"가 아니라 "AHA 기능 역할로 보지 않음"이므로
            # 성분 존재 사실만 보존하고 기능 등급 인덱스에서는 제외한다.
            aha_rec["level"] = "high" if active_role else "present"
            if active_role:
                # 역할 판정은 농도를 만들어내지 않는다. pH 미상 보수 하향은 그대로 둔다.
                activity_status = (aha_rec.get("activity") or {}).get("activity_status")
                ph_policy = grading["ph_rules"]["aha_unknown_ph_policy"]
                aha_rec["matching_level"] = (
                    downgrade("high")
                    if activity_status in {"unknown", "bounded"} and ph_policy.get("enabled", True)
                    else "high"
                )
            else:
                aha_rec["matching_level"] = "present"
            aha_rec["role_evidence_tier"] = "owner_reviewed"
            aha_rec["role_decision"] = role_override.get("decision")
            aha_role_owner_decision = {
                "active_aha_role": active_role,
                "decided_by": role_override.get("decided_by"),
                "decided_at": role_override.get("decided_at"),
                "evidence": role_override.get("evidence"),
                "level_before": before_level,
                "matching_level_before": before_matching,
            }
            ctx.info(
                rownum,
                pid,
                "AHA 역할을 운영자 원문 판정으로 "
                f"{'active/high' if active_role else 'inactive/present-only'} 처리했습니다. "
                "농도·pH 값은 생성하지 않습니다",
            )
    # 조건부 산의 역할 판정은 pH 안전 적용값이 아니라 role_threshold 결과를 읽는다.
    # 안전 matching_level과 제형 내 성분 역할을 섞으면 pH 미상이라는 이유로 같은 처방의
    # 보조 산 역할까지 사라진다.
    is_aha_product = bool(
        aha_rec
        and aha_rec["present"]
        and aha_rec.get("level") == "high"
    )
    cond = ctx.aliases.get("conditional_aha", {}).get("ingredients", {})
    secondary = []
    for cname, spec in cond.items():
        if spec.get("enabled", True) is False:
            continue
        targets = {normalize(a) for a in spec.get("exact", [])}
        hit = next((r for r in raw_rows if r["name_normalized"] in targets), None)
        if hit:
            secondary.append({
                "name": hit["name_raw"], "key": cname, "rank_position": hit["position"],
                "counted_as_aha": is_aha_product,
                "role": "보조 AHA" if is_aha_product else spec.get("typical_role", "pH 조절제"),
            })
    if secondary and not is_aha_product:
        ctx.warn(rownum, pid, f"조건부 산 성분 검출({', '.join(s['name'] for s in secondary)}) — "
                              f"주 AHA가 없어 pH 조절제로 처리했습니다")

    # This is the only strength projection that fulfillment and the consumer
    # index may read. It runs after all research and owner-role annotations so
    # those values remain auditable without leaking into production strength.
    for rec in ings:
        rec.update(
            consumer_concentration_projection(
                ingredient_key=rec["ingredient_key"],
                mode=rec["catalog_grading_mode"],
                evidence_tier=rec.get("evidence_tier"),
                pct_value=rec.get("pct_value"),
                pct_basis=rec.get("pct_basis"),
                level=rec.get("level"),
                matching_level=rec.get("matching_level"),
                schema=ctx.schema,
            )
        )

    # --- 결정 ⑲(2026-08-03): 전성분에 없는 정보 — 표시 클레임 · 제형 · 가격
    form = (row.get("form") or "").strip()
    check_form(form, category, reported, ctx.schema, ctx, rownum, pid)
    claims, claims_unknown = parse_claims(row.get("label_claims", ""), category, ctx, rownum, pid)
    claim_records = claim_evidence_records(claims, ctx)
    explicit_labels = ctx.claims.get("claims", {}).get("fragrance_free", {}).get("selection_labels", [])
    for label in (row.get("label_claims") or "").replace(",", ";").split(";"):
        if label.strip().casefold() in explicit_labels:
            for record in claim_records:
                if record["claim_key"] == "fragrance_free":
                    record["raw_label"] = label.strip()
            break
    conflicts = claim_cross_checks(claims, names, ctx, rownum, pid)
    tensions = claim_tension_checks(claims, names, ctx, rownum, pid)
    price_tier, price_tier_source, price_per_ml, vol_info = derive_price_tier(
        row, category, ctx.schema, ctx, rownum, pid)

    # 클레임을 적어놨는데 근거 스냅샷이 없으면, 페이지가 바뀌는 순간 검증이 불가능해진다.
    # 시딩 중에 매번 잔소리하지 않도록 **검증 완료로 표시하는 시점**에만 경고한다.
    if claims and not (row.get("source_snapshot") or "").strip() and to_bool(row.get("verified_by_owner", "")):
        ctx.warn(rownum, pid, "표시 클레임이 있는데 source_snapshot 이 비어 있습니다 — "
                              "페이지 문구가 바뀌면 근거를 확인할 수 없습니다(전성분과 달리 원문을 보존하지 않는 항목)")

    spf_pa = (row.get("spf_pa") or "").strip() or None
    if spf_pa and category != "sunscreen":
        ctx.warn(rownum, pid, f"spf_pa 는 선크림 전용 컬럼인데 '{category}' 에 입력되어 있습니다")

    # 워터프루프 — 표기가 있으면 그것이 정본, 없으면 성분 추정(신뢰도 낮음).
    # ⚠️ 스틱·밤은 왁스가 제형상 당연히 들어가므로 성분 추정을 아예 하지 않는다.
    wp = ctx.avoidance.get("waterproof_indicators", {}).get("detection", {})
    wp_terms = [normalize(t) for t in wp.get("film_formers", []) + wp.get("waxes", [])]
    wp_hits = [nm for nm in names if any(t and t in normalize(nm) for t in wp_terms)]
    if "waterproof" in claims:
        waterproof, wp_source = True, "label_declared"
    elif category == "sunscreen" and form in ("스틱", "밤"):
        waterproof, wp_source = None, "form_excluded"
    elif wp_hits and category == "sunscreen":
        waterproof, wp_source = True, "ingredient_inferred"
    else:
        waterproof, wp_source = (False if category == "sunscreen" else None), "none"

    provenance = source_provenance_fields(
        row,
        [item["name_normalized"] for item in raw_rows],
        ctx.source_policy,
    )
    sources = parse_json_cell(row.get("sources", ""), "sources", list, [])
    resolved_ingredients = parse_json_cell(
        row.get("resolved_ingredients", ""), "resolved_ingredients", dict, {}
    ) or None
    explicit_markers = parse_json_cell(
        row.get("ingredient_markers", ""), "ingredient_markers", list, []
    )
    ingredient_footnotes = parse_json_cell(
        row.get("ingredient_footnotes", ""), "ingredient_footnotes", list, []
    )
    marker_source_id = None
    if resolved_ingredients:
        source_ids = resolved_ingredients.get("source_ids") or []
        marker_source_id = source_ids[0] if source_ids else None
    inline_markers = [
        {
            "product_id": pid,
            "position": item["position"],
            "marker_raw": item["marker_raw"],
            "token_raw": item["token_raw"],
            "source_id": marker_source_id,
        }
        for item in raw_rows
        if item.get("marker_raw")
    ]
    # 정본의 명시 marker가 있으면 그것이 원문 재조립 계약이다. 그렇지 않은 기존 행만
    # full_ingredients에 남아 있는 inline marker를 과도기 호환 경로로 사용한다.
    ingredient_markers = explicit_markers or inline_markers

    return {
        "product": {
            "product_id": pid,
            "brand": (row.get("brand") or "").strip(),
            "name": (row.get("name") or "").strip(),
            "manufacturer": (row.get("manufacturer") or "").strip() or None,
            "category": category,
            "form": form or None,
            "price_tier": price_tier,
            "price_tier_source": price_tier_source,
            "price_per_ml": price_per_ml,
            **vol_info,
            "price_krw": (row.get("price_krw") or "").strip() or None,
            "label_claims": claims,
            "label_claim_evidence": claim_records,
            "label_claims_unrecognized": claims_unknown,
            "product_functional_certification": {
                "status": "unverified",
                "scope": "exact_product_version",
                "inherited_from_ingredient_status": False,
            },
            "claim_conflicts": conflicts,
            "claim_tensions": tensions,
            "spf_pa": spf_pa,
            "waterproof": waterproof,
            "waterproof_source": wp_source,
            "waterproof_evidence": wp_hits if wp_source == "ingredient_inferred" else [],
            "ingredient_count_raw": len(names),
            "ingredient_count_effective": eff_count,
            "ph": ph,
            "ph_source": ph_source,
            "anchor_rank": anchor_rank,
            "anchor_used": anchor_name,
            "anchor_tier": anchor_tier,
            "preservative_anchor_status": (
                f"{anchor_tier}_detected" if anchor_tier else "anchor_not_detected"
            ),
            "source_url": (row.get("source_url") or "").strip(),
            "source_snapshot": (row.get("source_snapshot") or "").strip() or None,
            **provenance,
            "sources": sources,
            "resolved_ingredients": resolved_ingredients,
            "collected_at": (row.get("collected_at") or "").strip(),
            "verified_by_owner": to_bool(row.get("verified_by_owner", "")),
            "verified_at": (row.get("verified_at") or "").strip() or None,
            "source_type": (row.get("source_type") or "market").strip(),
            "supersedes": (row.get("supersedes") or "").strip() or None,
            "status": (row.get("status") or "active").strip() or "active",
            "notes": (row.get("notes") or "").strip() or None,
            "is_aha_product": is_aha_product,
            "aha_role_owner_decision": aha_role_owner_decision,
            "secondary_acids": secondary,
            "short_ingredient_list": short_list,
        },
        "ingredients_raw": raw_rows,
        "ingredient_markers": ingredient_markers,
        "ingredient_footnotes": ingredient_footnotes,
        "product_ingredients": ings,
    }


# ---------------------------------------------------------------- 산출물

def _notice_source(product: dict, rules: dict) -> str | None:
    return rules.get("source_type_map", {}).get(product.get("source_type"))


def enrich_regulatory_strength(products: list[dict], ctx: BuildContext) -> None:
    """로컬 스냅샷의 AHA 주의사항을 판정하고 pH 하한을 별도 증거로 연결한다."""
    rules = ctx.regulatory_notice
    if not rules:
        return
    lower_bound = float(rules["implications"]["standard"]["ph_lower_bound"])
    for entry in products:
        product = entry["product"]
        aha = next(i for i in entry["product_ingredients"] if i["ingredient_key"] == "aha")
        if not aha.get("present"):
            product["regulatory_strength"] = None
            continue

        snapshot = resolve_snapshot_path(ROOT, product.get("source_snapshot"))
        section, complete = "", False
        if snapshot and snapshot.exists() and snapshot.suffix.lower() == ".pdf":
            try:
                section, complete = extract_notice_section(read_notice_pdf_text(snapshot), rules)
            except Exception as exc:  # 조용한 실패 대신 unknown + 검증 경고
                ctx.warn(0, product["product_id"], f"주의사항 PDF 추출 실패({type(exc).__name__}) — regulatory_strength=unknown")

        strength = classify_regulatory_strength(
            section,
            is_aha=True,
            category=product["category"],
            source=_notice_source(product, rules),
            rules=rules,
            section_complete=complete,
            aha_pct=aha.get("pct_value") if aha.get("pct_basis") == "active" else None,
        )
        assert strength is not None

        activity = aha.get("activity") or {}
        if strength["flag"] == "standard":
            # 정확한 값이 법적 하한과 충돌하면 '문구 부재' 역추론을 확정하지 않는다.
            # 운영자 보수 추정치는 정확값이 아니므로 충돌로 보지 않고 bounded로 정리한다.
            exact_sources = set(ctx.schema["grading_rules"]["ph_rules"].get("exact_sources", []))
            if (
                activity.get("ph_source") in exact_sources
                and activity.get("ph_value") is not None
                and float(activity["ph_value"]) < lower_bound
            ):
                strength.update(
                    flag="unknown",
                    implies_ph_gte_3_5=False,
                    implies_pct_lte_10=False,
                    reason="conflict_between_exact_ph_and_notice_absence",
                )
                ctx.warn(0, product["product_id"], "정확 pH와 AHA 경고문구 부재가 충돌해 regulatory_strength를 unknown으로 유지합니다")
            else:
                activity["ph_lower_bound"] = lower_bound
                activity["ph_bound_source"] = rules["implications"]["standard"]["ph_bound_source"]
                if activity.get("activity_status") == "unknown":
                    activity["activity_status"] = "bounded"
                activity["note"] = (
                    f"{activity.get('note', '')} 완전한 AHA 주의사항에 고농도 문구가 없어 "
                    f"pH 하한 {lower_bound:g}만 규제 증거로 보존합니다."
                ).strip()
                aha["activity"] = activity
        # 규제 고농도 문구는 pH 직접값이 없어도 보수 안전 플래그의 근거가 된다.
        # matching_level은 P1-H02 승인 전 어떤 방향으로도 바꾸지 않는다.
        aha["irritation_flag"] = aha_irritation_flag(
            activity_status=(aha.get("activity") or {}).get("activity_status"),
            ph_value=(aha.get("activity") or {}).get("ph_value"),
            regulatory_strength=strength,
            ph_policy=ctx.schema["grading_rules"]["ph_rules"],
            regulatory_notice=rules,
        )
        product["regulatory_strength"] = strength


def paren_concentration_report(products: list[dict]) -> str:
    rows = []
    for entry in products:
        for raw in entry["ingredients_raw"]:
            hit = raw.get("parenthetical_concentration")
            if hit:
                rows.append((entry["product"]["product_id"], raw["name_raw"], hit))
    lines = [
        "# 이름 포함 괄호 농도 검토 큐", "",
        f"> 생성: {date.today().isoformat()} · 114건 전수 검출 · `pct_value` 자동 반영 금지", "",
        f"- 검출 토큰: **{len(rows)}건**",
        f"- 영향 제품: **{len({row[0] for row in rows})}건**", "",
        "관계가 `염-산 환산`인지 `원료-활성분 함유`인지는 운영자가 판정할 때까지 모두 `undetermined`입니다.", "",
        "| 제품 | 원문 | 바깥 성분 | 괄호 안 성분 | 값 | 관계 판정 |", "|---|---|---|---|---:|---|",
    ]
    for pid, raw, hit in rows:
        lines.append(
            f"| `{pid}` | {raw} | {hit['outer_ingredient']} | {hit['inner_ingredient']} | "
            f"{hit['value']:g}{hit['unit']} | ⚠️ 미정 |"
        )
    if not rows:
        lines.append("| — | — | — | — | — | 검출 없음 |")
    return "\n".join(lines) + "\n"


def lactate_alias_report(products: list[dict], aliases: dict) -> str:
    terms = {
        "암모늄락테이트": "aha.exact 활성",
        "소듐락테이트": "conditional_aha 등록·비활성(P1-H02 대기)",
        "칼슘락테이트": "conditional_aha 등록·비활성(P1-H02 대기)",
        "소듐글라이콜레이트": "미등록·영향 0건",
    }
    lines = [
        "# 락테이트·글라이콜레이트 별칭 영향 조사", "",
        f"> 생성: {date.today().isoformat()} · 카탈로그 {len(products)}건 전수 조사", "",
        "식약처 외부 사전에서 `암모늄락테이트`는 표준명이고 기원·정의는 ‘락틱애씨드의 암모늄염’이다. 이명 배열은 비어 있으므로 락틱애씨드와의 관계는 이명이 아니라 정의 근거다.", "",
        "| 성분 | 제품 수 | 제품 | 반영 상태 |", "|---|---:|---|---|",
    ]
    for term, status in terms.items():
        hits = []
        for entry in products:
            if any(term in raw["name_raw"] for raw in entry["ingredients_raw"]):
                hits.append(entry["product"]["product_id"])
        lines.append(f"| {term} | {len(hits)} | {', '.join(hits) if hits else '—'} | {status} |")
    lines += ["", "## 판정", "",
              "- `암모늄락테이트`만 AHA exact에 추가했다.",
              "- 소듐·칼슘락테이트는 구조상 conditional 후보로 기록했지만 `enabled=false`다. 보습제·pH 조절제 오탐 위험을 조제관리사가 P1-H02에서 판단하기 전에는 보조 AHA에도 포함하지 않는다.",
              "- 엑셀과 전성분 원문은 수정하지 않았다."]
    return "\n".join(lines) + "\n"


def regulatory_strength_report(products: list[dict]) -> str:
    relevant = [e for e in products if e["product"].get("regulatory_strength")]
    counts = defaultdict(int)
    bounded_relax = []
    for entry in relevant:
        strength = entry["product"]["regulatory_strength"]
        counts[strength["flag"]] += 1
        aha = next(i for i in entry["product_ingredients"] if i["ingredient_key"] == "aha")
        if aha.get("activity", {}).get("activity_status") == "bounded" and aha.get("matching_level") != aha.get("level"):
            bounded_relax.append(entry["product"]["product_id"])
    lines = [
        "# AHA 규제 강도 판정 리포트", "",
        f"> 생성: {date.today().isoformat()} · 로컬 PDF 근거만 사용 · 자동 매칭 완화 금지", "",
        f"- AHA 제품: **{len(relevant)}건**",
        f"- `high_strength`: **{counts['high_strength']}건**",
        f"- `standard`: **{counts['standard']}건**",
        f"- `unknown`: **{counts['unknown']}건**",
        f"- `bounded`를 완화 근거로 승인할 경우 matching_level 상승 후보: **{len(bounded_relax)}건**", "",
        "| 제품 | flag | 출처 | 문구 완전성 | pH 상태 | 자극 플래그 | 현재 level→matching | 근거 |", "|---|---|---|---|---|---|---|---|",
    ]
    for entry in relevant:
        product = entry["product"]
        strength = product["regulatory_strength"]
        aha = next(i for i in entry["product_ingredients"] if i["ingredient_key"] == "aha")
        activity = aha.get("activity") or {}
        lines.append(
            f"| `{product['product_id']}` | {strength['flag']} | {strength.get('source') or '—'} | "
            f"{strength['notice_completeness']} | {activity.get('activity_status') or '—'} | "
            f"{aha.get('irritation_flag') or '—'} | {aha.get('level')}→{aha.get('matching_level')} | {strength['reason']} |"
        )
    lines += ["", "## 자동 완화하지 않은 후보", ""]
    lines += [f"- `{pid}`" for pid in bounded_relax] or ["없음"]
    lines += ["", "`standard`는 완전한 AHA 전용 주의사항에서 고농도 문구가 없을 때만 부여한다. 법령 문구만으로 AHA 10% 기준이 개별 성분인지 합계인지는 확정하지 않는다."]
    return "\n".join(lines) + "\n"


def meaningful_pct_report(products: list[dict], schema: dict) -> str:
    """극미량 표기와 근거 tier의 관계를 감사 가능한 리포트로 남긴다."""
    policy = schema["grading_rules"].get("pct_meaningful_threshold", {})
    threshold = policy.get("value")
    rows = []
    for entry in products:
        for ing in entry["product_ingredients"]:
            if ing.get("pct_below_meaningful_threshold"):
                rows.append((entry["product"], ing))
    lines = [
        "# 표기 함량 유의미 하한 검토", "",
        f"> 생성: {date.today().isoformat()} · 하한 `{threshold}%` · 상태 `{policy.get('status', 'provisional')}`", "",
        "## 원인 조사", "",
        "이전에는 숫자-only ppm/ppb 병기를 먼저 `manufacturer_declared`로 읽은 뒤, 시카·세라마이드처럼 "
        "농도 등급 경계가 없는 presence 성분에서 `level_from_pct()`가 `None`을 반환하면 "
        "fallback이 `evidence_tier=rank_estimated`로 되돌렸다. 이후 presence 모드가 level만 `present`로 "
        "덮어쓰고 tier는 복원하지 않아, 실제로는 직접 병기 농도를 보존하면서도 `rank_estimated + pct_value`가 남았다.",
        "이번 변경은 원문 숫자를 지우지 않고, presence 성분의 직접 ppm/ppb 표기 tier를 "
        "`manufacturer_declared`로 유지한다. 하한 미만 여부는 별도 필드로 보존한다.", "",
        "## 하한 미만 레코드", "",
        f"- 대상: **{len(rows)}건**",
        "- 이 값은 조제관리사 P1-H02 승인 전 제안값이며, 제품 매칭 level은 바꾸지 않는다.",
        "- 사람 `owner_override`가 있으면 해당 confidence는 자동으로 낮추지 않는다.", "",
        "| 제품 | 성분 | 표기 함량(%) | 출처 | evidence tier | confidence |", "|---|---|---:|---|---|---|",
    ]
    for product, ing in sorted(rows, key=lambda item: (item[1]["pct_value"], item[0]["product_id"])):
        lines.append(
            f"| `{product['product_id']}` | {ing['ingredient_key']} | {ing['pct_value']:.6g} | "
            f"{ing.get('pct_source') or '—'} | {ing.get('evidence_tier') or '—'} | {ing.get('confidence') or '—'} |"
        )
    if not rows:
        lines.append("| — | — | — | — | — | — |")
    lines += [
        "",
        "## P1-H02 결정 대기", "",
        f"- `{threshold}%` 하한을 유지·변경·철회할지 조제관리사가 결정한다.",
        "- 하한은 원문 수치의 삭제·재계산 근거가 아니며, 미량 표기의 confidence 해석에만 사용한다.",
    ]
    return "\n".join(lines) + "\n"


def build_index(products: list[dict], schema: dict) -> dict:
    """역인덱스. 미검증 제품은 제외한다(추천 후보가 되면 안 되므로)."""
    idx: dict[str, list[str]] = defaultdict(list)
    for p in products:
        prod = p["product"]
        if not catalog_verified(p) or prod["status"] == "discontinued":
            continue
        pid = prod["product_id"]
        idx[f"category:{prod['category']}"].append(pid)
        for ing in p["product_ingredients"]:
            if not ing["present"]:
                continue
            key = ing["ingredient_key"]
            # 포함 여부는 하이브리드 성분의 실제 농도 근거 유무와 무관한 사실이다.
            # exact 등급을 가진 살리실산도 presence 커버리지에 포함되게 별도 키를 둔다.
            idx[f"{key}:present"].append(pid)
            level = ing.get("consumer_matching_level")
            if level in _ORDER:
                idx[f"{key}:{level}"].append(pid)
                # 파생 키 — 진단 레이어가 고정층에 대해 '채택 여부'만 출력하므로 임계 키를 제공한다.
                # 결정 ⑥: 기능성 보고 여부가 아니라 등급(mid 이상)으로 판정한다.
                # 결정 ⑪: presence 모드 성분은 검출 자체가 채택 신호다.
                if level in ("mid", "high"):
                    idx[f"{key}:adopted"].append(pid)
            elif level == "present" and ing.get("catalog_grading_mode") == "presence":
                # 시카·세라마이드의 순수 presence만 채택 신호다. 농도 미상 살리실산은
                # 포함 사실만으로 효능 후보가 되지 않는다.
                idx[f"{key}:adopted"].append(pid)
    return dict(sorted(idx.items()))


def _coverage_counts(products: list[dict], cells: list[str], scope: str) -> dict[str, int]:
    """커버리지 셀을 제품 레코드에서 직접 센다.

    ``servable``은 빌드 시점의 정적 전제(owner 검증·활성)만 센다. 최종
    ``recommendation_eligible``은 사용자 검색 결과 확인 뒤 세션별로 생기므로 정적
    카탈로그가 그 상태를 미리 주장하지 않는다.
    """
    counts = {cell: 0 for cell in cells}
    for entry in products:
        product = entry["product"]
        if product["status"] == "discontinued":
            continue
        if scope in ("verified", "servable") and not catalog_verified(entry):
            continue
        by_key = {item["ingredient_key"]: item for item in entry["product_ingredients"]}
        for cell in cells:
            key, target = cell.split(":", 1)
            item = by_key.get(key) or {}
            match = bool(item.get("present")) if target == "present" else item.get("level") == target
            if match:
                counts[cell] += 1
    return counts


def anchor_low_unresolved(mid_threshold: float | None, anchor_limit: float | None) -> bool:
    """앵커 상한으로 low를 확정할 수 없는지 판정한다.

    equality도 미확정이다. 실제 농도가 mid 경계와 정확히 같으면 low가 아니기 때문이다.
    """
    return (
        mid_threshold is not None
        and anchor_limit is not None
        and float(mid_threshold) <= float(anchor_limit)
    )


def coverage_report(products: list[dict], index: dict, schema: dict) -> str:
    cm = schema["coverage_matrix"]
    need = cm["min_products_per_cell"]
    cells = [c["cell_id"] for group in cm["cells"].values() for c in group]

    collected = _coverage_counts(products, cells, "collected")
    verified_counts = _coverage_counts(products, cells, "verified")
    servable = _coverage_counts(products, cells, "servable")
    collected_filled = sum(value >= need for value in collected.values())
    verified_filled = sum(value >= need for value in verified_counts.values())
    servable_filled = sum(value >= need for value in servable.values())
    gaps = [(cell, collected[cell]) for cell in cells if collected[cell] < need]

    owner_verified = sum(1 for p in products if p["product"]["verified_by_owner"])
    automatic_verified = sum(1 for p in products if automation_verified(p))
    verified = sum(1 for p in products if catalog_verified(p))
    lines = [
        "# WP0.5 커버리지 리포트", "",
        f"> 생성: {date.today().isoformat()} · 자동 생성 파일이므로 직접 수정하지 마세요", "",
        f"- 총 제품 {len(products)}건 (검증 완료 {verified}건 / 미검증 {len(products) - verified}건)",
        f"- 실제 운영자 검증 {owner_verified}건 · 현재 자동 근거 검증 {automatic_verified}건 (이력은 별도 보존)",
        f"- `collected_coverage`: **{collected_filled}/{len(cells)}** 셀 충족",
        f"- `verified_coverage`: **{verified_filled}/{len(cells)}** 셀 충족",
        f"- `servable_coverage`: **{servable_filled}/{len(cells)}** 셀 충족(정적 전제 기준)",
        f"- 최소 유효 카탈로그: {cm['minimum_viable_products']}개 · 목표 {cm['target_seed_range']}개", "",
        "## 세 지표의 의미", "",
        "- `collected_coverage`: 활성 카탈로그 전체에 성분 셀이 존재하는가.",
        "- `verified_coverage`: 실제 운영자 검증 또는 현재 유효한 자동 원문 검증 근거가 있는가.",
        "- `servable_coverage`: 검증·활성이라는 정적 전제를 충족했는가. 사용자 제품 식별·병용 안전 확인 전의 수치이며 구매 가능 SKU 수가 아니다.",
        "- `launch_gates.json`은 이 세 지표를 G1 수치 게이트로 사용하지 않는다. 현재 G1은 검색 Top-5 재현율·최종 식별 정확도·오확정·근거 기록률·해결률을 본다. 커버리지는 카탈로그 준비도 추적 지표다.", "",
        "## 셀 현황", "", "| 셀 | collected | verified | servable(정적) | 목표 |", "|---|---:|---:|---:|---|",
    ]
    for cell in cells:
        lines.append(
            f"| `{cell}` | {collected[cell]} | {verified_counts[cell]} | {servable[cell]} | "
            f"{'✅' if collected[cell] >= need else '⬜'} {need} |"
        )

    lines += ["", "## 갭 (unmet_gaps 초기값)", ""]
    if gaps:
        lines.append("아래 셀은 시딩에서 채워지지 않았습니다. WP2.3의 `unmet_gaps(gap_type='no_product')` 초기값이 되며, "
                     "자체 제품 기획(2단계)의 1차 근거로 축적됩니다.\n")
        for cell, n in gaps:
            lines.append(f"- `{cell}` — {n}/{need}")
    else:
        lines.append("없음 — 모든 셀이 충족되었습니다.")

    lines += ["", "## 카테고리 분포", "", "| 카테고리 | 제품 수 | 최소 기준 | 상태 |", "|---|---:|---:|---|"]
    for cat, minimum in cm["category_axis"]["required_min"].items():
        n = sum(1 for p in products if p["product"]["status"] != "discontinued" and p["product"]["category"] == cat)
        lines.append(f"| {cat} | {n} | {minimum} | {'✅' if n >= minimum else '⬜'} |")

    # 선크림은 커버리지 셀이 아니라 안전 병용 카테고리(결정 ⑦)라 별도 집계한다.
    sc = (schema.get("safety_companion") or {}).get("sunscreen")
    if sc:
        n = sum(1 for p in products if p["product"]["status"] != "discontinued" and p["product"]["category"] == "sunscreen")
        need_sc = sc.get("required_min", 3)
        lines += ["", "## 안전 병용 카테고리", "",
                  "선크림은 팔레트 성분의 이행 대상이 아니라, 산(AHA·BHA) 채택 시 따라붙는 안전 병용 항목입니다.", "",
                  f"- 선크림 {n}/{need_sc} {'✅' if n >= need_sc else '⬜'}"]
    return "\n".join(lines) + "\n"


def anchor_resolution_report(products: list[dict], schema: dict) -> str:
    """앵커 상한만으로 low를 확정할 수 없는 레코드를 보고한다.

    mid 경계와 앵커 한도가 같아도 실제 농도가 정확히 경계일 수 있으므로 ``<=``가
    안전한 검출식이다. 이 보고서는 level/confidence를 바꾸지 않는다.
    """
    thresholds = schema["grading_rules"]["concentration_thresholds"]
    grouped: dict[tuple[str, str, float, float, str], int] = defaultdict(int)
    summaries: dict[str, dict[str, int]] = defaultdict(lambda: {"below": 0, "unresolved": 0})
    for entry in products:
        for item in entry["product_ingredients"]:
            if not (item.get("present") and item.get("below_anchor") and item.get("evidence_tier") == "rank_estimated"):
                continue
            key = item["ingredient_key"]
            mid = (thresholds.get(key) or {}).get("mid")
            limit = item.get("anchor_limit_pct")
            if mid is None or limit is None:
                continue
            unresolved = anchor_low_unresolved(mid, limit)
            status = "⛔ low 확정 불가" if unresolved else "✅ low 상한 확정"
            grouped[(key, item.get("anchor_used") or "—", float(limit), float(mid), status)] += 1
            summaries[key]["below"] += 1
            summaries[key]["unresolved"] += int(unresolved)

    lines = [
        "# 앵커 해상도 리포트", "",
        f"> 생성: {date.today().isoformat()} · 검출·보고 전용. `level`·`confidence`를 자동 변경하지 않습니다.", "",
        "## 판정 규칙", "",
        "대상은 `below_anchor=true`이면서 `evidence_tier=rank_estimated`인 레코드입니다. `mid_threshold <= anchor_limit_pct`이면 실제 값이 mid 경계와 같을 가능성까지 배제할 수 없어 low를 확정하지 못합니다.", "",
        "| 성분 | 앵커 | 앵커 한도 | 성분 mid 경계 | 판정 | 건수 |", "|---|---|---:|---:|---|---:|",
    ]
    for (key, anchor, limit, mid, status), count in sorted(grouped.items()):
        lines.append(f"| `{key}` | {anchor} | {limit:g}% | {mid:g}% | {status} | {count} |")
    lines += ["", "## 핵심 성분 요약", "", "| 성분 | 앵커 뒤 rank 추정 | low 확정 불가 |", "|---|---:|---:|"]
    for key in ("salicylic_acid", "panthenol", "niacinamide", "aha"):
        values = summaries[key]
        lines.append(f"| `{key}` | {values['below']} | {values['unresolved']} |")
    lines += [
        "", "동일 경계는 안전 통과가 아닙니다. 예를 들어 mid=2.0%, anchor limit=2.0%이면 실제 값이 2.0%일 수 있어 `low(<2.0%)`를 확정할 수 없습니다.",
        "", "살리실릭애씨드의 하이브리드 presence 전환은 별도 결정입니다. 판테놀·나이아신아마이드·AHA의 기존 등급과 confidence는 이 검출 결과만으로 바꾸지 않았습니다.",
    ]
    return "\n".join(lines) + "\n"


def validation_report(issues: list[Issue]) -> str:
    errs = [i for i in issues if i.level == "error"]
    warns = [i for i in issues if i.level == "warning"]
    infos = [i for i in issues if i.level == "info"]
    lines = [
        "# 입력 검증 리포트", "",
        f"> 생성: {date.today().isoformat()} · 자동 생성 파일이므로 직접 수정하지 마세요", "",
        f"- 오류 {len(errs)}건 (해당 행은 카탈로그에서 제외됨)",
        f"- 경고 {len(warns)}건 (처리는 되었으나 확인 권장)",
        f"- 정보 {len(infos)}건 (랭킹·배제에 영향 없음)", "",
    ]
    for title, items in (("## 오류", errs), ("## 경고", warns), ("## 정보", infos)):
        lines += [title, ""]
        if not items:
            lines += ["없음", ""]
            continue
        lines += ["| 행 | product_id | 내용 |", "|---:|---|---|"]
        for i in items:
            lines.append(f"| {i.row} | {i.product_id or '—'} | {i.message} |")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- 엔트리포인트

def read_rows(path: Path) -> list[dict]:
    """입력 정본을 읽는다. .xlsx / .csv 둘 다 지원.

    xlsx는 1행이 한글 라벨, **2행이 영문 키**, 3행 이하가 데이터인 구조를 전제한다
    (`data/제품카탈로그_입력.xlsx` 참조). 한글 CSV의 인코딩 문제를 피하려고 xlsx를
    정본으로 쓸 수 있게 열어둔 것이며, 어느 쪽이든 동일한 컬럼 키를 돌려준다.
    """
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True)
        ws = wb["제품입력"] if "제품입력" in wb.sheetnames else wb.worksheets[0]
        grid = list(ws.iter_rows(values_only=True))
        if len(grid) < 3:
            return []
        keys = [str(k).strip() if k is not None else "" for k in grid[1]]  # 2행 = 영문 키
        out = []
        # 3행은 사람이 컬럼 뜻을 확인하는 예시다. README의 계약대로 실제 제품은
        # 4행부터다. 예시 행을 카탈로그에 넣으면 제품 수·커버리지·P1-A07의
        # "비대상 108건"이 모두 1건씩 부풀며, 가상의 제품이 검색 후보가 될 수 있다.
        for raw in grid[3:]:
            rec = {}
            for k, v in zip(keys, raw):
                if not k:
                    continue
                rec[k] = "" if v is None else str(v).strip()
            if any(rec.values()):
                out.append(rec)
        return out

    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))



def write_back_derived(catalog: dict, target: Path) -> int:
    """전성분에서 파생된 값 중 **엑셀 칸이 있는 것**만 빈 칸에 채운다.

    지금은 `aha_subtype` 하나다. 성분명에 종류가 그대로 적혀 있어 손으로 칠 이유가 없다.

    ⚠️ **빈 칸만** 채운다. 손입력이 있으면 그쪽이 정본이다(원칙: 사람 판단 > 자동 판정).
    ⚠️ 병기 함량(ppm/ppb)은 여기 쓰지 않는다 — 전성분에서 **매번 재계산**되므로 엑셀에
       복사해두면 원본과 어긋날 여지만 생긴다. 엑셀은 손입력 정본으로 유지한다.
    """
    if not target.exists():
        return 0
    from openpyxl import load_workbook
    wb = load_workbook(target)
    ws = wb["제품입력"]
    keys = {ws.cell(2, c).value: c for c in range(1, ws.max_column + 1)}
    if "aha_subtype" not in keys or "product_id" not in keys:
        return 0

    by_id = {}
    for e in catalog["products"]:
        sub = next((i["aha_subtype"] for i in e["product_ingredients"]
                    if i["ingredient_key"] == "aha" and i["present"] and i["aha_subtype"]), None)
        if sub:
            by_id[e["product"]["product_id"]] = sub

    n = 0
    for r in range(4, ws.max_row + 1):
        pid = ws.cell(r, keys["product_id"]).value
        cell = ws.cell(r, keys["aha_subtype"])
        if pid in by_id and cell.value in (None, ""):
            cell.value = by_id[pid]
            n += 1
    if n:
        wb.save(target)
    return n


def run(input_csv: Path, outdir: Path, strict: bool = False,
        write_back: bool = False, include_automation: bool = True) -> int:
    schema = config_loader.load("product_catalog_schema")
    palette = config_loader.ingredient_palette()
    aliases = config_loader.load("ingredient_aliases")
    regulatory = config_loader.load("regulatory_limits")
    surfactants = config_loader.load("surfactant_classes")
    bases = schema["grading_rules"]["formulation_base_exclusions"]["common"]
    cat_bases = category_base_terms(schema, regulatory, surfactants)
    claims_cfg = config_loader.load("label_claims")
    avoidance = config_loader.load("avoidance_rules")
    notice_rules = config_loader.load("regulatory_notice_rules")
    source_policy = config_loader.load("ingredient_source_policy")
    aha_role_overrides = config_loader.load("aha_role_owner_overrides")
    ctx = BuildContext(schema, palette, aliases, Matcher(aliases, bases, cat_bases),
                       preservative_anchors=regulatory["anchors"]["preservative"],
                       claims=claims_cfg, avoidance=avoidance, surfactants=surfactants,
                       regulatory_notice=notice_rules, source_policy=source_policy,
                       aha_role_overrides=aha_role_overrides)

    rows = read_rows(input_csv)

    products, seen = [], set()
    for n, row in enumerate(rows, start=2):  # 헤더가 1행
        pid = (row.get("product_id") or "").strip()
        # 템플릿 예시 행은 조용히 건너뛴다. xlsx 템플릿(`data/제품카탈로그_입력.xlsx`)에
        # 작성 형식을 보여주는 회색 예시 행이 들어 있는데, 이걸 지우지 않아도 카탈로그가
        # 오염되지 않아야 한다(지우라는 안내에 의존하면 언젠가 섞여 들어간다).
        if pid.startswith("예시-") or pid.lower().startswith("example-"):
            continue
        if pid and pid in seen:
            ctx.err(n, pid, "product_id 중복 — 행을 건너뜁니다")
            continue
        built = build_product(row, n, ctx)
        if built:
            seen.add(pid)
            products.append(built)

    enrich_regulatory_strength(products, ctx)
    master_products = products
    overlay_report = None
    overlay_policy = config_loader.load("catalog_overlay")
    if include_automation and input_csv.resolve() == (ROOT / overlay_policy["master_path"]).resolve():
        if write_back:
            raise ValueError("자동 overlay 빌드와 손입력 write-back은 분리해서 실행하세요")
        from .ax.catalog_overlay import apply_catalog_overlay
        products, overlay_report = apply_catalog_overlay(products)
    if input_csv.resolve() == (ROOT / overlay_policy["master_path"]).resolve():
        from .catalog_owner_acceptance import apply_owner_catalog_acceptance
        products = apply_owner_catalog_acceptance(products)
        # Sheet rows join only the local compiled catalog, after the trusted
        # overlay has verified the unchanged manual master. They remain REVIEW.
        from .sheet_catalog_projection import append_sheet_catalog
        products, sheet_projection_report = append_sheet_catalog(products, ctx)
        from .catalog_display_names import project_display_names
        display_name_projection = project_display_names(products, sheet_projection_report)
    else:
        sheet_projection_report = None
        display_name_projection = None
    # Attach purpose metadata while building the existing product catalog.
    # Reuse the member source validator so conflicts keep the same gates.
    if any(p['product'].get('sheet_source') is not None for p in products):
        from tools.build_member_sheet_catalog import project as project_member_records
        project_member_records(products)
    else:
        from .catalog_care_roles import attach_profiles
        attach_profiles(products, {})
    index = build_index(products, schema)
    outdir.mkdir(parents=True, exist_ok=True)
    if overlay_report is not None:
        (outdir / "catalog_overlay_report.json").write_text(
            json.dumps(overlay_report, ensure_ascii=False, indent=2), encoding="utf-8")
    if sheet_projection_report is not None:
        (outdir / "sheet_catalog_projection_report.json").write_text(
            json.dumps(sheet_projection_report, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "catalog.json").write_text(
        json.dumps({
            "_generated": f"catalog_build.py · {date.today().isoformat()} · 직접 수정 금지(재빌드로 갱신)",
            "schema_version": schema["version"],
            "source": str(input_csv.relative_to(ROOT)) if input_csv.is_relative_to(ROOT) else str(input_csv),
            "products": products,
            **({"single_product_display_names": display_name_projection} if display_name_projection is not None else {}),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "inverted_index.json").write_text(
        json.dumps({
            "_generated": "catalog_build.py · 직접 수정 금지",
            "_note": "WP2.3 조회용 캐시. 진단 레이어(WP2.1)의 대체물이 아니며 완전한 루틴 계산이 항상 선행한다(원칙 9).",
            "index": index,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "coverage_report.md").write_text(coverage_report(products, index, schema), encoding="utf-8")
    (outdir / "anchor_resolution.md").write_text(
        anchor_resolution_report(products, schema), encoding="utf-8"
    )
    (outdir / "paren_concentration.md").write_text(
        paren_concentration_report(products), encoding="utf-8"
    )
    (outdir / "lactate_alias_audit.md").write_text(
        lactate_alias_report(products, aliases), encoding="utf-8"
    )
    (outdir / "regulatory_strength.md").write_text(
        regulatory_strength_report(products), encoding="utf-8"
    )
    (outdir / "meaningful_pct.md").write_text(
        meaningful_pct_report(products, schema), encoding="utf-8"
    )
    (outdir / "validation.md").write_text(validation_report(ctx.issues), encoding="utf-8")

    if write_back:
        n = write_back_derived({"products": master_products}, input_csv)
        print(f"엑셀 aha_subtype {n}칸 채움" if n else "엑셀에 채울 aha_subtype 빈 칸 없음")

    # 병기 함량(ppm/ppb)으로 확정된 건 — 순위 추정에서 벗어난 소수라 눈에 띄게 남긴다
    labeled = [(e["product"]["name"], i["ingredient_key"], i["pct_value"], i["level"], i["pct_source"])
               for e in products for i in e["product_ingredients"]
               if i.get("pct_source") in ("label_ppm", "label_ppb")]
    if labeled:
        lines = ["# 전성분 병기 함량으로 확정된 등급", "",
                 "> 자동 생성 · 제조사가 전성분 괄호에 ppm/ppb 를 병기한 건들.",
                 "> 순위 추정(rank_estimated)이 아니라 **manufacturer_declared** 로 올라간다.", "",
                 "| 제품 | 성분 | 환산 농도 | 등급 | 단위 |", "|---|---|---:|---|---|"]
        for n_, k, v, lv, src in sorted(labeled, key=lambda x: -(x[2] or 0)):
            lines.append(f"| {n_[:38]} | {k} | {v:.6g}% | {lv} | {src.replace('label_', '')} |")
        lines += ["", "⚠️ 1 ppm = 0.0001% · **1 ppb = 0.0000001%**. "
                  "제품명이 성분을 내세워도 ppb 단위면 표시용 극미량입니다."]
        (outdir / "labeled_pct.md").write_text("\n".join(lines), encoding="utf-8")

    errs = sum(1 for i in ctx.issues if i.level == "error")
    warns = sum(1 for i in ctx.issues if i.level == "warning")
    infos = sum(1 for i in ctx.issues if i.level == "info")
    print(f"제품 {len(products)}건 처리 · 인덱스 키 {len(index)}개 · 오류 {errs} · 경고 {warns} · 정보 {infos}")
    if errs or warns or infos:
        print(f"→ 자세한 내용은 {outdir / 'validation.md'} 를 확인하세요"
              f"{' (오류 행은 카탈로그에서 제외되었습니다)' if errs else ''}")
    print(f"산출물: {outdir}")
    # 기본은 항상 0 — 일부 행에 오류가 있어도 나머지는 정상 산출되므로 '빌드 실패'가 아니다.
    # CI 등에서 오류를 실패로 다루고 싶으면 --strict.
    return 1 if (strict and errs) else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="WP0.5 제품 카탈로그 빌드")
    ap.add_argument("--input", default=str(ROOT / "data" / "제품카탈로그_입력.xlsx"),
                    help="입력 정본 (.xlsx 또는 .csv)")
    ap.add_argument("--outdir", default=str(ROOT / "build"))
    ap.add_argument("--write-back", action="store_true",
                    help="전성분에서 파생된 aha_subtype 을 엑셀 빈 칸에 채운다")
    ap.add_argument("--strict", action="store_true", help="입력 오류가 있으면 종료 코드 1")
    ap.add_argument("--without-automation", action="store_true",
                    help="손입력만 빌드(비교/기존 write-back용); 기본은 별도 자동 원장도 소비")
    a = ap.parse_args(argv)
    return run(Path(a.input), Path(a.outdir), strict=a.strict, write_back=a.write_back,
               include_automation=not a.without_automation)


if __name__ == "__main__":
    sys.exit(main())
