"""공개 상품 페이지의 허용된 사실정보만 저빈도로 수집해 검토 후보를 만든다.

이 도구는 자동 catalog write, owner 검증, 추천 자격 부여를 하지 않는다. 프록시,
IP 회전, 차단 뒤 재시도, 로그인·비공개 API 접근, 리다이렉트 추적은 구현하지 않는다.
정확한 대상 URL·약관 URL·제품 버전과 필드 추출기는 운영자가 만든 manifest에만 둔다.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import ipaddress
import json
from pathlib import Path
import random
import re
import socket
import time
from typing import Any, Callable, Iterator, Mapping, Protocol
from urllib.parse import parse_qsl, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import requests

from skin_engine import config_loader
from skin_engine.ax.fact_validation import validate_full_ingredients
from tools.public_fact_state import (
    CollectionStateTransaction,
    collection_group,
    collection_group_lock,
    collection_group_members,
    collection_network_slot,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = ROOT / config_loader.load("public_fact_shared_state")["shared_state_path"]
DEFAULT_OUTPUT = ROOT / "build" / "public_fact_collection_results.json"


class CollectionPolicyError(ValueError):
    """Manifest 또는 정책이 자동수집 경계를 넘을 때 발생한다."""


class ResponseLike(Protocol):
    status_code: int
    headers: Mapping[str, str]

    def iter_content(self, chunk_size: int) -> Any: ...

    def close(self) -> None: ...


class SessionLike(Protocol):
    def get(self, url: str, **kwargs: Any) -> ResponseLike: ...


@dataclass(frozen=True)
class FetchResult:
    status_code: int
    content_type: str
    headers: Mapping[str, str]
    body: bytes
    elapsed_seconds: float


def _resolve_host(hostname: str) -> list[str]:
    try:
        records = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise CollectionPolicyError(
            f"수집 대상 도메인의 DNS를 확인할 수 없습니다: {hostname}"
        ) from exc
    return sorted({str(record[4][0]) for record in records})


def _require_public_resolution(hostname: str, addresses: list[str]) -> None:
    if not addresses:
        raise CollectionPolicyError(
            f"수집 대상 도메인의 공개 주소를 확인할 수 없습니다: {hostname}"
        )
    for raw in addresses:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise CollectionPolicyError(
                f"수집 대상 DNS 응답이 IP 주소가 아닙니다: {hostname}"
            ) from exc
        if not address.is_global:
            raise CollectionPolicyError(
                f"수집 대상이 private/link-local/loopback 주소로 해석됩니다: {hostname}"
            )


def _is_temporary_dns_resolution_error(error: CollectionPolicyError) -> bool:
    """Return true only for resolver-unavailable failures, never SSRF guards.

    A resolver being temporarily unavailable after wake/network transition is
    operationally equivalent to a connection failure.  It is not evidence that
    the official site rejected this collector.  Empty resolver results are
    treated the same way; private or malformed answers remain hard policy
    errors and must not become retryable.
    """
    return str(error).startswith((
        "수집 대상 도메인의 DNS를 확인할 수 없습니다:",
        "수집 대상 도메인의 공개 주소를 확인할 수 없습니다:",
    ))


class _DocumentParser(HTMLParser):
    """JSON-LD script와 텍스트 노드만 보관한다. 전체 HTML은 저장하지 않는다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_json_ld = False
        self._ignore_text_depth = 0
        self._json_chunks: list[str] = []
        self.text_nodes: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered_tag = tag.lower()
        if lowered_tag in {"style", "noscript"}:
            self._ignore_text_depth += 1
            return
        if lowered_tag != "script":
            return
        attributes = {name.lower(): (value or "").lower() for name, value in attrs}
        content_type = attributes.get("type", "")
        if content_type == "application/ld+json":
            self._in_json_ld = True
            self._json_chunks = []
        else:
            self._ignore_text_depth += 1

    def handle_endtag(self, tag: str) -> None:
        lowered_tag = tag.lower()
        if lowered_tag in {"style", "noscript"}:
            self._ignore_text_depth = max(0, self._ignore_text_depth - 1)
            return
        if lowered_tag != "script":
            return
        if not self._in_json_ld:
            self._ignore_text_depth = max(0, self._ignore_text_depth - 1)
            return
        raw = "".join(self._json_chunks).strip()
        self._in_json_ld = False
        self._json_chunks = []
        if raw:
            self.text_nodes.append(f"__JSON_LD__:{raw}")

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._json_chunks.append(data)
            return
        if self._ignore_text_depth:
            return
        normalized = _normalize_text(data)
        if normalized:
            self.text_nodes.append(normalized)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _json_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CollectionPolicyError(f"상태 파일을 읽을 수 없습니다: {path}") from exc
    if not isinstance(value, dict):
        raise CollectionPolicyError(f"상태 파일은 객체여야 합니다: {path}")
    return value


def _atomic_write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _source_rule(policy: Mapping[str, Any], rule_id: str) -> dict[str, Any]:
    rule = next((item for item in policy["source_rules"] if item.get("id") == rule_id), None)
    if rule is None:
        raise CollectionPolicyError(f"알 수 없는 source_rule_id: {rule_id}")
    return dict(rule)


def _domain(url: str, allowed_schemes: set[str], *, allow_query: bool = False) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in allowed_schemes or not parsed.hostname or parsed.username or parsed.password:
        raise CollectionPolicyError("공개 HTTPS URL만 허용하며 사용자정보·비표준 스킴은 사용할 수 없습니다.")
    if parsed.fragment or (parsed.query and not allow_query):
        raise CollectionPolicyError("추적·세션 query 또는 fragment가 있는 URL은 manifest에서 제거해야 합니다.")
    return parsed.hostname.lower()


