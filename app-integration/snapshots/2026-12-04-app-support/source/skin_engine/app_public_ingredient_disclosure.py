"""Verified display-only ingredient extraction for the public search route."""
from datetime import datetime
import hashlib
import re
from typing import Any, Mapping
from .catalog_build import normalize as normalize_ingredient
from .product_fulfillment import is_catalog_entry_eligible


def ingredient_disclosure(entry: Mapping[str, Any], source_url: str | None, provenance_hash: str | None) -> dict[str, str] | None:
    """Return only a source-bound, complete, ordered single-product ingredient transcription."""
    product = entry.get("product")
    rows = entry.get("ingredients_raw")
    if not isinstance(product, dict) or not source_url or not provenance_hash or not is_catalog_entry_eligible(entry):
        return None
    # An offer or option is not evidence that its ingredients belong to one SKU.
    if re.search(r"기획|세트|구성|증정|\b(?:set|bundle|kit)\b", str(product.get("name") or ""), re.I):
        return None
    if entry.get("ingredient_footnotes") or not isinstance(rows, list) or not 1 <= len(rows) <= 300:
        return None
    tokens, names = [], []
    for position, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.get("position") != position:
            return None
        token, normalized = row.get("token_raw"), row.get("name_normalized")
        if (not isinstance(token, str) or not token.strip() or not isinstance(normalized, str)
                or not normalized or normalize_ingredient(token) != normalized):
            return None
        tokens.append(token.strip()); names.append(normalized)
    if hashlib.sha256("\x1f".join(names).encode("utf-8")).hexdigest() != provenance_hash:
        return None
    observed = product.get("ingredient_version_observed_at")
    if not isinstance(observed, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?", observed):
        return None
    try:
        datetime.fromisoformat(observed.replace("Z", "+00:00"))
    except ValueError:
        return None
    text = ", ".join(tokens)
    return {"text": text, "observed_at": observed} if len(text.encode("utf-8")) <= 8000 else None
