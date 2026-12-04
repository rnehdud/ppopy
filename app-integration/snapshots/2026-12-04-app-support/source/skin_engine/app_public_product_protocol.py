"""SDK0 public product lookup protocol. No transport, credential or budget authority."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import ipaddress
import json
import re
from urllib.parse import urlsplit, urlunsplit, quote

from .config_loader import load
from .product_web_match import ProductWebMatchError, parse_provider_response, validate_product_query


def _reject():
    raise ProductWebMatchError("외부 제품 후보를 확인하지 못했습니다.")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _reject()
        result[key] = value
    return result


def _json(raw):
    try:
        return json.loads(raw, object_pairs_hook=_pairs, parse_constant=lambda _: _reject())
    except (ValueError, TypeError, UnicodeError):
        _reject()


def _rules(now):
    rules = load("app_public_product_protocol_review")
    if not isinstance(now, datetime) or now.tzinfo is None:
        _reject()
    current = now.astimezone(timezone.utc)
    for key in ("pricing_expires_at", "model_not_after"):
        if current >= datetime.fromisoformat(rules[key]):
            _reject()
    if current < datetime.fromisoformat(rules["reviewed_at"]):
        _reject()
    return rules


def request_bytes(query: object, *, now: datetime) -> bytes:
    """Return immutable, credential-free bytes; caller still needs budget/admission."""
    rules = _rules(now)
    clean = validate_product_query(query, rules)
    if not re.search(r"[^\W\d_]", clean, re.UNICODE):
        _reject()
    fields = {key: {"type": "string"} for key in ("title", "url")}
    body = {
        "model": rules["model"], "store": False, "service_tier": "default",
        "instructions": rules["instructions"],
        "input": json.dumps({"product_query": clean}, ensure_ascii=False),
        "tools": [{"type": "web_search"}], "tool_choice": "required",
        "max_tool_calls": rules["limits"]["maximum_web_calls"], "max_output_tokens": rules["limits"]["maximum_output_tokens"],
        "include": ["web_search_call.action.sources"],
        "text": {"format": {"type": "json_schema", "name": "public_product_candidates",
            "strict": True, "schema": {"type": "object", "additionalProperties": False,
                "properties": {"candidates": {"type": "array", "maxItems": 5,
                    "items": {"type": "object", "additionalProperties": False,
                        "properties": fields, "required": list(fields)}}},
                "required": ["candidates"]}}},
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


def reservation_micro_usd(*, now: datetime) -> int:
    rules = _rules(now)
    price = rules["pricing"]
    # Charge the entire context + search block conservatively, including any overlap.
    limits = rules["limits"]
    value = (Decimal(price["input_usd_per_million"]) * (limits["maximum_input_tokens"] + limits["extra_search_input_tokens"])
             + Decimal(price["output_usd_per_million"]) * limits["maximum_output_tokens"]
             + Decimal(price["web_search_usd_per_thousand"]) * 1000)
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def _url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() or ord(c) < 32 for c in value) or "\\" in value:
        return None
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host or parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        if host.endswith(".") or host == "localhost" or host.endswith((".localhost", ".local", ".internal")) or "." not in host:
            return None
        try:
            ipaddress.ip_address(host)
            return None # Product candidates require a named public domain, not a literal IP.
        except ValueError:
            if not re.fullmatch(r"[a-z0-9.-]+", host) or any(not p or p.startswith("-") or p.endswith("-") for p in host.split(".")):
                return None
            # Alternative numeric IP notations are not public product domains.
            if re.fullmatch(r"[0-9.xa-f]+", host) and all(p.isdigit() or p.startswith("0x") for p in host.split(".")):
                return None
        query = "&".join(p for p in parsed.query.split("&") if p != "utm_source=openai")
        return urlunsplit(("https", host, quote(parsed.path or "/", safe="/:%@!$&'()*+,;=-._~"), quote(query, safe="/?:%@!$&'()*+,;=-._~"), ""))
    except ValueError:
        return None


def parse_response_bytes(raw: bytes, *, now: datetime) -> dict:
    rules = _rules(now)
    if not isinstance(raw, bytes) or not raw or len(raw) > rules["limits"]["maximum_response_bytes"]:
        _reject()
    payload = _json(raw)
    if not isinstance(payload, dict) or payload.get("status") != "completed" or payload.get("model") != rules["model"] or payload.get("service_tier") != "default" or payload.get("error") is not None or payload.get("incomplete_details") is not None:
        _reject()
    output = payload.get("output")
    if not isinstance(output, list) or len(output) != 2 or not all(isinstance(x, dict) for x in output):
        _reject()
    calls = [x for x in output if x.get("type") == "web_search_call"]
    messages = [x for x in output if x.get("type") == "message"]
    if len(calls) != 1 or len(messages) != 1 or any(x.get("status") != "completed" for x in output):
        _reject()
    action = calls[0].get("action")
    if not isinstance(action, dict) or action.get("type") != "search" or not isinstance(action.get("sources"), list) or len(action["sources"]) > rules["limits"]["maximum_sources"]:
        _reject()
    sources = {_url(x.get("url")) for x in action["sources"] if isinstance(x, dict)} - {None}
    message = messages[0]
    content = message.get("content")
    if message.get("role") != "assistant" or not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict) or content[0].get("type") != "output_text":
        _reject()
    parsed = _json(content[0].get("text"))
    if not isinstance(parsed, dict) or set(parsed) != {"candidates"} or not isinstance(parsed["candidates"], list) or len(parsed["candidates"]) > 5:
        _reject()
    valid = []
    prohibited = load("consumer_care_delivery")["prohibited_terms"]
    for item in parsed["candidates"]:
        if not isinstance(item, dict) or set(item) != {"title", "url"} or not all(isinstance(x, str) for x in item.values()):
            _reject()
        title = " ".join(item["title"].split())
        url = _url(item["url"])
        if not title or len(title) > 180 or any(term.casefold() in title.casefold() for term in prohibited) or not url or url not in sources:
            continue
        valid.append({"title": title, "url": url, "description": rules["candidate_notice"]})
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        _reject()
    values = [usage.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")]
    if any(type(x) is not int or x < 0 for x in values) or values[0] > rules["limits"]["maximum_input_tokens"] or values[1] > rules["limits"]["maximum_output_tokens"] or sum(values[:2]) != values[2]:
        _reject()
    return {"provider": "openai_responses", "auto_confirmed": False,
            "candidates": parse_provider_response({"web": {"results": valid}}, rules),
            "usage": dict(zip(("input_tokens", "output_tokens", "total_tokens"), values)),
            "reservation_micro_usd": reservation_micro_usd(now=now)}


def usage_micro_usd(usage: dict, *, now: datetime) -> int:
    """Conservative completed usage estimate, never a provider invoice."""
    rules = _rules(now); limits = rules['limits']; price = rules['pricing']
    if (type(usage) is not dict or set(usage) != {'input_tokens','output_tokens','total_tokens'}
            or any(type(v) is not int or v < 0 for v in usage.values())
            or usage['input_tokens'] > limits['maximum_input_tokens']
            or usage['output_tokens'] > limits['maximum_output_tokens']
            or usage['input_tokens'] + usage['output_tokens'] != usage['total_tokens']):
        _reject()
    value = (Decimal(price['input_usd_per_million']) * (usage['input_tokens'] + limits['extra_search_input_tokens'])
             + Decimal(price['output_usd_per_million']) * usage['output_tokens']
             + Decimal(price['web_search_usd_per_thousand']) * 1000)
    return int(value.to_integral_value(rounding=ROUND_CEILING))
