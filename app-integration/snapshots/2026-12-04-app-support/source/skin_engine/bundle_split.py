"""P1-A07 복수 구성품 전성분의 읽기 전용 분해 제안.

이 모듈의 결과는 운영자 검토용 파생물이다. ``data/제품카탈로그_입력.xlsx``를
수정하지 않으며, 규제·앵커·등급 판단을 수행하지 않는다. 구성품 경계는 config의
결정적 규칙으로 찾고, 원문을 정확히 재조립할 수 있을 때만 제안으로 표시한다.

성분 끝의 ``*``, ``+``, ``**``는 사전 대조를 위해 이름에서 분리하지만 원문 손실이
아니다. ``name_raw + marker_raw``로 되돌릴 수 있게 구성품별 marker 레코드에 보존한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata
from typing import Any, Iterable


_MARKER_SUFFIX = re.compile(r"(?P<base>.*?)(?P<markers>(?:\*|\+)+)$")
_INDIVIDUAL_AMOUNT = re.compile(
    r"^[^:]+[（(]\s*[\d,]+(?:\.\d+)?\s*(?:ppm|ppb|%)\s*[）)]$", re.IGNORECASE
)
_COMPLEX_TOTAL_AMOUNT = re.compile(
    r"(?:복합체|complex).{0,80}?[\d,]+(?:\.\d+)?\s*(?:ppm|ppb|%)\s*함유",
    re.IGNORECASE,
)
_FOOTNOTE_SUFFIX = re.compile(
    r"(?P<footnote>(?:(?:\*+|\+)|[가-힣A-Za-z0-9]+)\s*표시\s*[:：].*)$",
    re.DOTALL,
)


@dataclass(frozen=True)
class MarkerRecord:
    """성분명에서 뗀 마커. ``token_raw`` 재조립에 필요한 모든 문자를 갖는다."""

    token_index: int
    ingredient_name: str
    marker_raw: str
    token_raw: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "token_index": self.token_index,
            "ingredient_name": self.ingredient_name,
            "marker_raw": self.marker_raw,
            "token_raw": self.token_raw,
        }


@dataclass(frozen=True)
class ConcentrationAnnotation:
    """표기된 농도의 귀속 범위. 값 자체를 catalog 등급에 반영하지 않는다."""

    token_index: int
    token_raw: str
    scope: str  # individual | complex_total | ambiguous
    declared_pct_candidate: float | None
    review_required: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "token_index": self.token_index,
            "token_raw": self.token_raw,
            "scope": self.scope,
            "declared_pct_candidate": self.declared_pct_candidate,
            "review_required": self.review_required,
        }


@dataclass
class ComponentProposal:
    """자식 행 하나의 제안. price/volume은 의도적으로 ``None``이다."""

    parent_product_id: str
    parent_goods_no: str
    component_index: int
    label: str
    prefix_raw: str
    ingredient_text_raw: str
    search_truth_excluded: bool = False
    label_source: str | None = None
    footnotes_raw: list[str] = field(default_factory=list)
    markers: list[MarkerRecord] = field(default_factory=list)
    concentration_annotations: list[ConcentrationAnnotation] = field(default_factory=list)

    @property
    def proposed_product_id(self) -> str:
        return f"{self.parent_product_id}--component-{self.component_index:02d}"

    @property
    def raw_segment(self) -> str:
        """정확한 원문 재조립에 쓰는 구성품 원문."""
        return self.prefix_raw + self.ingredient_text_raw + "".join(self.footnotes_raw)

    @property
    def ingredient_count(self) -> int:
        return len(_split_ingredient_tokens(self.ingredient_text_raw))

    def as_dict(self) -> dict[str, Any]:
        return {
            "proposed_product_id": self.proposed_product_id,
            "parent_product_id": self.parent_product_id,
            "parent_goods_no": self.parent_goods_no,
            "component_index": self.component_index,
            "component_label": self.label,
            "search_truth_excluded": self.search_truth_excluded,
            "label_source": self.label_source,
            "price_krw": None,
            "volume_ml": None,
            "prefix_raw": self.prefix_raw,
            "ingredient_text_raw": self.ingredient_text_raw,
            "ingredient_count": self.ingredient_count,
            "ingredient_markers": [marker.as_dict() for marker in self.markers],
            "ingredient_footnotes": list(self.footnotes_raw),
            "concentration_annotations": [item.as_dict() for item in self.concentration_annotations],
        }


@dataclass
class BundleSplitProposal:
    parent_product_id: str
    parent_goods_no: str
    source_raw: str
    components: list[ComponentProposal]
    method: str
    review_reasons: list[str] = field(default_factory=list)

    @property
    def reassembled_raw(self) -> str:
        return "".join(component.raw_segment for component in self.components)

    @property
    def exact_lossless(self) -> bool:
        return self.source_raw == self.reassembled_raw

    @property
    def normalized_lossless(self) -> bool:
        return canonicalize_for_lossless(self.source_raw) == canonicalize_for_lossless(self.reassembled_raw)

    @property
    def accepted_for_owner_review(self) -> bool:
        return self.exact_lossless and not self.review_reasons

    def as_dict(self) -> dict[str, Any]:
        return {
            "parent_product_id": self.parent_product_id,
            "parent_goods_no": self.parent_goods_no,
            "method": self.method,
            "exact_lossless": self.exact_lossless,
            "normalized_lossless": self.normalized_lossless,
            "accepted_for_owner_review": self.accepted_for_owner_review,
            "review_reasons": list(self.review_reasons),
            "components": [component.as_dict() for component in self.components],
        }


def canonicalize_for_lossless(raw: str) -> str:
    """동일 문자의 NFC·공백 변형만 허용하는 비교용 정규화.

    실제 수용 기준은 ``exact_lossless``다. 이 함수는 어떤 공백/유니코드 차이 때문에
    실패했는지 설명할 보조 지표일 뿐, exact 실패를 통과로 바꾸지 않는다.
    """
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", raw or "")).strip()


def _split_ingredient_tokens(raw: str) -> list[str]:
    """괄호 및 숫자 쉼표를 보존하며 성분 후보만 나눈다.

    ``1,2-헥산다이올``과 ``(1,000ppm)``은 하나의 토큰으로 유지한다. 반환값은
    검토용이므로 원본을 수정하거나 구분자를 정규화하지 않는다.
    """
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    for index, char in enumerate(raw):
        if char in "（([":
            depth += 1
        elif char in "）)]":
            depth = max(0, depth - 1)
        if char in ",，" and depth == 0:
            prev = raw[index - 1] if index else ""
            next_char = raw[index + 1] if index + 1 < len(raw) else ""
            if prev.isdigit() and next_char.isdigit():
                buf.append(char)
            else:
                token = "".join(buf).strip()
                if token:
                    items.append(token)
                buf = []
        else:
            buf.append(char)
    token = "".join(buf).strip()
    if token:
        items.append(token)
    return items


def _amount_to_pct(token: str) -> float | None:
    match = re.search(r"[（(]\s*([\d,]+(?:\.\d+)?)\s*(ppm|ppb|%)\s*[）)]", token, re.IGNORECASE)
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    unit = match.group(2).lower()
    if unit == "ppm":
        return value / 10_000
    if unit == "ppb":
        return value / 10_000_000
    return value


def classify_concentration_annotation(token_index: int, token_raw: str) -> ConcentrationAnnotation | None:
    """농도 문구의 귀속 범위를 보수적으로 분류한다.

    복합체 총량은 앞에 성분명이 있어도 개별 성분으로 배분하지 않는다. 애매한 문구는
    계산값을 주지 않고 review만 남긴다.
    """
    compact = re.sub(r"\s+", "", token_raw or "")
    if _COMPLEX_TOTAL_AMOUNT.search(compact):
        return ConcentrationAnnotation(token_index, token_raw, "complex_total", None, True)
    if _INDIVIDUAL_AMOUNT.match(token_raw.strip()):
        return ConcentrationAnnotation(token_index, token_raw, "individual", _amount_to_pct(token_raw), False)
    if re.search(r"(?:ppm|ppb|%)", token_raw or "", re.IGNORECASE):
        return ConcentrationAnnotation(token_index, token_raw, "ambiguous", None, True)
    return None


def _separate_footnotes(body: str) -> tuple[str, list[str]]:
    """구성품 말미의 ``*표시: ...``/``리날룰 표시: ...``를 각주로 분리한다.

    원문을 지우지 않고 마지막 component에 붙은 suffix로 유지하여 재조립은 항상 가능하다.
    여러 구성품의 각주를 상품 전체 끝에 합치지 않는다.
    """
    match = _FOOTNOTE_SUFFIX.search(body)
    if not match:
        return body, []
    start = match.start("footnote")
    return body[:start], [body[start:]]


def _extract_markers_and_amounts(ingredient_text_raw: str) -> tuple[list[MarkerRecord], list[ConcentrationAnnotation]]:
    markers: list[MarkerRecord] = []
    concentrations: list[ConcentrationAnnotation] = []
    for index, token in enumerate(_split_ingredient_tokens(ingredient_text_raw), start=1):
        suffix = _MARKER_SUFFIX.match(token)
        markerless = suffix.group("base").strip() if suffix else token
        if suffix:
            markers.append(MarkerRecord(index, markerless, suffix.group("markers"), token))
        concentration = classify_concentration_annotation(index, markerless)
        if concentration:
            concentrations.append(concentration)
    return markers, concentrations


def _header_offsets(source_raw: str, component_specs: list[dict[str, Any]]) -> list[tuple[int, int, dict[str, Any]]]:
    """config에 기록된 원문 헤더 위치를 순서대로 찾는다.

    모호한 일반 정규식으로 임의 분할하지 않는다. 구성품 경계는 운영자 승인 대상이므로,
    지정 헤더가 사라지거나 순서가 바뀌면 review로 보낸다.
    """
    offsets: list[tuple[int, int, dict[str, Any]]] = []
    cursor = 0
    for spec in component_specs:
        headers = spec.get("headers")
        if headers is None:
            header = spec.get("header")
            headers = [] if header is None else [header]
        if not headers:
            continue
        matches = [(source_raw.find(header, cursor), header) for header in headers]
        matches = [(position, header) for position, header in matches if position >= 0]
        if not matches:
            raise ValueError(f"구성품 헤더를 찾지 못함: {headers!r}")
        position, found_header = min(matches, key=lambda item: item[0])
        offsets.append((position, position + len(found_header), spec))
        cursor = position + len(found_header)
    return offsets


def split_bundle(source_raw: str, target: dict[str, Any]) -> BundleSplitProposal:
    """한 부모 원문을 config의 정확한 구성품 헤더에 따라 분해한다.

    한 component만 ``header=None``일 수 있고 첫 구성품이어야 한다. 이 제약은 앞 성분과
    붙어 있는 `카밍패드 :` 같은 실측 케이스를 지원하면서도 임의 추정을 막는다.
    """
    specs: list[dict[str, Any]] = list(target["components"])
    parent_id = target["parent_product_id"]
    parent_goods_no = str(target["parent_goods_no"])
    reasons: list[str] = []
    if not source_raw:
        return BundleSplitProposal(parent_id, parent_goods_no, source_raw, [], "rule", ["빈 전성분 원문"])
    if not specs:
        return BundleSplitProposal(parent_id, parent_goods_no, source_raw, [], "rule", ["구성품 규칙이 없음"])
    none_positions = [
        idx for idx, spec in enumerate(specs)
        if spec.get("header") is None and not spec.get("headers")
    ]
    if none_positions and none_positions != [0]:
        return BundleSplitProposal(parent_id, parent_goods_no, source_raw, [], "rule", ["header=None은 첫 구성품에만 허용"])

    try:
        offsets = _header_offsets(source_raw, specs)
    except ValueError as exc:
        return BundleSplitProposal(parent_id, parent_goods_no, source_raw, [], "rule", [str(exc)])

    # component마다 header가 있으면 첫 header 앞 문자도 데이터 손실 없이 첫 prefix에 둔다.
    components: list[ComponentProposal] = []
    header_by_spec = {id(spec): (start, end) for start, end, spec in offsets}
    starts: list[tuple[int, int, dict[str, Any]]] = []
    for index, spec in enumerate(specs):
        if spec.get("header") is None and not spec.get("headers"):
            starts.append((0, 0, spec))
        else:
            start, end = header_by_spec[id(spec)]
            starts.append((start, end, spec))

    for index, (start, body_start, spec) in enumerate(starts, start=1):
        end = starts[index][0] if index < len(starts) else len(source_raw)
        prefix_raw = source_raw[start:body_start]
        body = source_raw[body_start:end]
        ingredient_text, footnotes = _separate_footnotes(body)
        marker_records, concentrations = _extract_markers_and_amounts(ingredient_text)
        components.append(
            ComponentProposal(
                parent_product_id=parent_id,
                parent_goods_no=parent_goods_no,
                component_index=index,
                label=str(spec["label"]),
                prefix_raw=prefix_raw,
                ingredient_text_raw=ingredient_text,
                search_truth_excluded=bool(spec.get("search_truth_excluded", False)),
                label_source=spec.get("label_source"),
                footnotes_raw=footnotes,
                markers=marker_records,
                concentration_annotations=concentrations,
            )
        )

    proposal = BundleSplitProposal(parent_id, parent_goods_no, source_raw, components, "rule")
    if not proposal.exact_lossless:
        proposal.review_reasons.append("재조립 원문이 입력 원문과 문자 단위로 일치하지 않음")
    if not proposal.normalized_lossless:
        proposal.review_reasons.append("재조립 원문이 NFC·공백 정규화 후에도 일치하지 않음")
    return proposal


def split_targets(rows: Iterable[dict[str, str]], rules: dict[str, Any], *, supplemental: bool = False) -> list[BundleSplitProposal]:
    """입력 행에서 config가 지정한 대상만 읽어 분해한다. 엑셀 행을 바꾸지 않는다."""
    by_id = {str(row.get("product_id", "")): row for row in rows}
    key = "supplemental_marker_regressions" if supplemental else "targets"
    proposals: list[BundleSplitProposal] = []
    for target in rules.get(key, []):
        parent_id = target["parent_product_id"]
        row = by_id.get(parent_id)
        if row is None:
            proposals.append(
                BundleSplitProposal(parent_id, str(target["parent_goods_no"]), "", [], "rule", ["입력 행을 찾지 못함"])
            )
            continue
        proposals.append(split_bundle(str(row.get("full_ingredients", "")), target))
    return proposals
