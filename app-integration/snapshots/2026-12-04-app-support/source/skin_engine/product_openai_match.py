"""Responses adapter for transient, source-backed product identity candidates.

No photo transport: the separate photo contract must be versioned before use.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request

from .product_web_match import ProductWebMatchError, _safe_url, validate_product_query


def _source_link_url(value):
    safe = _safe_url(value)
    if not safe:
        return None
    parsed = urlsplit(safe[0])
    # Live Responses sources add this attribution tag. Keep SKU/variant queries.
    query = "&".join(part for part in parsed.query.split("&")
                     if part != "utm_source=openai")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))


def build_request(query, api_key, rules):
    clean = validate_product_query(query, rules)
    if not api_key or not rules.get("openai", {}).get("model"):
        raise ProductWebMatchError("OpenAI 모델 또는 자격증명이 없습니다.")
    if rules["endpoint"] != "https://api.openai.com/v1/responses":
        raise ProductWebMatchError("허용되지 않은 OpenAI endpoint입니다.")
    settings = rules["openai"]
    fields = {key: {"type": "string"} for key in ("title", "url", "description")}
    body = {
        "model": settings["model"], "store": False,
        "service_tier": settings.get("service_tier", "default"),
        "instructions": settings["instructions"],
        "input": json.dumps({"product_query": clean}, ensure_ascii=False),
        "tools": [{"type": "web_search"}], "tool_choice": "required",
        "max_tool_calls": settings["max_tool_calls"],
        "max_output_tokens": settings["max_output_tokens"],
        "include": ["web_search_call.action.sources"],
        "text": {"format": {"type": "json_schema", "name": "product_candidates",
            "strict": True, "schema": {"type": "object", "additionalProperties": False,
                "properties": {"candidates": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": fields, "required": list(fields)}}},
                "required": ["candidates"]}}},
    }
    return Request(rules["endpoint"], data=json.dumps(body).encode(), method="POST",
                   headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})


def parse_response(payload, rules):
    # Convert only completed, searched, source-backed outputs to the existing wire contract.
    from .product_web_match import parse_provider_response
    if not isinstance(payload, dict) or payload.get("status") != "completed":
        raise ProductWebMatchError("OpenAI 제품 검색을 완료하지 못했습니다.")
    output = payload.get("output")
    if not isinstance(output, list):
        raise ProductWebMatchError("OpenAI 검색 응답 형식이 올바르지 않습니다.")
    sources, texts = set(), []
    searched = False
    for item in output:
        if not isinstance(item, dict):
            raise ProductWebMatchError("OpenAI 검색 응답 형식이 올바르지 않습니다.")
        if item.get("type") == "web_search_call" and item.get("status") == "completed":
            searched = True
            action = item.get("action") or {}
            for source in action.get("sources", []):
                linked = _source_link_url(source.get("url")) if isinstance(source, dict) else None
                if linked:
                    sources.add(linked)
        if item.get("type") == "message":
            for part in item.get("content", []):
                if part.get("type") == "refusal":
                    raise ProductWebMatchError("OpenAI 제품 검색 결과를 제공할 수 없습니다.")
                if part.get("type") == "output_text":
                    texts.append(part.get("text", ""))
    if not searched or len(texts) != 1:
        raise ProductWebMatchError("출처를 확인한 검색 응답이 없습니다.")
    try:
        parsed = json.loads(texts[0])
        items = parsed["candidates"]
        if not isinstance(items, list):
            raise ValueError()
        valid = []
        for item in items:
            if not isinstance(item, dict) or set(item) != {"title", "url", "description"}:
                raise ValueError()
            if not all(isinstance(value, str) for value in item.values()):
                raise ValueError()
            linked = _source_link_url(item["url"])
            if linked and linked in sources:
                valid.append(item)
    except (ValueError, KeyError, TypeError):
        raise ProductWebMatchError("OpenAI 제품 후보 형식이 올바르지 않습니다.") from None
    # URL membership is provenance linkage, not verification of the product or ingredients.
    return parse_provider_response({"web": {"results": valid}}, rules)