def _validate_source_query(url: str, rule: Mapping[str, Any]) -> None:
    pairs = parse_qsl(urlparse(url).query, keep_blank_values=True)
    allowed_keys = set(rule.get("allowed_query_keys", []))
    present_keys = [key for key, _ in pairs]
    if len(present_keys) != len(set(present_keys)):
        raise CollectionPolicyError("상품 URL query key는 중복될 수 없습니다.")
    unexpected = set(present_keys) - allowed_keys
    if unexpected:
        raise CollectionPolicyError(f"허용되지 않은 상품 URL query key: {sorted(unexpected)}")
    patterns = rule.get("query_value_patterns", {})
    for key, value in pairs:
        pattern = patterns.get(key)
        if not value or (pattern and re.fullmatch(str(pattern), value) is None):
            raise CollectionPolicyError(f"상품 URL query 값 형식이 올바르지 않습니다: {key}")


def _robots_url(url: str) -> str:
    parsed = urlparse(url)
    return urlunparse((parsed.scheme, parsed.netloc, "/robots.txt", "", "", ""))


def _robots_agent(user_agent: str) -> str:
    """robots.txt 비교에는 제품 토큰만 쓴다.

    HTTP User-Agent에는 버전·연락처를 투명하게 넣되, ``urllib.robotparser``는
    ``Bot/0.1`` 형태의 버전 문자열을 agent group과 일치시키지 못한다. 따라서
    robots.txt의 일반적인 ``User-agent: MirayLabPublicFactsBot`` 선언을 정확히
    따르기 위해 첫 제품 토큰만 전달한다.
    """

    return user_agent.split("/", 1)[0].split(" ", 1)[0]


def _normalized_robots_lines(text: str) -> list[str]:
    """`robotparser`의 버전 토큰 비호환을 보완해 안전 쪽으로 해석한다.

    robots.txt에 ``User-agent: Bot/1.0``처럼 제품 토큰에 버전이 붙은 경우,
    표준 라이브러리는 이를 `Bot/1.0` 사용자와 일치시키지 못한다. 우리 봇은
    버전과 무관하게 같은 수집기이므로 선언과 실행 UA 모두의 버전을 제거해
    해당 Disallow를 계속 적용한다. ``*``와 path 규칙은 바꾸지 않는다.
    """

    normalized: list[str] = []
    pattern = re.compile(r"^(\s*user-agent\s*:\s*)([^\s/#]+)(?:/[^\s#]+)(\s*(?:#.*)?)$", re.I)
    for line in text.splitlines():
        match = pattern.match(line)
        if match:
            normalized.append(f"{match.group(1)}{match.group(2)}{match.group(3)}")
        else:
            normalized.append(line)
    return normalized


def _header(headers: Mapping[str, str], name: str) -> str | None:
    expected = name.lower()
    for key, value in headers.items():
        if str(key).lower() == expected:
            return str(value)
    return None


def _decode_html(result: FetchResult) -> str:
    """응답이 명시한 한국 쇼핑몰 문자 인코딩을 제한적으로 존중한다.

    문자셋 오판으로 표제가 사라져도 사실 필드 누락으로만 보이기 때문에
    Content-Type과 초기 meta charset만 본다. 임의 헤리스틱·언어 감지로
    잘못된 본문을 그럴듯하게 복원하지 않는다.
    """

    candidates: list[str] = []
    content_type = _header(result.headers, "Content-Type") or ""
    header_match = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", content_type, re.I)
    if header_match:
        candidates.append(header_match.group(1))
    meta_probe = result.body[:4096].decode("ascii", errors="ignore")
    meta_match = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", meta_probe, re.I)
    if meta_match:
        candidates.append(meta_match.group(1))
    candidates.append("utf-8")

    aliases = {
        "utf8": "utf-8",
        "euc-kr": "euc_kr",
        "euckr": "euc_kr",
        "ks_c_5601-1987": "cp949",
        "windows-949": "cp949",
        "x-windows-949": "cp949",
    }
    allowed = {"utf-8", "euc_kr", "cp949"}
    for candidate in candidates:
        normalized = aliases.get(candidate.casefold(), candidate.casefold())
        if normalized not in allowed:
            continue
        try:
            return result.body.decode(normalized)
        except UnicodeDecodeError:
            continue
    return result.body.decode("utf-8", errors="replace")


def _retry_after_hours(headers: Mapping[str, str], now: datetime, default_hours: float) -> float:
    raw = _header(headers, "Retry-After")
    if not raw:
        return default_hours
    if raw.isdigit():
        return max(float(raw) / 3600.0, 1 / 60)
    try:
        retry_at = parsedate_to_datetime(raw)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max((retry_at - now).total_seconds() / 3600.0, 1 / 60)
    except (TypeError, ValueError, OverflowError):
        return default_hours


