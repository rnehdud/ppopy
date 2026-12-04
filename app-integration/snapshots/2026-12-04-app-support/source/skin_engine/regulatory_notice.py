"""AHA 표시 주의사항에서 규제 강도 증거를 보수적으로 파생한다.

양성 문구(`high_strength`)는 문구 자체가 있으면 채택할 수 있지만, 문구의 *부재*로
`standard`를 만들 때는 해당 제품에 필요한 AHA 기본 문구가 모두 있고 주의사항 섹션의
끝도 확인되어야 한다. 판매처 PDF가 잘렸거나 AHA 문구가 누락된 경우는 `unknown`이다.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path


def normalize_notice_text(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", text or ""))


def extract_notice_section(text: str, rules: dict) -> tuple[str, bool]:
    """주의사항 본문과 섹션 종료 확인 여부를 반환한다."""
    normalized = normalize_notice_text(text)
    starts = [normalized.find(v) for v in rules["section"]["headers"]]
    starts = [v for v in starts if v >= 0]
    if not starts:
        return "", False
    start = min(starts)
    ends = [normalized.find(v, start + 1) for v in rules["section"]["stop_markers"]]
    ends = [v for v in ends if v > start]
    if not ends:
        return normalized[start:], False
    return normalized[start:min(ends)], True


def _has_any(text: str, phrases: list[str]) -> bool:
    return any(normalize_notice_text(phrase) in text for phrase in phrases)


def _has_high_strength_phrase(text: str, rules: dict) -> tuple[bool, str | None]:
    for phrase in rules["phrases"]["high_strength"]:
        normalized = normalize_notice_text(phrase)
        if normalized in text:
            return True, phrase
    proximity = rules["phrases"].get("high_strength_proximity", {})
    tokens = [re.escape(normalize_notice_text(v)) for v in proximity.get("tokens", [])]
    if len(tokens) == 2:
        gap = int(proximity.get("max_gap_chars", 80))
        if re.search(fr"{tokens[0]}.{{0,{gap}}}{tokens[1]}|{tokens[1]}.{{0,{gap}}}{tokens[0]}", text):
            return True, f"proximity:{proximity['tokens'][0]}+{proximity['tokens'][1]}"
    return False, None


def classify_regulatory_strength(
    notice_text: str,
    *,
    is_aha: bool,
    category: str,
    source: str | None,
    rules: dict,
    section_complete: bool,
    aha_pct: float | None = None,
) -> dict | None:
    """문구 존재와 완전성을 분리해 high_strength/standard/unknown을 판정한다."""
    if not is_aha:
        return None
    text = normalize_notice_text(notice_text)
    base = {
        "flag": "unknown",
        "source": source,
        "matched_phrase": None,
        "implies_ph_gte_3_5": False,
        "implies_pct_lte_10": False,
        "notice_completeness": "unavailable" if not text else ("complete" if section_complete else "partial"),
        "reason": "notice_text_unavailable" if not text else "notice_incomplete_or_aha_phrases_missing",
    }
    if not text:
        return base

    high, matched = _has_high_strength_phrase(text, rules)
    if high:
        base.update(
            flag="high_strength",
            matched_phrase=matched,
            reason="high_strength_phrase_present",
        )
        return base

    exempt_at = float(rules["applicability"]["aha_notice_min_pct_exclusive"])
    if aha_pct is not None and aha_pct <= exempt_at:
        base["reason"] = "aha_pct_at_or_below_notice_exemption"
        return base

    requirements = rules["complete_notice_requirements"]
    is_rinse_off = category in requirements["rinse_off_categories"]
    required = requirements["rinse_off_required"] if is_rinse_off else requirements["leave_on_required"]
    matches = {name: _has_any(text, rules["phrases"][name]) for name in required}
    if section_complete and all(matches.values()):
        matched_names = ",".join(required)
        base.update(
            flag="standard",
            matched_phrase=matched_names,
            implies_ph_gte_3_5=True,
            implies_pct_lte_10=True,
            notice_completeness="complete",
            reason="complete_aha_notice_without_high_strength_phrase",
        )
    return base


def read_pdf_text(path: Path) -> str:
    """로컬 근거 PDF만 읽는다. 네트워크 접근은 하지 않는다."""
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - 이전 패키지명 폴백
        from PyPDF2 import PdfReader  # type: ignore
    reader = PdfReader(str(path))
    return unicodedata.normalize("NFC", "\n".join(page.extract_text() or "" for page in reader.pages))


def resolve_snapshot_path(root: Path, snapshot: str | None) -> Path | None:
    if not snapshot:
        return None
    candidate = Path(snapshot)
    if candidate.is_absolute():
        return candidate
    if candidate.parts and candidate.parts[0] == "data":
        return root / candidate
    return root / "data" / "snapshots" / candidate
