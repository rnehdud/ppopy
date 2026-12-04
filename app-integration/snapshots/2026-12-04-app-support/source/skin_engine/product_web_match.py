"""Bounded public-web product candidate lookup for the P3-A05 TEST app.

The provider sees product-name text only. Search results are identity hints and
never owner evidence, ingredient evidence, or automatically confirmed products.
"""

from __future__ import annotations

from hashlib import sha256
import json
import re
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from .config_loader import load


class ProductWebMatchError(ValueError):
    pass


class _NoProviderRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _provider_open(request, **kwargs):
    return build_opener(_NoProviderRedirect).open(request, **kwargs)


def _rules() -> dict[str, Any]:
    return load("product_web_match")


def validate_product_query(value: object, rules: dict[str, Any] | None = None) -> str:
    config = rules or _rules()
    if not isinstance(value, str):
        raise ProductWebMatchError("제품 검색어는 문자열이어야 합니다.")
    import unicodedata
    query = unicodedata.normalize("NFKC", " ".join(value.split()))
    maximum = int(config["request"]["maximum_query_characters"])
    if len(query) < 2 or len(query) > maximum or "\n" in value or "\r" in value:
        raise ProductWebMatchError("브랜드와 제품명만 2~200자로 입력해 주세요.")
    if "@" in query or re.search(r"(?:\+?82[- ]?)?0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}", query):
        raise ProductWebMatchError("연락처 없이 제품명만 입력해 주세요.")
    return query


def build_provider_request(query: str, api_key: str, rules: dict[str, Any] | None = None) -> Request:
    config = rules or _rules()
    clean = validate_product_query(query, config)
    if not api_key:
        raise ProductWebMatchError("웹 검색 API 자격증명이 없습니다.")
    request_rules = config["request"]
    params = {
        "q": clean,
        "count": int(request_rules["maximum_candidates"]),
        "country": request_rules["country"],
        "search_lang": request_rules["search_lang"],
        "ui_lang": request_rules["ui_lang"],
        "safesearch": request_rules["safesearch"],
    }
    if set(params) != set(config["privacy"]["allowed_provider_fields"]):
        raise ProductWebMatchError("허용되지 않은 provider 요청 필드가 있습니다.")
    return Request(
        f'{config["endpoint"]}?{urlencode(params)}',
        headers={"Accept": "application/json", "X-Subscription-Token": api_key},
        method="GET",
    )


def _safe_url(value: object) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    canonical = urlunsplit(("https", parsed.netloc.lower(), parsed.path or "/", parsed.query, ""))
    return canonical, parsed.hostname.lower()


def parse_provider_response(payload: object, rules: dict[str, Any] | None = None) -> list[dict[str, str]]:
    config = rules or _rules()
    if not isinstance(payload, dict):
        raise ProductWebMatchError("웹 검색 응답 형식이 올바르지 않습니다.")
    web = payload.get("web")
    results = web.get("results") if isinstance(web, dict) else []
    if not isinstance(results, list):
        raise ProductWebMatchError("웹 검색 결과 형식이 올바르지 않습니다.")
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in results:
        if not isinstance(item, dict):
            continue
        safe = _safe_url(item.get("url"))
        title = " ".join(str(item.get("title", "")).split())[:180]
        if not safe or not title:
            continue
        source_url, domain = safe
        identity = sha256(f"{source_url}\n{title}".encode()).hexdigest()
        if identity in seen:
            continue
        seen.add(identity)
        description = re.sub(r"\[([^\]]*)\]\(https?://[^)]+\)", r"\1", str(item.get("description", "")))
        snippet = " ".join(description.split())[:240]
        candidates.append({
            "candidate_id": identity[:24],
            "title": title,
            "source_domain": domain,
            "source_url": source_url,
            "snippet": snippet,
            "provenance_hash": identity,
        })
        if len(candidates) >= int(config["request"]["maximum_candidates"]):
            break
    return candidates


def search_product_candidates(
    query: str,
    api_key: str,
    *,
    opener: Callable[..., Any] = _provider_open,
    rules: dict[str, Any] | None = None,
    usage_observer: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    config = rules or _rules()
    if config.get("runtime_enabled") is not True:
        raise ProductWebMatchError("TEST 웹 후보 검색이 아직 활성화되지 않았습니다.")
    if config.get("provider") == "openai_responses":
        from .product_openai_match import build_request, parse_response
        request = build_request(query, api_key, config)
        parser = parse_response
    elif config.get("provider") == "brave_search_api":
        request = build_provider_request(query, api_key, config)
        parser = parse_provider_response
    else:
        raise ProductWebMatchError("지원하지 않는 검색 사업자입니다.")
    try:
        with opener(request, timeout=config.get("timeout_seconds", 5)) as response:
            raw = response.read(1_000_001)
    except (OSError, ValueError):
        raise ProductWebMatchError("제품 검색 서비스에 연결하지 못했습니다.") from None
    if len(raw) > 1_000_000:
        raise ProductWebMatchError("웹 검색 응답이 안전 상한을 넘었습니다.")
    try:
        payload = json.loads(raw)
        if usage_observer is not None:
            usage_observer(payload)
        candidates = parser(payload, config)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ProductWebMatchError("제품 검색 응답을 확인하지 못했습니다.") from None
    return {"provider": config["provider"], "auto_confirmed": False, "candidates": candidates}
