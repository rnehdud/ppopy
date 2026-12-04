"""검색 전용 MVP의 제품명 후보 검색.

제품명 검색은 후보를 좁히는 기능이다. 검색 점수가 높거나 후보가 하나뿐이어도
제품·용량·옵션은 사용자가 확인해야 하며, 검증된 전성분이 없는 제품을 추천
가능 상태로 올리지 않는다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Iterable

from . import config_loader
from .catalog_verification import catalog_verified
from .product_resolver import ProductCandidate


class ProductSearchError(ValueError):
    """비어 있거나 잘못된 제품 검색 입력을 거부한다."""


@dataclass(frozen=True)
class ProductSearchDocument:
    product_id: str
    brand: str
    product_name: str
    option: str
    evidence_ref: str
    category: str = ""
    aliases: tuple[str, ...] = ()
    brand_aliases: tuple[str, ...] = ()
    catalog_verified: bool = False


@dataclass(frozen=True)
class ProductSearchResult:
    candidate: ProductCandidate
    score: float
    catalog_verified: bool


def load_rules() -> dict[str, Any]:
    return config_loader.load("product_search_rules")


def load_brand_aliases() -> dict[str, Any]:
    """검색 전용 별칭 정본을 읽는다. 이 값은 추천·안전·랭킹 입력이 아니다."""

    return config_loader.load("brand_aliases")


def normalize_product_text(value: str, rules: dict[str, Any] | None = None) -> str:
    """한글·영문·숫자는 보존하고 대소문자·공백·구두점 차이는 제거한다."""

    resolved_rules = rules or load_rules()
    form = resolved_rules["normalization"]["unicode_form"]
    normalized = unicodedata.normalize(form, value).casefold()
    return "".join(re.findall(r"[0-9a-z가-힣]+", normalized))


def _tokens(value: str, rules: dict[str, Any]) -> tuple[str, ...]:
    form = rules["normalization"]["unicode_form"]
    normalized = unicodedata.normalize(form, value).casefold()
    # `5 번`과 `5번`, `30 ml`과 `30ml`를 검색에서는 같은 토큰으로 본다.
    normalized = re.sub(r"(?<=\d)\s+(?=[a-z가-힣])", "", normalized)
    return tuple(re.findall(r"[0-9a-z가-힣]+", normalized))


def _token_alias_map(rules: dict[str, Any]) -> dict[str, str]:
    groups = rules["normalization"].get("token_alias_groups") or []
    aliases: dict[str, str] = {}
    for group in groups:
        if not isinstance(group, list) or len(group) < 2 or any(not isinstance(item, str) for item in group):
            raise ProductSearchError("token_alias_groups는 두 개 이상의 문자열 배열이어야 합니다.")
        canonical = normalize_product_text(group[0], rules)
        for item in group:
            key = normalize_product_text(item, rules)
            previous = aliases.get(key)
            if previous and previous != canonical:
                raise ProductSearchError(f"검색 토큰 별칭이 충돌합니다: `{item}`")
            aliases[key] = canonical
    return aliases


def _semantic_tokens(value: str, rules: dict[str, Any], aliases: dict[str, str]) -> tuple[str, ...]:
    return tuple(
        aliases.get(key, key)
        for key in (normalize_product_text(token, rules) for token in _tokens(value, rules))
    )


def _token_matches(left: str, right: str) -> bool:
    if left == right:
        return True
    if min(len(left), len(right)) >= 2 and (left in right or right in left):
        return True
    return min(len(left), len(right)) >= 4 and SequenceMatcher(None, left, right).ratio() >= 0.78


def _search_fields(document: ProductSearchDocument) -> tuple[str, ...]:
    name_without_brand = re.sub(
        rf"^\s*{re.escape(document.brand)}\s*",
        "",
        document.product_name,
        count=1,
        flags=re.I,
    )
    brand_alias_fields = tuple(
        field
        for alias in document.brand_aliases
        for field in (f"{alias} {name_without_brand}", alias)
    )
    return (
        document.product_name,
        f"{document.brand} {document.product_name}",
        document.brand,
        *document.aliases,
        *brand_alias_fields,
    )


def _enabled_brand_alias_map(rules: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    payload = load_brand_aliases()
    brands = payload.get("brands")
    if not isinstance(brands, dict):
        raise ProductSearchError("brand_aliases.brands는 객체여야 합니다.")
    policy = payload.get("policy") or {}
    minimum = int(policy.get("minimum_normalized_alias_length", 3))
    owners: dict[str, str] = {}
    resolved: dict[str, tuple[str, ...]] = {}
    for brand, spec in brands.items():
        if not isinstance(brand, str) or not isinstance(spec, dict):
            raise ProductSearchError("brand_aliases의 브랜드와 설정 형식이 올바르지 않습니다.")
        raw_aliases = spec.get("aliases", [])
        if not isinstance(raw_aliases, list):
            raise ProductSearchError(f"브랜드 `{brand}`의 aliases는 배열이어야 합니다.")
        enabled: list[str] = []
        for entry in raw_aliases:
            if not isinstance(entry, dict) or not isinstance(entry.get("value"), str):
                raise ProductSearchError(f"브랜드 `{brand}`의 별칭 형식이 올바르지 않습니다.")
            if not isinstance(entry.get("verified"), bool) or not isinstance(
                entry.get("search_enabled"), bool
            ):
                raise ProductSearchError(f"브랜드 `{brand}` 별칭은 verified/search_enabled가 필요합니다.")
            if not entry["search_enabled"]:
                continue
            value = entry["value"].strip()
            key = normalize_product_text(value, rules)
            if len(key) < minimum:
                raise ProductSearchError(f"활성 브랜드 별칭이 너무 짧습니다: `{value}`")
            previous = owners.get(key)
            if previous and previous != brand:
                raise ProductSearchError(
                    f"브랜드 별칭 `{value}`가 `{previous}`와 `{brand}`에 중복 매핑됐습니다."
                )
            owners[key] = brand
            enabled.append(value)
        resolved[brand] = tuple(enabled)
    return resolved


def _validate_alias_product_collisions(
    documents: tuple[ProductSearchDocument, ...], rules: dict[str, Any]
) -> None:
    """활성 별칭 전체가 다른 브랜드의 제품명 단일 토큰과 겹치면 중단한다."""

    for document in documents:
        for alias in document.brand_aliases:
            alias_key = normalize_product_text(alias, rules)
            for other in documents:
                if other.brand == document.brand:
                    continue
                other_tokens = {
                    normalize_product_text(token, rules)
                    for token in _tokens(other.product_name, rules)
                }
                if alias_key in other_tokens:
                    raise ProductSearchError(
                        f"브랜드 별칭 `{alias}`가 다른 브랜드 `{other.brand}`의 제품명 토큰과 충돌합니다."
                    )


def _score(query_compact: str, query_tokens: set[str], document: ProductSearchDocument,
           rules: dict[str, Any], aliases: dict[str, str]) -> float:
    ranking = rules["ranking"]
    brand_only_fields = {
        normalize_product_text(value, rules)
        for value in (document.brand, *document.brand_aliases)
        if value
    }
    best = 0.0

    for raw_field in _search_fields(document):
        field = normalize_product_text(raw_field, rules)
        if not field:
            continue
        if query_compact == field:
            best = max(best, float(ranking["exact_score"]))
        elif field.startswith(query_compact) or (
            query_compact.startswith(field) and field not in brand_only_fields
        ):
            best = max(best, float(ranking["prefix_score"]))
        elif query_compact in field:
            best = max(best, float(ranking["substring_score"]))

        field_tokens = set(_semantic_tokens(raw_field, rules, aliases))
        if query_tokens and query_tokens.issubset(field_tokens):
            best = max(best, float(ranking["all_tokens_score"]))

        ratio = SequenceMatcher(None, query_compact, field).ratio()
        if ratio >= float(ranking["fuzzy_min_ratio"]):
            best = max(best, ratio * float(ranking["fuzzy_weight"]))
    brand_keys = {
        normalize_product_text(value, rules)
        for value in (document.brand, *document.brand_aliases)
        if value
    }
    brand_match = any(key and key in query_compact for key in brand_keys)
    category_terms = rules.get("category_terms", {}).get(document.category, [])
    semantic_category_terms = {
        token
        for term in category_terms
        for token in _semantic_tokens(term, rules, aliases)
    }
    category_match = any(
        _token_matches(query_token, category_token)
        for query_token in query_tokens
        for category_token in semantic_category_terms
    )
    if brand_match and category_match:
        searchable_tokens = {
            token
            for field in (document.product_name, *document.aliases)
            for token in _semantic_tokens(field, rules, aliases)
        } | semantic_category_terms
        non_brand_tokens = {
            token
            for token in query_tokens
            if not any(_token_matches(token, brand_token) for brand_token in brand_keys)
        }
        matched = sum(
            any(_token_matches(token, candidate) for candidate in searchable_tokens)
            for token in non_brand_tokens
        )
        coverage = matched / max(len(non_brand_tokens), 1)
        best = max(
            best,
            float(ranking["brand_category_score"])
            + coverage * float(ranking["brand_category_content_bonus"]),
        )
    return min(best, 1.0)


def search_products(
    query: str,
    documents: Iterable[ProductSearchDocument],
    *,
    limit: int | None = None,
    rules: dict[str, Any] | None = None,
) -> tuple[ProductSearchResult, ...]:
    """부분 제품명과 별칭으로 Top-k 후보를 반환하되 자동 확정하지 않는다."""

    resolved_rules = rules or load_rules()
    query_compact = normalize_product_text(query, resolved_rules)
    if not query_compact:
        raise ProductSearchError("제품 검색어는 한글·영문·숫자를 포함해야 합니다.")
    result_limit = resolved_rules["defaults"]["limit"] if limit is None else limit
    if not isinstance(result_limit, int) or isinstance(result_limit, bool) or result_limit < 1:
        raise ProductSearchError("검색 결과 limit은 1 이상의 정수여야 합니다.")
    minimum = float(resolved_rules["defaults"]["min_score"])

    aliases = _token_alias_map(resolved_rules)
    query_tokens = set(_semantic_tokens(query, resolved_rules, aliases))
    scored: list[ProductSearchResult] = []
    known_ids: set[str] = set()
    for document in documents:
        if not all((document.product_id, document.product_name, document.evidence_ref)):
            raise ProductSearchError("검색 문서에는 product_id, product_name, evidence_ref가 필요합니다.")
        if document.product_id in known_ids:
            raise ProductSearchError(f"검색 문서 product_id가 중복됐습니다: {document.product_id}")
        known_ids.add(document.product_id)
        score = _score(query_compact, query_tokens, document, resolved_rules, aliases)
        if score < minimum:
            continue
        candidate = ProductCandidate(
            product_id=document.product_id,
            label=f"{document.brand} {document.product_name}".strip(),
            option=document.option,
            source="catalog_search",
            evidence_ref=document.evidence_ref,
        )
        scored.append(
            ProductSearchResult(
                candidate=candidate,
                score=score,
                catalog_verified=document.catalog_verified,
            )
        )

    verified_tie_breaker = bool(resolved_rules["ranking"].get("verified_tie_breaker"))
    scored.sort(
        key=lambda item: (
            -item.score,
            -int(item.catalog_verified) if verified_tie_breaker else 0,
            item.candidate.label.casefold(),
            item.candidate.product_id,
        )
    )
    return tuple(scored[:result_limit])


def documents_from_catalog(catalog: dict[str, Any]) -> tuple[ProductSearchDocument, ...]:
    """catalog_build.py 산출물을 검색 문서로 변환한다.

    향후 실제 검색 로그에서 확인된 제품명 별칭은 product.search_aliases로 받아들이되,
    현재 카탈로그에 필드가 없으면 빈 목록으로 안전하게 처리한다.
    """

    products = catalog.get("products")
    if not isinstance(products, list):
        raise ProductSearchError("카탈로그 products는 배열이어야 합니다.")
    rules = load_rules()
    brand_aliases = _enabled_brand_alias_map(rules)
    documents: list[ProductSearchDocument] = []
    for entry in products:
        product = entry.get("product") if isinstance(entry, dict) else None
        if not isinstance(product, dict) or product.get("status", "active") == "discontinued":
            continue
        volume = product.get("volume_ml_primary") or product.get("volume_ml")
        option_parts = [str(product.get("form") or "").strip()]
        if volume:
            option_parts.append(f"{volume:g}mL" if isinstance(volume, (int, float)) else str(volume))
        aliases = product.get("search_aliases") or []
        if not isinstance(aliases, list) or any(not isinstance(item, str) for item in aliases):
            raise ProductSearchError("product.search_aliases는 문자열 배열이어야 합니다.")
        product_id = str(product.get("product_id") or "").strip()
        documents.append(
            ProductSearchDocument(
                product_id=product_id,
                brand=str(product.get("brand") or "").strip(),
                product_name=str(product.get("name") or "").strip(),
                option=" · ".join(item for item in option_parts if item),
                evidence_ref=f"catalog:{product_id}",
                category=str(product.get("category") or "").strip(),
                aliases=tuple(aliases),
                brand_aliases=brand_aliases.get(str(product.get("brand") or "").strip(), ()),
                catalog_verified=catalog_verified(entry),
            )
        )
    resolved = tuple(documents)
    _validate_alias_product_collisions(resolved, rules)
    return resolved