def _as_scalar(value: Any) -> str | None:
    if isinstance(value, str):
        result = _normalize_text(value)
        return result or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _walk_json(value: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        found.append(value)
        for item in value.values():
            found.extend(_walk_json(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_walk_json(item))
    return found


def _is_product_object(value: Mapping[str, Any]) -> bool:
    kind = value.get("@type")
    if isinstance(kind, str):
        return kind.lower() == "product"
    if isinstance(kind, list):
        return any(isinstance(item, str) and item.lower() == "product" for item in kind)
    return False


def _product_json_ld(text_nodes: list[str]) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    for node in text_nodes:
        if not node.startswith("__JSON_LD__:"):
            continue
        try:
            decoded = json.loads(node.removeprefix("__JSON_LD__:"))
        except json.JSONDecodeError:
            continue
        products.extend(item for item in _walk_json(decoded) if _is_product_object(item))
    return products


def _get_json_path(value: Mapping[str, Any], path: str) -> str | None:
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, Mapping):
            return None
        current = current.get(part)
    return _as_scalar(current)


def _labelled_text(text_nodes: list[str], label: str) -> str | None:
    """명시 label과 같은 텍스트 노드에서만 값을 가져와 임의 본문 수집을 막는다."""
    pattern = re.compile(
        rf"(?:^|[\[\(\s]){re.escape(label)}\s*[:：]\s*(.+)$",
        flags=re.IGNORECASE,
    )
    for node in text_nodes:
        if node.startswith("__JSON_LD__:"):
            continue
        matched = pattern.search(node)
        if matched:
            value = _normalize_text(matched.group(1))
            if value:
                return value
    return None


def _following_text(text_nodes: list[str], label: str, stop_labels: list[str]) -> str | None:
    """명시한 절 제목 다음부터 허용된 다음 절 제목 전까지만 읽는다."""
    normalized_label = _normalize_text(label).casefold()
    normalized_stops = {_normalize_text(item).casefold() for item in stop_labels}
    collecting = False
    values: list[str] = []
    for node in text_nodes:
        if node.startswith("__JSON_LD__:"):
            continue
        normalized = _normalize_text(node)
        folded = normalized.casefold()
        if not collecting:
            if folded == normalized_label:
                collecting = True
            continue
        if folded in normalized_stops:
            break
        values.append(normalized)
    result = _normalize_text(" ".join(values))
    return result or None


def _first_following_text(text_nodes: list[str], label: str) -> str | None:
    """명시 절 제목 직후의 첫 텍스트 노드 하나만 읽는다."""
    normalized_label = _normalize_text(label).casefold()
    matched_label = False
    for node in text_nodes:
        if node.startswith("__JSON_LD__:"):
            continue
        normalized = _normalize_text(node)
        if not matched_label:
            matched_label = normalized.casefold() == normalized_label
            continue
        return normalized or None
    return None


def _exact_text(text_nodes: list[str], expected: str) -> str | None:
    """manifest에서 고정한 제품명이 공개 페이지에 정확히 있을 때만 반환한다."""
    normalized_expected = _normalize_text(expected)
    for node in text_nodes:
        if node.startswith("__JSON_LD__:"):
            continue
        if _normalize_text(node) == normalized_expected:
            return normalized_expected
    return None


class PublicFactCollector:
    """정책에 맞는 공개 사실 수집과 신호별 도메인 상태를 관리한다."""

    def __init__(
        self,
        policy: Mapping[str, Any],
        *,
        state_path: Path,
        session: SessionLike | None = None,
        now: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        positive_jitter: Callable[[float], float] = lambda maximum: random.uniform(0, maximum),
        resolve_host: Callable[[str], list[str]] = _resolve_host,
    ) -> None:
        self.policy = dict(policy)
        self.runner = self.policy["branching_policy"]["automation_runner"]
        self.limits = self.policy["branching_policy"]["collection_limits"]
        self.state_path = state_path
        self.now = now
        self.monotonic = monotonic
        self.sleep = sleep
        self.positive_jitter = positive_jitter
        self.resolve_host = resolve_host
        if session is None:
            default_session = requests.Session()
            # 환경 프록시를 의도치 않게 사용하지 않는다. 이 도구는 proxy/IP 회전을 지원하지 않는다.
            default_session.trust_env = False
            self.session: SessionLike = default_session
        else:
            self.session = session
        self._last_request_at: dict[str, float] = {}
        self._robots_cache: dict[str, dict[str, Any]] = {}
        self._transaction: CollectionStateTransaction | None = None

    @contextmanager
    def group_transaction(self, domain: str) -> Iterator[None]:
        """네트워크/대기는 같은 서비스만 직렬화한다. 한 인스턴스는 한 worker 전용이다."""
        if self._transaction is not None:
            raise CollectionPolicyError("collector instance의 중첩/동시 transaction은 허용하지 않습니다.")
        with collection_group_lock(self.state_path, domain):
            transaction = CollectionStateTransaction(self.state_path, domain)
            self._transaction = transaction
            self._last_request_at.clear()
            try:
                yield
                transaction.save(transaction.state)
            finally:
                self._transaction = None

    def _state(self) -> dict[str, Any]:
        if self._transaction is None:
            raise CollectionPolicyError("상태 접근에는 group_transaction이 필요합니다.")
        state = self._transaction.state
        state["version"] = 2
        # v1의 무기한 stopped는 원인을 잃지 않고 사람 검토 상태로 보수 이전한다.
        for name in collection_group_members(self._transaction.domain, state):
            domain_state = state["domains"].get(name, {})
            if domain_state.get("status") == "stopped":
                domain_state["status"] = "review_required"
                domain_state["migrated_from"] = "v1_stopped"
        return state

    def _save_state(self, state: Mapping[str, Any]) -> None:
        if self._transaction is None:
            raise CollectionPolicyError("상태 저장에는 group_transaction이 필요합니다.")
        self._transaction.save(state)

    def _event(self, state: dict[str, Any], domain: str, event: str, **details: Any) -> None:
        state["events"].append(
            {"at": self.now().isoformat(), "domain": domain, "event": event, **details}
        )
        # 운영 신호만 보존한다. 응답 본문·제품 내용·개인정보는 상태 파일에 남기지 않는다.
        # 다른 worker의 사건을 잃지 않도록 append-only로 병합한다. 보관 압축은
        # 요청 경로 밖에서 명시적으로 수행해야 하며 여기서 잘라내지 않는다.

    def _domain_state(self, state: dict[str, Any], domain: str) -> dict[str, Any]:
        return state["domains"].setdefault(
            domain,
            {"status": "active", "rate_multiplier": 1.0, "signals": {}},
        )

    def _set_domain_status(
        self,
        state: dict[str, Any],
        domain: str,
        status: str,
        reason: str,
        *,
        resume_at: datetime | None = None,
    ) -> None:
        domain_state = self._domain_state(state, domain)
        domain_state.update(
            {
                "status": status,
                "reason": reason,
                "updated_at": self.now().isoformat(),
            }
        )
        if resume_at is None:
            domain_state.pop("resume_at", None)
        else:
            domain_state["resume_at"] = resume_at.isoformat()
        self._event(
            state,
            domain,
            "domain_status_changed",
            status=status,
            reason=reason,
            resume_at=domain_state.get("resume_at"),
        )

    def _cooldown(self, state: dict[str, Any], domain: str, reason: str, hours: float) -> None:
        self._set_domain_status(
            state,
            domain,
            "cooldown",
            reason,
            resume_at=self.now() + timedelta(hours=hours),
        )

    def _availability(self, state: dict[str, Any], domain: str) -> str:
        availability = "active"
        severity = {"active": 0, "cooldown": 1, "review_required": 2, "stopped": 2}
        for alias in sorted(collection_group_members(domain, state)):
            if alias != domain and alias not in state["domains"]:
                continue
            status = self._host_availability(state, alias)
            if severity[status] > severity[availability]:
                availability = status
        return availability

    def _host_availability(self, state: dict[str, Any], domain: str) -> str:
        domain_state = self._domain_state(state, domain)
        if domain_state.get("status") != "cooldown":
            return str(domain_state.get("status", "active"))
        resume_at_raw = domain_state.get("resume_at")
        try:
            resume_at = datetime.fromisoformat(str(resume_at_raw))
        except ValueError:
            self._set_domain_status(state, domain, "review_required", "invalid_cooldown_state")
            return "review_required"
        if self.now() < resume_at:
            return "cooldown"
        previous_reason = str(domain_state.get("reason", "cooldown_elapsed"))
        self._set_domain_status(state, domain, "active", f"resumed_after:{previous_reason}")
        return "active"

    def _record_signal(
        self,
        state: dict[str, Any],
        domain: str,
        signal: str,
        *,
        window_days: int,
    ) -> int:
        domain_state = self._domain_state(state, domain)
        signals = domain_state.setdefault("signals", {})
        record = signals.setdefault(signal, {"count": 0, "last_at": None})
        previous_raw = record.get("last_at")
        previous: datetime | None = None
        if previous_raw:
            try:
                previous = datetime.fromisoformat(str(previous_raw))
            except ValueError:
                previous = None
        if previous is None or self.now() - previous > timedelta(days=window_days):
            record["count"] = 0
        record["count"] = int(record.get("count", 0)) + 1
        record["last_at"] = self.now().isoformat()
        # Host가 바뀌어도 같은 사이트의 반복 challenge/429 이력을 잊지 않는다.
        count = 0
        for alias in collection_group_members(domain, state):
            prior = state["domains"].get(alias, {}).get("signals", {}).get(signal, {})
            if prior.get("last_at") and self.now() - datetime.fromisoformat(str(prior["last_at"])) <= timedelta(days=window_days):
                count += int(prior.get("count", 0))
        return count

    def _consume_request_budget(self, state: dict[str, Any], domain: str) -> bool:
        today = self.now().date().isoformat()
        daily = state["daily_requests"].setdefault(today, {})
        used = sum(int(daily.get(alias, 0)) for alias in collection_group_members(domain, state))
        if used >= int(self.limits["daily_request_cap_per_domain"]):
            self._event(state, domain, "daily_cap_reached", used=used)
            return False
        daily[domain] = int(daily.get(domain, 0)) + 1
        return True

    def _request_budget_available(self, state: dict[str, Any], domain: str) -> bool:
        daily = state["daily_requests"].get(self.now().date().isoformat(), {})
        used = sum(int(daily.get(alias, 0)) for alias in collection_group_members(domain, state))
        if used >= int(self.limits["daily_request_cap_per_domain"]):
            self._event(state, domain, "daily_cap_reached", used=used)
            return False
        return True

    def _wait_for_domain_interval(self, state: dict[str, Any], domain: str) -> None:
        domain_state = self._domain_state(state, domain)
        records = [state["domains"].get(alias, {}) for alias in collection_group_members(domain, state)]
        multiplier = max(float(record.get("rate_multiplier", 1.0)) for record in records)
        interval = float(self.limits["minimum_interval_seconds"]) * multiplier
        jitter_max = float(self.limits["positive_jitter_seconds_max"])
        jitter = float(self.positive_jitter(jitter_max))
        if jitter < 0 or jitter > jitter_max:
            raise CollectionPolicyError("positive_jitter는 0과 정책 상한 사이여야 합니다.")
        elapsed = float("inf")
        timestamps = [datetime.fromisoformat(str(record["last_request_at"])) for record in records if record.get("last_request_at")]
        if timestamps:
            elapsed = max(0.0, (self.now() - max(timestamps)).total_seconds())
        if elapsed != float("inf"):
            delay = interval + jitter - elapsed
            if delay > 0:
                self.sleep(delay)
        self._last_request_at[domain] = self.monotonic()
        domain_state["last_request_at"] = self.now().isoformat()

    def _fetch(
        self,
        state: dict[str, Any],
        domain: str,
        url: str,
        *,
        purpose: str = "product",
        accept: str = "text/html,application/xhtml+xml",
    ) -> FetchResult | None:
        if not self._request_budget_available(state, domain):
            return None
        self._wait_for_domain_interval(state, domain)
        # 사이트 간 대기는 독립이며 실제 I/O만 전역 slot 상한을 공유한다. daily
        # 재확인 worker까지 같은 slot을 쓰므로 여러 프로그램을 켜도 상한은 늘지 않는다.
        with collection_network_slot(self.state_path, sleep=self.sleep):
            return self._fetch_in_network_slot(state, domain, url, purpose=purpose, accept=accept)

    def _fetch_in_network_slot(
        self,
        state: dict[str, Any],
        domain: str,
        url: str,
        *,
        purpose: str,
        accept: str,
    ) -> FetchResult | None:
        # 간격/slot 대기 중 UTC 자정이 지나면 실제 요청일의 예산으로 집계한다.
        if not self._consume_request_budget(state, domain):
            return None
        self._domain_state(state, domain)["last_request_at"] = self.now().isoformat()
        self._last_request_at[domain] = self.monotonic()
        # 요청 중 프로세스가 종료되어도 다음 프로세스가 간격/예산을 잊지 않게
        # 네트워크 진입 전에 공유 상태에 요청 예약을 기록한다.
        self._save_state(state)
        started = self.monotonic()
        response: ResponseLike | None = None
        try:
            # Re-resolve immediately before every robots/product request. This
            # blocks literal and DNS-resolved private, loopback and link-local
            # destinations while redirects remain disabled.
            request_host = urlparse(url).hostname or ""
            if request_host.casefold() != domain.casefold():
                raise CollectionPolicyError(
                    "검증한 도메인과 실제 요청 도메인이 다릅니다."
                )
            _require_public_resolution(
                request_host, self.resolve_host(request_host)
            )
            response = self.session.get(
                url,
                headers={
                    "User-Agent": self.runner["user_agent"],
                    # HTTP From은 운영 주체가 연락 가능한 주소를 기계적으로 드러낸다.
                    # Referer 위장이나 브라우저 UA 모방 없이 고정 식별자를 유지한다.
                    "From": self.runner["contact_email"],
                    "Accept": accept,
                    "Accept-Language": "ko-KR,ko;q=0.9",
                },
                timeout=float(self.runner["request_timeout_seconds"]),
                allow_redirects=bool(self.runner["follow_redirects"]),
                stream=True,
            )
            chunks: list[bytes] = []
            total = 0
            maximum = int(self.runner["max_response_bytes"])
            for chunk in response.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > maximum:
                    self._event(
                        state,
                        domain,
                        "response_size_limit_exceeded",
                        purpose=purpose,
                        maximum=maximum,
                    )
                    return None
                chunks.append(bytes(chunk))
            content_type = str(response.headers.get("Content-Type", "")).split(";", 1)[0].lower()
            return FetchResult(
                status_code=int(response.status_code),
                content_type=content_type,
                headers=dict(response.headers),
                body=b"".join(chunks),
                elapsed_seconds=self.monotonic() - started,
            )
        except CollectionPolicyError as exc:
            if not _is_temporary_dns_resolution_error(exc):
                raise
            # DNS failure happens before requests can raise ConnectionError.
            # Record it through the same bounded, timed path as other offline
            # transport failures; do not convert it into a source-policy pause.
            self._event(
                state,
                domain,
                "transport_unavailable",
                purpose=purpose,
                error_type=type(exc).__name__,
                transport_stage="dns_resolution",
            )
            self._record_signal(
                state,
                domain,
                "transport_unavailable",
                window_days=int(self.runner["temporary_error_window_days"]),
            )
            self._cooldown(
                state,
                domain,
                "transport_unavailable",
                float(self.runner["transport_unavailable_cooldown_hours"]),
            )
            return None
        except requests.RequestException as exc:
            # DNS failure, no route, refused connection and connect timeout can
            # happen because the Mac woke before networking was ready. They are
            # not HTTP access-rejection evidence and must not accumulate toward
            # a permanent per-domain review state.
            transport_unavailable = isinstance(
                exc, (requests.ConnectionError, requests.ConnectTimeout)
            )
            event = "transport_unavailable" if transport_unavailable else "request_error"
            self._event(
                state,
                domain,
                event,
                purpose=purpose,
                error_type=type(exc).__name__,
            )
            if transport_unavailable:
                self._record_signal(
                    state,
                    domain,
                    "transport_unavailable",
                    window_days=int(self.runner["temporary_error_window_days"]),
                )
                self._cooldown(
                    state,
                    domain,
                    "transport_unavailable",
                    float(self.runner["transport_unavailable_cooldown_hours"]),
                )
            elif purpose in {"product", "discovery"}:
                count = self._record_signal(
                    state,
                    domain,
                    "request_error",
                    window_days=int(self.runner["temporary_error_window_days"]),
                )
                if count >= int(self.runner["temporary_error_review_after_count"]):
                    self._set_domain_status(
                        state, domain, "review_required", "repeated_request_error"
                    )
                else:
                    hours = (
                        float(self.runner["repeated_temporary_error_cooldown_hours"])
                        if count > 1
                        else float(self.runner["temporary_error_cooldown_hours"])
                    )
                    self._cooldown(state, domain, "request_error", hours)
            return None
        finally:
            if response is not None:
                response.close()

    def _handle_response_signal(
        self,
        state: dict[str, Any],
        domain: str,
        result: FetchResult,
        *,
        url: str,
        require_html_content_type: bool = True,
    ) -> str | None:
        if 300 <= result.status_code < 400:
            self._event(state, domain, "redirect_requires_manifest_update", status=result.status_code)
            return "unexpected_redirect"
        if result.status_code in {401, 403, 407}:
            self._set_domain_status(
                state, domain, "review_required", "login_or_access_rejection"
            )
            return "login_or_access_rejection"
        if result.status_code == 429:
            count = self._record_signal(
                state,
                domain,
                "rate_limit",
                window_days=int(self.runner["rate_limit_repeat_window_days"]),
            )
            cooldown_hours = _retry_after_hours(
                result.headers,
                self.now(),
                float(self.runner["rate_limit_default_cooldown_hours"]),
            )
            domain_state = self._domain_state(state, domain)
            domain_state["rate_multiplier"] = min(
                float(domain_state.get("rate_multiplier", 1.0)) * 2,
                float(self.runner["maximum_rate_multiplier"]),
            )
            if count >= int(self.runner["rate_limit_review_after_count"]):
                self._set_domain_status(state, domain, "review_required", "repeated_HTTP_429")
                return "repeated_HTTP_429"
            self._cooldown(state, domain, "HTTP_429", cooldown_hours)
            return "HTTP_429"
        if result.status_code >= 500:
            errors = self._record_signal(
                state,
                domain,
                "server_error",
                window_days=int(self.runner["temporary_error_window_days"]),
            )
            self._event(state, domain, "server_error", status=result.status_code, count=errors)
            if errors >= int(self.runner["temporary_error_review_after_count"]):
                self._set_domain_status(state, domain, "review_required", "repeated_server_error")
            else:
                hours = (
                    float(self.runner["repeated_temporary_error_cooldown_hours"])
                    if errors > 1
                    else float(self.runner["temporary_error_cooldown_hours"])
                )
                self._cooldown(state, domain, "server_error", hours)
            return "server_error"
        if result.status_code < 200 or result.status_code >= 300:
            self._event(state, domain, "unexpected_http_status", status=result.status_code, url=url)
            return "unexpected_http_status"

        domain_state = self._domain_state(state, domain)
        if result.elapsed_seconds >= float(self.runner["material_latency_seconds"]):
            slow = self._record_signal(
                state,
                domain,
                "material_latency",
                window_days=int(self.runner["temporary_error_window_days"]),
            )
            self._event(state, domain, "material_latency", seconds=result.elapsed_seconds, count=slow)
            if slow >= int(self.runner["repeated_material_latency_stop_count"]):
                domain_state["rate_multiplier"] = min(
                    float(domain_state.get("rate_multiplier", 1.0)) * 2,
                    float(self.runner["maximum_rate_multiplier"]),
                )
                self._cooldown(
                    state,
                    domain,
                    "repeated_material_latency",
                    float(self.runner["repeated_temporary_error_cooldown_hours"]),
                )
                return "repeated_material_latency"

        if require_html_content_type and result.content_type not in set(self.runner["allowed_content_types"]):
            self._event(state, domain, "unexpected_content_type", content_type=result.content_type)
            return "unexpected_content_type"
        text = _decode_html(result)
        lowered = text.lower()
        challenge_header = (_header(result.headers, "cf-mitigated") or "").lower()
        challenge = challenge_header == "challenge" or any(
            str(marker).lower() in lowered for marker in self.runner["challenge_page_markers"]
        )
        if challenge:
            count = self._record_signal(
                state,
                domain,
                "challenge",
                window_days=int(self.runner["challenge_repeat_window_days"]),
            )
            if count >= int(self.runner["challenge_review_after_count"]):
                self._set_domain_status(state, domain, "review_required", "repeated_challenge")
                return "repeated_challenge"
            self._cooldown(
                state,
                domain,
                "challenge_detected",
                float(self.runner["challenge_cooldown_hours"]),
            )
            return "challenge_detected"
        for marker in self.runner["access_rejection_text_markers"]:
            if str(marker).lower() in lowered:
                self._set_domain_status(
                    state, domain, "review_required", "explicit_access_rejection"
                )
                return "explicit_access_rejection"
        return None

    def _check_robots(self, state: dict[str, Any], url: str, domain: str) -> tuple[bool, str]:
        cached = self._robots_cache.get(domain)
        if cached is not None:
            return bool(cached["allowed"]), str(cached["status"])

        result = self._fetch(state, domain, _robots_url(url), purpose="robots")
        if result is None:
            availability = self._availability(state, domain)
            if availability != "active":
                status = f"robots_fetch_deferred_{availability}"
                self._robots_cache[domain] = {"allowed": False, "status": status}
                return False, status
            status = "robots_fetch_failed_recorded"
            self._robots_cache[domain] = {"allowed": True, "status": status}
            return True, status
        if result.status_code == 404:
            self._robots_cache[domain] = {"allowed": True, "status": "robots_not_present"}
            return True, "robots_not_present"
        if result.status_code != 200:
            status = f"robots_http_{result.status_code}_recorded"
            self._robots_cache[domain] = {"allowed": True, "status": status}
            return True, status
        robots = RobotFileParser()
        robots.set_url(_robots_url(url))
        robots.parse(_normalized_robots_lines(result.body.decode("utf-8", errors="replace")))
        robots_allows = robots.can_fetch(_robots_agent(str(self.runner["user_agent"])), url)
        status = "robots_allowed" if robots_allows else "robots_disallow_recorded"
        self._event(state, domain, "robots_observed", status=status)
        # 운영자 결정상 robots.txt는 provenance 신호로 기록하되 접근 허가나
        # 차단 상태의 근거로 사용하지 않는다. HTTP 거부 신호는 제품 요청에서 별도로 처리한다.
        self._robots_cache[domain] = {"allowed": True, "status": status}
        return True, status

    def _validate_job(self, job: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
        required = set(self.runner["required_manifest_fields"])
        missing = required - set(job)
        if missing:
            raise CollectionPolicyError(f"manifest job에 필수 필드가 없습니다: {sorted(missing)}")
        if not isinstance(job.get("fact_extractors"), Mapping) or not job["fact_extractors"]:
            raise CollectionPolicyError("fact_extractors는 비어 있지 않은 객체여야 합니다.")
        self._validate_extractors(job["fact_extractors"])
        if not isinstance(job.get("product_version_hint"), str) or not job["product_version_hint"].strip():
            raise CollectionPolicyError("product_version_hint는 비어 있을 수 없습니다.")
        related = job.get("related_product_ids")
        if related is not None and (
            not isinstance(related, list)
            or not related
            or not all(isinstance(item, str) and item.strip() for item in related)
            or job["product_id"] not in related
        ):
            raise CollectionPolicyError("related_product_ids는 대표 product_id를 포함한 문자열 배열이어야 합니다.")
        schemes = set(self.runner["allowed_url_schemes"])
        rule = _source_rule(self.policy, str(job["source_rule_id"]))
        domain = _domain(str(job["url"]), schemes, allow_query=True)
        _validate_source_query(str(job["url"]), rule)
        _domain(str(job["terms_url"]), schemes)
        if rule.get("automated_collection_allowed") is not True:
            raise CollectionPolicyError(f"자동수집이 허용되지 않은 source_rule_id: {job['source_rule_id']}")
        matched_domains = {str(item).lower() for item in rule.get("match_domains", [])}
        if matched_domains and domain not in matched_domains:
            raise CollectionPolicyError("manifest URL의 도메인이 source rule의 허용 도메인과 다릅니다.")
        return rule, domain

    def _validate_extractors(self, extractors: Mapping[str, Any]) -> None:
        contract = self.runner["field_extraction"]
        allowed_fact_fields = set(self.policy["branching_policy"]["allowed_fact_fields"])
        for field, specification in extractors.items():
            if field not in allowed_fact_fields or field not in contract:
                raise CollectionPolicyError(f"허용되지 않은 사실 필드 추출 요청: {field}")
            if not isinstance(specification, Mapping):
                raise CollectionPolicyError(f"{field} extractor는 객체여야 합니다.")
            field_policy = contract[field]
            kind = specification.get("kind")
            if kind not in field_policy["allowed_kinds"]:
                raise CollectionPolicyError(f"{field}에 허용되지 않은 extractor kind: {kind}")
            if kind == "json_ld_path" and specification.get("path") not in field_policy[
                "allowed_json_ld_paths"
            ]:
                raise CollectionPolicyError(
                    f"{field}에 허용되지 않은 JSON-LD path: {specification.get('path')}"
                )
            if kind == "labelled_text" and specification.get("label") not in field_policy[
                "allowed_labels"
            ]:
                raise CollectionPolicyError(
                    f"{field}에 허용되지 않은 label: {specification.get('label')}"
                )
            if kind == "following_text":
                if specification.get("label") not in field_policy["allowed_labels"]:
                    raise CollectionPolicyError(
                        f"{field}에 허용되지 않은 label: {specification.get('label')}"
                    )
                stop_labels = specification.get("stop_labels")
                allowed_stops = set(field_policy.get("allowed_stop_labels", []))
                if (
                    not isinstance(stop_labels, list)
                    or not stop_labels
                    or not all(isinstance(item, str) and item in allowed_stops for item in stop_labels)
                ):
                    raise CollectionPolicyError(f"{field}의 stop_labels가 허용 범위를 벗어났습니다.")
            if kind == "first_following_text" and specification.get("label") not in field_policy[
                "allowed_labels"
            ]:
                raise CollectionPolicyError(
                    f"{field}에 허용되지 않은 label: {specification.get('label')}"
                )
            if kind == "exact_text":
                expected = specification.get("value")
                if (
                    field != "product_name"
                    or not isinstance(expected, str)
                    or not expected.strip()
                    or len(_normalize_text(expected)) > int(field_policy["max_characters"])
                ):
                    raise CollectionPolicyError("product_name exact_text에는 제한 내의 고정 문자열이 필요합니다.")

    def _extract_facts(self, html: str, extractors: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
        parser = _DocumentParser()
        parser.feed(html)
        parser.close()
        json_products = _product_json_ld(parser.text_nodes)
        facts: dict[str, str] = {}
        warnings: list[str] = []
        contract = self.runner["field_extraction"]
        self._validate_extractors(extractors)

        for field, specification in extractors.items():
            field_policy = contract[field]
            kind = specification.get("kind")
            value: str | None = None
            if kind == "json_ld_path":
                path = specification.get("path")
                for product in json_products:
                    value = _get_json_path(product, str(path))
                    if value:
                        break
            elif kind == "labelled_text":
                label = specification.get("label")
                value = _labelled_text(parser.text_nodes, str(label))
            elif kind == "following_text":
                value = _following_text(
                    parser.text_nodes,
                    str(specification.get("label")),
                    [str(item) for item in specification.get("stop_labels", [])],
                )
            elif kind == "first_following_text":
                value = _first_following_text(parser.text_nodes, str(specification.get("label")))
            elif kind == "exact_text":
                value = _exact_text(parser.text_nodes, str(specification.get("value")))
            else:  # 정책 검증 후 방어적 분기
                raise CollectionPolicyError(f"지원하지 않는 extractor kind: {kind}")

            if value is None:
                warnings.append(f"{field}:not_found")
                continue
            normalized = _normalize_text(value)
            if len(normalized) > int(field_policy["max_characters"]):
                warnings.append(f"{field}:over_max_characters")
                continue
            facts[field] = normalized
        return facts, warnings

    def collect(self, manifest: Mapping[str, Any]) -> dict[str, Any]:
        if manifest.get("version") != 1 or not isinstance(manifest.get("jobs"), list):
            raise CollectionPolicyError("manifest는 version=1과 jobs 배열을 가져야 합니다.")
        results: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        for raw_job in manifest["jobs"]:
            if not isinstance(raw_job, Mapping):
                raise CollectionPolicyError("manifest jobs의 각 항목은 객체여야 합니다.")
            _, domain = self._validate_job(raw_job)
            # 한 manifest가 여러 사이트를 포함해도 한 번에 하나의 그룹 lease만
            # 보유한다. 별도 worker들은 이 사이에 독립 사이트를 병렬 수집한다.
            with self.group_transaction(domain):
                batch = self._collect_locked({"version": 1, "jobs": [raw_job]})
            results.extend(batch["results"])
            candidates.extend(batch["candidates"])
        return {
            "generated_at": self.now().isoformat(),
            "policy_version": self.policy["version"],
            "manifest_sha256": _json_hash(manifest),
            "results": results,
            "candidates": candidates,
            "automatic_catalog_write_performed": False,
            "automatic_recommendation_eligibility_granted": False,
            "network_identity_strategy": self.runner["network_identity_strategy"],
        }

    def _collect_locked(self, manifest: Mapping[str, Any]) -> dict[str, Any]:
        if manifest.get("version") != 1 or not isinstance(manifest.get("jobs"), list):
            raise CollectionPolicyError("manifest는 version=1과 jobs 배열을 가져야 합니다.")
        if self.runner["automatic_catalog_write_allowed"] or self.runner[
            "automatic_recommendation_eligibility_allowed"
        ]:
            raise CollectionPolicyError("자동 catalog write 또는 추천 자격 부여는 정책상 허용되지 않습니다.")

        state = self._state()
        results: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        required_facts = set(self.runner["required_extracted_fields"])

        for raw_job in manifest["jobs"]:
            if not isinstance(raw_job, Mapping):
                raise CollectionPolicyError("manifest jobs의 각 항목은 객체여야 합니다.")
            job = dict(raw_job)
            rule, domain = self._validate_job(job)
            availability = self._availability(state, domain)
            if availability != "active":
                blockers = [state["domains"][name] for name in sorted(collection_group_members(domain, state)) if state["domains"].get(name, {}).get("status") == availability]
                domain_state = blockers[0]
                results.append(
                    {
                        "job_id": job["job_id"],
                        "status": f"deferred_domain_{availability}",
                        "domain": domain,
                        "collection_group": collection_group(domain),
                        "reason": domain_state.get("reason"),
                        "resume_at": domain_state.get("resume_at"),
                    }
                )
                continue

            robots_allowed, robots_status = self._check_robots(state, str(job["url"]), domain)
            if not robots_allowed:
                results.append(
                    {
                        "job_id": job["job_id"],
                        "status": "robots_observation_failed",
                        "domain": domain,
                        "robots_status": robots_status,
                    }
                )
                self._save_state(state)
                continue

            fetched = self._fetch(state, domain, str(job["url"]))
            if fetched is None:
                domain_state = self._domain_state(state, domain)
                results.append(
                    {
                        "job_id": job["job_id"],
                        "status": "fetch_not_completed",
                        "domain": domain,
                        "domain_status": domain_state.get("status"),
                        "resume_at": domain_state.get("resume_at"),
                    }
                )
                self._save_state(state)
                continue
            signal = self._handle_response_signal(state, domain, fetched, url=str(job["url"]))
            if signal is not None:
                results.append(
                    {
                        "job_id": job["job_id"],
                        "status": "rejected_or_unusable",
                        "domain": domain,
                        "reason": signal,
                        "http_status": fetched.status_code,
                    }
                )
                self._save_state(state)
                continue

            facts, warnings = self._extract_facts(_decode_html(fetched), job["fact_extractors"])
            missing = sorted(required_facts - set(facts))
            if missing:
                results.append(
                    {
                        "job_id": job["job_id"],
                        "status": "captured_but_required_facts_missing",
                        "domain": domain,
                        "missing_fields": missing,
                        "warnings": warnings,
                    }
                )
                self._save_state(state)
                continue

            # 라벨 뒤에 ``상세페이지 참고`` 같은 자리표시자가 있으면 필드 존재만으로
            # 성공 처리해서는 안 된다. 이 검사는 owner 검증을 대신하지 않고, 명백한
            # 가짜 후보가 검토 큐의 정상 전성분처럼 섞이는 것만 fail-closed로 막는다.
            fact_validation_errors = list(
                validate_full_ingredients(
                    facts["full_ingredients"],
                    self.runner["field_extraction"]["full_ingredients"].get(
                        "fact_validation", {}
                    ),
                )
            )
            if fact_validation_errors:
                results.append(
                    {
                        "job_id": job["job_id"],
                        "status": "captured_but_fact_validation_failed",
                        "domain": domain,
                        "fact_validation_errors": fact_validation_errors,
                        "warnings": warnings,
                    }
                )
                self._event(
                    state,
                    domain,
                    "fact_validation_failed",
                    job_id=job["job_id"],
                    errors=fact_validation_errors,
                )
                self._save_state(state)
                continue

            obtained_at = self.now().isoformat()
            normalized_ingredients = re.sub(r"\s+", "", facts["full_ingredients"])
            candidate = {
                "job_id": job["job_id"],
                "product_id": job["product_id"],
                "related_product_ids": job.get("related_product_ids", [job["product_id"]]),
                "ingredient_version_id": None,
                "ingredient_source_type": rule["ingredient_source_type"],
                "ingredient_source_name": job["source_name"],
                "ingredient_source_url": job["url"],
                "terms_url": job["terms_url"],
                "robots_url": _robots_url(str(job["url"])),
                "robots_status": robots_status,
                "source_access_method": self.runner["source_access_method"],
                "source_obtained_at": obtained_at,
                "source_verified_at": None,
                "source_verified_by": None,
                "source_confidence": "unverified_automation_candidate",
                "ingredient_status": rule["ingredient_status"],
                "legal_source_status": rule["legal_source_status"],
                "operational_use_status": rule["operational_use_status"],
                "product_version_hint": job["product_version_hint"],
                "facts": facts,
                "raw_ingredient_text": facts["full_ingredients"],
                "normalized_ingredient_hash": hashlib.sha256(
                    normalized_ingredients.encode("utf-8")
                ).hexdigest(),
                "response_body_sha256": hashlib.sha256(fetched.body).hexdigest(),
                "response_bytes": len(fetched.body),
                "response_elapsed_seconds": round(fetched.elapsed_seconds, 6),
                "owner_verified": False,
                "recommendation_eligible": False,
                "catalog_write_performed": False,
                "warnings": warnings,
            }
            candidates.append(candidate)
            results.append({"job_id": job["job_id"], "status": "candidate_created", "domain": domain})
            self._event(state, domain, "candidate_created", job_id=job["job_id"])
            self._save_state(state)

        self._save_state(state)
        return {
            "generated_at": self.now().isoformat(),
            "policy_version": self.policy["version"],
            "manifest_sha256": _json_hash(manifest),
            "results": results,
            "candidates": candidates,
            "automatic_catalog_write_performed": False,
            "automatic_recommendation_eligibility_granted": False,
            "network_identity_strategy": self.runner["network_identity_strategy"],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="운영자 작성 대상·약관·버전 manifest JSON")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE, help="도메인 중지·일일 상한 상태 JSON")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="검토 후보 결과 JSON")
    args = parser.parse_args(argv)

    manifest = _read_json(args.manifest, {})
    collector = PublicFactCollector(config_loader.load("ingredient_source_policy"), state_path=args.state)
    result = collector.collect(manifest)
    _atomic_write_json(args.output, result)
    print(f"수집 결과 {len(result['results'])}건 · 검토 후보 {len(result['candidates'])}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
