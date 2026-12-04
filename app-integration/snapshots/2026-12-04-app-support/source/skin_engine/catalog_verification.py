"""자동 근거의 소비 경계. caller boolean/build 파일은 신뢰 근거가 아니다.

자동 레코드는 로컬 정본 원장·손입력·현재 정책으로 재컴파일한 전체 레코드와
일치해야 한다. 소스/정책/사전/코드 변경, 부분 근거, 변조, 기한 경과는 차단한다.
원장 누락 시 build/에서 복구하지 않는다. 실제 owner 이력은 기존 의미를 유지한다.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any
from contextlib import contextmanager
from contextvars import ContextVar

_DATABASE_VERIFIED: ContextVar[frozenset[str]] = ContextVar("catalog_verified", default=frozenset())


@contextmanager
def database_verification_scope(entry_hashes):
    """Internal repository trust boundary, never populated from HTTP payloads."""
    token = _DATABASE_VERIFIED.set(frozenset(entry_hashes))
    try:
        yield
    finally:
        _DATABASE_VERIFIED.reset(token)

ROOT = Path(__file__).resolve().parent.parent


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def observation_current(observed_at: str, policy: dict, now: datetime | None = None) -> bool:
    try:
        observed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        if observed.tzinfo is None:
            return False
        age = ((now or datetime.now(timezone.utc)) - observed).total_seconds()
        return -policy["future_clock_tolerance_seconds"] <= age <= policy["max_observation_age_days"] * 86400
    except (ValueError, TypeError, AttributeError, KeyError):
        return False


def automation_verified(entry: dict, *, now: datetime | None = None) -> bool:
    product = entry.get("product", {})
    if product.get("verified_by_automation") is not True:
        return False
    if digest(entry) in _DATABASE_VERIFIED.get():
        return True
    try:
        # Lazy import keeps the consumer engine independent of build-time imports
        # for ordinary/manual catalogs and avoids the compiler/search import cycle.
        from .ax.catalog_overlay import trusted_snapshot
        snapshot = trusted_snapshot()
        expected = snapshot["entry_hashes"].get(product.get("product_id"))
        if not expected or digest(entry) != expected:
            return False
        return observation_current(product["automation_evidence"]["observed_at"],
            snapshot["policy"], now)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def verification_status(entry: dict) -> str:
    if entry.get("product", {}).get("verified_by_owner") is True:
        return "owner_verified"
    if automation_verified(entry):
        return "automation_verified"
    return "review_required"


def catalog_verified(entry: dict) -> bool:
    return verification_status(entry) != "review_required"


def database_recommendation_authorized(entry: dict) -> bool:
    """An upstream/local PASS alone cannot authorize a real-user recommendation."""
    from .config_loader import load
    config = load('persistent_catalog')
    product = entry.get('product', {})
    return bool(config['automatic_recommendation_enabled'] is True
        and config['owner_decision_ref'] and config['audit_sample_rate'] is not None
        and product.get('source_url') in config['allowed_auto_sources']
        and product.get('category') in config['allowed_auto_categories']
        and digest(entry) in _DATABASE_VERIFIED.get()
        and observation_current(product.get('automation_evidence', {}).get('observed_at'),
                                config['observation_policy']))
