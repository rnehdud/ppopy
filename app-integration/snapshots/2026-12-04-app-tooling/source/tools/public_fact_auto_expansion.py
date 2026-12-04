"""공식몰별 canary 품질 게이트 뒤 공개 사실정보 수집 범위를 자동 확대한다.

이 워커는 sitemap 또는 명시된 공식 상품목록에서 URL만 발견한다. 제품명·전성분
후보는 기존 저빈도 수집기로 만들고 build/ 아래에만 저장한다. owner 검증, catalog
write, 추천 자격 부여, 모델/API 호출은 수행하지 않는다.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import parse_qs, urlencode, unquote, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

import requests

from skin_engine import config_loader
from tools.public_fact_collector import PublicFactCollector


ROOT = Path(__file__).resolve().parents[1]
_STOP_REQUESTED = False


class SourceStopped(RuntimeError):
    """거부·차단·응답 이상으로 현재 공식 출처 확대를 중단한다."""


class WorkerStopped(RuntimeError):
    """운영자의 stop 요청으로 워커를 종료한다."""


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "a":
            return
        for name, value in attrs:
            if name.casefold() == "href" and value:
                self.links.append(value.strip())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _resolve(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def _read_object(path: Path, *, missing_ok: bool = False) -> dict[str, Any]:
    if missing_ok and not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON 객체가 필요합니다: {path}")
    return value


def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None


def _alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _acquire_pid(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _pid(path)
    if _alive(existing) and existing != os.getpid():
        raise RuntimeError(f"auto expansion worker가 이미 실행 중입니다: pid={existing}")
    if path.exists():
        path.unlink()
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(f"{os.getpid()}\n")


def _release_pid(path: Path) -> None:
    if _pid(path) == os.getpid():
        path.unlink()


def _request_stop(_signum: int, _frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def _should_stop(stop_path: Path) -> bool:
    return _STOP_REQUESTED or stop_path.exists()


def _interruptible_sleep(seconds: float, stop_path: Path, *, quantum: float = 5.0) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        if _should_stop(stop_path):
            raise WorkerStopped("stop requested")
        time.sleep(min(quantum, deadline - time.monotonic()))


def _source_by_id(config: Mapping[str, Any], source_id: str) -> Mapping[str, Any]:
    for source in config["sources"]:
        if source.get("id") == source_id:
            return source
    raise KeyError(source_id)


def _identity_from_url(url: str, source: Mapping[str, Any]) -> str | None:
    parsed = urlparse(url)
    query_key = source.get("identity_query_key")
    if isinstance(query_key, str):
        values = parse_qs(parsed.query).get(query_key, [])
        if len(values) == 1 and re.fullmatch(r"[0-9]{1,12}", values[0]):
            return values[0]
    pattern = source.get("identity_pattern")
    if isinstance(pattern, str):
        matched = re.search(pattern, url)
        if matched:
            return matched.group(1)
    # 기존 정본 URL은 category segment가 없는 짧은 Cafe24 URL일 수 있다.
    parts = [part for part in parsed.path.split("/") if part]
    if parts and re.fullmatch(r"[0-9]{1,12}", parts[-1]):
        return parts[-1]
    return None


def normalize_product_url(
    raw_url: str,
    *,
    discovery_url: str,
    source: Mapping[str, Any],
) -> tuple[str, str] | None:
    """명시된 공식 host·query·정규식 안의 상품 URL만 정규화한다."""

    absolute = urljoin(discovery_url, raw_url)
    parsed = urlparse(absolute)
    canonical_host = str(source["canonical_host"]).casefold()
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").casefold() != canonical_host:
        return None
    if any(
        str(marker).casefold() in unquote(absolute).casefold()
        for marker in source.get("excluded_url_markers", [])
    ):
        return None

    # 공식 HTML에서 관측한 Cafe24 단품 path의 ID만 추출해 같은 host의
    # 명시 canonical URL로 통일한다. ID 추측/다른 host/임의 query 생성 금지.
    template = source.get("canonical_product_url_template")
    if template and source.get("path_identity_pattern"):
        matched = re.fullmatch(str(source["path_identity_pattern"]), parsed.path)
        if matched and re.fullmatch(r"[0-9]{1,12}", matched.group(1)):
            canonical = urlparse(str(template).format(identity=matched.group(1)))
            if canonical.scheme != "https" or canonical.hostname != canonical_host or canonical.username or canonical.password:
                return None
            parsed = canonical

    allowed_query_keys = [str(item) for item in source.get("canonical_query_keys", [])]
    parsed_query = parse_qs(parsed.query, keep_blank_values=True)
    normalized_pairs: list[tuple[str, str]] = []
    for key in allowed_query_keys:
        values = parsed_query.get(key, [])
        if len(values) != 1 or not values[0]:
            return None
        normalized_pairs.append((key, values[0]))
    normalized = urlunparse(
        (
            str(source["canonical_scheme"]),
            canonical_host,
            parsed.path,
            "",
            urlencode(normalized_pairs),
            "",
        )
    )
    if re.fullmatch(str(source["allowed_product_url_pattern"]), normalized) is None:
        return None
    identity = _identity_from_url(normalized, source)
    if identity is None:
        return None
    return normalized, identity


def _xml_locations(body: bytes) -> list[str]:
    root = ElementTree.fromstring(body)
    return [
        (node.text or "").strip()
        for node in root.iter()
        if node.tag.rsplit("}", 1)[-1] == "loc" and (node.text or "").strip()
    ]


def _html_links(body: bytes, content_type: str) -> list[str]:
    charset = "utf-8"
    matched = re.search(r"charset\s*=\s*([A-Za-z0-9._-]+)", content_type, re.I)
    if matched and matched.group(1).casefold() in {"euc-kr", "euc_kr", "cp949"}:
        charset = "cp949"
    parser = _LinkParser()
    parser.feed(body.decode(charset, errors="replace"))
    parser.close()
    return parser.links


@dataclass(frozen=True)
class DiscoveryResponse:
    body: bytes
    content_type: str
    http_status: int
    body_sha256: str


class DiscoveryFetcher:
    """collector와 같은 상태 파일·고정 식별·도메인 간격을 쓰는 URL 발견기."""

    def __init__(self, policy: Mapping[str, Any], state_path: Path, stop_path: Path) -> None:
        self.policy = policy
        self.runner = policy["branching_policy"]["automation_runner"]
        self.limits = policy["branching_policy"]["collection_limits"]
        self.state_path = state_path
        self.stop_path = stop_path
        self.session = requests.Session()
        self.session.trust_env = False
        self._guard = PublicFactCollector(
            policy,
            state_path=state_path,
            session=self.session,
            now=lambda: _utc_now(),
            sleep=lambda delay: _interruptible_sleep(delay, self.stop_path),
        )

    def _state(self) -> dict[str, Any]:
        return self._guard._state()

    def fetch(self, url: str, allowed_content_types: Sequence[str]) -> DiscoveryResponse:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise SourceStopped("discovery URL must be public HTTPS")
        with self._guard.group_transaction(parsed.hostname.casefold()):
            return self._fetch_locked(url, allowed_content_types)

    def _fetch_locked(self, url: str, allowed_content_types: Sequence[str]) -> DiscoveryResponse:
        if _should_stop(self.stop_path):
            raise WorkerStopped("stop requested")
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise SourceStopped("discovery URL must be public HTTPS")
        domain = parsed.hostname.casefold()
        state = self._state()
        availability = self._guard._availability(state, domain)
        if availability != "active":
            self._guard._save_state(state)
            raise SourceStopped(f"domain state={availability}")
        self._guard.session = self.session
        response = self._guard._fetch(
            state, domain, url, purpose="discovery",
            accept="application/xml,text/xml,text/html,application/xhtml+xml",
        )
        if response is None:
            self._guard._save_state(state)
            raise SourceStopped("discovery request not completed (budget, transport, or response-size guard)")
        # 발견과 상품 요청이 동일한 CAPTCHA/429/오류 window를 사용한다. 사이트맵
        # 경로라고 차단 이력을 잊거나 별도의 더 빠른 요청 경로를 만들지 않는다.
        signal = self._guard._handle_response_signal(state, domain, response, url=url, require_html_content_type=False)
        self._guard._save_state(state)
        if signal is not None:
            raise SourceStopped(f"discovery rejected or unusable: {signal}")
        if response.content_type not in {str(item).casefold() for item in allowed_content_types}:
            raise SourceStopped(f"discovery content type={response.content_type}")
        self._guard._event(state, domain, "discovery_fetched", url=url)
        self._guard._save_state(state)
        return DiscoveryResponse(response.body, response.content_type, response.status_code, hashlib.sha256(response.body).hexdigest())


def discover_source(
    source: Mapping[str, Any],
    fetcher: DiscoveryFetcher,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    discovery = source["discovery"]
    found: dict[str, tuple[str, str]] = {}
    evidence: list[dict[str, Any]] = []
    for discovery_url in discovery["urls"]:
        response = fetcher.fetch(str(discovery_url), discovery["allowed_content_types"])
        evidence.append(
            {
                "url": discovery_url,
                "http_status": response.http_status,
                "content_type": response.content_type,
                "response_body_sha256": response.body_sha256,
                "response_bytes": len(response.body),
            }
        )
        if discovery["kind"] == "xml_urlset":
            raw_urls = _xml_locations(response.body)
        elif discovery["kind"] == "html_link_pages":
            raw_urls = _html_links(response.body, response.content_type)
        else:
            raise ValueError(f"지원하지 않는 discovery kind: {discovery['kind']}")
        for raw_url in raw_urls:
            normalized = normalize_product_url(
                raw_url,
                discovery_url=str(discovery_url),
                source=source,
            )
            if normalized is None:
                continue
            url, identity = normalized
            found.setdefault(identity, (url, identity))

    jobs: list[dict[str, Any]] = []
    for identity in sorted(found, key=lambda value: (len(value), value)):
        url, _ = found[identity]
        product_id = f"official-lead-{source['id']}-{identity}"
        jobs.append(
            {
                "job_id": f"official-{source['id']}-auto-{identity}",
                "product_id": product_id,
                "related_product_ids": [product_id],
                "url": url,
                "source_rule_id": source["source_rule_id"],
                "source_name": source["source_name"],
                "terms_url": source["terms_url"],
                "product_version_hint": str(source["product_version_hint_template"]).format(
                    identity=identity
                ),
                "fact_extractors": {
                    "product_name": source["product_name_extractor"],
                    "full_ingredients": source["full_ingredients_extractor"],
                },
            }
        )
    return jobs, evidence


def evaluate_quality(
    result: Mapping[str, Any],
    gate: Mapping[str, Any],
    *,
    continuation: bool = False,
) -> dict[str, Any]:
    rows = [row for row in result.get("results", []) if isinstance(row, Mapping)]
    candidates = [row for row in result.get("candidates", []) if isinstance(row, Mapping)]
    attempts = len(rows)
    candidate_rate = len(candidates) / attempts if attempts else 0.0
    validation_failures = sum(
        row.get("status") == "captured_but_fact_validation_failed" for row in rows
    )
    validation_failure_rate = validation_failures / attempts if attempts else 0.0
    access_reasons = {
        "login_or_access_rejection",
        "HTTP_429",
        "repeated_HTTP_429",
        "challenge_detected",
        "repeated_challenge",
        "explicit_access_rejection",
    }
    access_rejections = sum(row.get("reason") in access_reasons for row in rows)
    hashes = [str(row.get("normalized_ingredient_hash", "")) for row in candidates]
    hashes = [value for value in hashes if value]
    unique_hash_rate = len(set(hashes)) / len(hashes) if hashes else 0.0
    rate_key = (
        "continuation_batch_candidate_rate_min"
        if continuation
        else "canary_candidate_rate_min"
    )
    reasons: list[str] = []
    if attempts < int(gate["minimum_evaluated_jobs"]):
        reasons.append("too_few_evaluated_jobs")
    if candidate_rate < float(gate[rate_key]):
        reasons.append("candidate_rate_below_gate")
    if validation_failure_rate > float(gate["fact_validation_failure_rate_max"]):
        reasons.append("fact_validation_failure_rate_above_gate")
    if access_rejections > int(gate["access_rejection_count_max"]):
        reasons.append("access_rejection_observed")
    if candidates and unique_hash_rate < float(gate["unique_ingredient_hash_rate_min"]):
        reasons.append("ingredient_hash_diversity_below_gate")
    return {
        "passed": not reasons,
        "reasons": reasons,
        "attempted_jobs": attempts,
        "candidate_count": len(candidates),
        "candidate_rate": round(candidate_rate, 6),
        "fact_validation_failure_count": validation_failures,
        "fact_validation_failure_rate": round(validation_failure_rate, 6),
        "access_rejection_count": access_rejections,
        "unique_ingredient_hash_rate": round(unique_hash_rate, 6),
        "owner_verification_performed": False,
    }


def _known_identities(config: Mapping[str, Any]) -> dict[str, set[str]]:
    known = {str(source["id"]): set() for source in config["sources"]}
    targets = _read_object(_resolve(str(config["known_target_config"]))).get("targets", [])
    for target in targets:
        if not isinstance(target, Mapping) or not isinstance(target.get("url"), str):
            continue
        for source in config["sources"]:
            identity = _identity_from_url(str(target["url"]), source)
            parsed = urlparse(str(target["url"]))
            if identity and (parsed.hostname or "").casefold() in {
                str(source["canonical_host"]).casefold(),
                str(source["canonical_host"]).casefold().removeprefix("www."),
                f"www.{str(source['canonical_host']).casefold()}",
            }:
                known[str(source["id"])].add(identity)

    prior = config["prior_aestura_backfill"]
    manifest = _read_object(_resolve(str(prior["manifest_path"])), missing_ok=True)
    source = _source_by_id(config, "aestura")
    for job in manifest.get("jobs", []):
        if isinstance(job, Mapping) and isinstance(job.get("url"), str):
            identity = _identity_from_url(str(job["url"]), source)
            if identity:
                known["aestura"].add(identity)
    return known


def _wait_for_prior_backfill(config: Mapping[str, Any], status: dict[str, Any], status_path: Path, stop_path: Path) -> dict[str, Any]:
    prior = config["prior_aestura_backfill"]
    prior_pid_path = _resolve(str(prior["pid_path"]))
    while _alive(_pid(prior_pid_path)):
        status.update({"state": "waiting_for_prior_aestura_backfill", "updated_at": _utc_now().isoformat()})
        _atomic_write(status_path, status)
        _interruptible_sleep(float(config["wait_for_process_poll_seconds"]), stop_path)
    prior_status = _read_object(_resolve(str(prior["status_path"])), missing_ok=True)
    prior_result = _read_object(_resolve(str(prior["result_path"])), missing_ok=True)
    if prior_status.get("state") != "completed" or not prior_result:
        return {
            "passed": False,
            "reasons": ["prior_aestura_backfill_not_completed"],
            "attempted_jobs": 0,
            "candidate_count": 0,
        }
    return evaluate_quality(prior_result, config["quality_gate"])


def _manifest(jobs: Sequence[Mapping[str, Any]], selection: str) -> dict[str, Any]:
    return {"version": 1, "selection": selection, "jobs": [dict(job) for job in jobs]}


def _restart_periodic_worker(log_path: Path) -> None:
    with log_path.open("a", encoding="utf-8") as log:
        subprocess.run(
            [sys.executable, "-m", "tools.public_fact_worker_control", "start"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=30,
        )


def run() -> int:
    config = config_loader.load("public_fact_auto_expansion")
    constraints = config["constraints"]
    if config.get("enabled") is not True:
        raise RuntimeError("auto expansion이 비활성입니다.")
    forbidden = (
        "uses_openai_api",
        "uses_language_model",
        "catalog_write_allowed",
        "recommendation_eligibility_write_allowed",
        "owner_verification_write_allowed",
        "proxy_or_ip_rotation_allowed",
        "access_rejection_retry_allowed",
    )
    if any(constraints.get(key) for key in forbidden):
        raise RuntimeError("auto expansion의 비-AI·비정본 안전 경계가 활성화되지 않았습니다.")

    output_dir = _resolve(str(config["output_dir"]))
    status_path = _resolve(str(config["status_path"]))
    pid_path = _resolve(str(config["pid_path"]))
    stop_path = _resolve(str(config["stop_path"]))
    state_path = _resolve(str(config["state_path"]))
    log_path = _resolve(str(config["log_path"]))
    output_dir.mkdir(parents=True, exist_ok=True)
    if stop_path.exists():
        stop_path.unlink()
    _acquire_pid(pid_path)
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    status: dict[str, Any] = {
        "version": config["version"],
        "state": "starting",
        "pid": os.getpid(),
        "started_at": _utc_now().isoformat(),
        "target_valid_candidates": config["target_valid_candidates"],
        "maximum_product_attempts": config["maximum_product_attempts"],
        "uses_openai_api": False,
        "uses_language_model": False,
        "catalog_write_performed": False,
        "recommendation_eligibility_granted": False,
        "owner_verification_performed": False,
        "source_summaries": {},
    }
    _atomic_write(status_path, status)
    restart_periodic = bool(constraints.get("restart_periodic_worker_on_exit"))
    try:
        prior_quality = _wait_for_prior_backfill(config, status, status_path, stop_path)
        status["prior_aestura_quality"] = prior_quality
        aggregate_attempts = int(prior_quality.get("attempted_jobs", 0))
        aggregate_candidates = int(prior_quality.get("candidate_count", 0))
        known = _known_identities(config)
        fetcher = DiscoveryFetcher(
            config_loader.load("ingredient_source_policy"), state_path, stop_path
        )
        collector = PublicFactCollector(
            config_loader.load("ingredient_source_policy"), state_path=state_path
        )

        for source in config["sources"]:
            source_id = str(source["id"])
            source_summary: dict[str, Any] = {
                "state": "discovering",
                "discovered_job_count": 0,
                "attempted_job_count": 0,
                "candidate_count": 0,
                "batches": [],
            }
            status["source_summaries"][source_id] = source_summary
            status.update({"state": "discovering", "current_source": source_id, "updated_at": _utc_now().isoformat()})
            _atomic_write(status_path, status)
            try:
                jobs, discovery_evidence = discover_source(source, fetcher)
            except SourceStopped as exc:
                source_summary.update({"state": "source_stopped", "reason": str(exc)})
                _atomic_write(status_path, status)
                continue

            jobs = [
                job
                for job in jobs
                if _identity_from_url(str(job["url"]), source) not in known[source_id]
            ]
            source_dir = output_dir / source_id
            source_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write(source_dir / "discovery.json", {"evidence": discovery_evidence, "jobs": jobs})
            source_summary["discovered_job_count"] = len(jobs)
            if source.get("requires_prior_aestura_quality_gate") and not prior_quality.get("passed"):
                source_summary.update(
                    {"state": "quality_gate_stopped", "reason": "prior_aestura_quality_failed"}
                )
                _atomic_write(status_path, status)
                continue
            if not jobs:
                source_summary["state"] = "source_pool_empty"
                _atomic_write(status_path, status)
                continue

            batch_size = int(config["canary_jobs_per_source"])
            offset = 0
            batch_index = 0
            source_passed = False
            while offset < len(jobs):
                if _should_stop(stop_path):
                    raise WorkerStopped("stop requested")
                remaining_attempts = int(config["maximum_product_attempts"]) - aggregate_attempts
                remaining_candidates = int(config["target_valid_candidates"]) - aggregate_candidates
                if remaining_attempts <= 0 or remaining_candidates <= 0:
                    break
                batch_index += 1
                current_size = min(batch_size, remaining_attempts, len(jobs) - offset)
                batch_jobs = jobs[offset : offset + current_size]
                batch_manifest = _manifest(
                    batch_jobs,
                    f"{source_id} official source leads quality-gated batch {batch_index}",
                )
                _atomic_write(source_dir / f"batch-{batch_index:03d}-manifest.json", batch_manifest)
                source_summary["state"] = "collecting_canary" if batch_index == 1 else "collecting"
                status.update(
                    {
                        "state": source_summary["state"],
                        "current_source": source_id,
                        "current_batch": batch_index,
                        "aggregate_attempted_jobs": aggregate_attempts,
                        "aggregate_candidate_count": aggregate_candidates,
                        "updated_at": _utc_now().isoformat(),
                    }
                )
                _atomic_write(status_path, status)
                result = collector.collect(batch_manifest)
                result_path = source_dir / f"batch-{batch_index:03d}-result.json"
                _atomic_write(result_path, result)
                assessment = evaluate_quality(
                    result,
                    config["quality_gate"],
                    continuation=batch_index > 1,
                )
                assessment["result_path"] = str(result_path.relative_to(ROOT))
                source_summary["batches"].append(assessment)
                attempted = int(assessment["attempted_jobs"])
                candidates = int(assessment["candidate_count"])
                source_summary["attempted_job_count"] += attempted
                source_summary["candidate_count"] += candidates
                aggregate_attempts += attempted
                aggregate_candidates += candidates
                offset += current_size
                if not assessment["passed"]:
                    source_summary.update(
                        {"state": "quality_gate_stopped", "reason": assessment["reasons"]}
                    )
                    break
                source_passed = True
                batch_size = int(config["post_canary_batch_size"])

            if source_summary["state"] != "quality_gate_stopped":
                if aggregate_candidates >= int(config["target_valid_candidates"]):
                    source_summary["state"] = "target_reached"
                elif aggregate_attempts >= int(config["maximum_product_attempts"]):
                    source_summary["state"] = "attempt_cap_reached"
                elif source_passed and offset >= len(jobs):
                    source_summary["state"] = "source_pool_exhausted"
                else:
                    source_summary["state"] = "stopped"
            status.update(
                {
                    "aggregate_attempted_jobs": aggregate_attempts,
                    "aggregate_candidate_count": aggregate_candidates,
                    "updated_at": _utc_now().isoformat(),
                }
            )
            _atomic_write(status_path, status)
            if aggregate_candidates >= int(config["target_valid_candidates"]):
                break
            if aggregate_attempts >= int(config["maximum_product_attempts"]):
                break

        if aggregate_candidates >= int(config["target_valid_candidates"]):
            completion_reason = "target_valid_candidates_reached"
        elif aggregate_attempts >= int(config["maximum_product_attempts"]):
            completion_reason = "maximum_product_attempts_reached"
        else:
            completion_reason = "qualified_official_source_pool_exhausted"
        status.update(
            {
                "state": "completed",
                "completed_at": _utc_now().isoformat(),
                "completion_reason": completion_reason,
                "aggregate_attempted_jobs": aggregate_attempts,
                "aggregate_candidate_count": aggregate_candidates,
                "catalog_write_performed": False,
                "recommendation_eligibility_granted": False,
                "owner_verification_performed": False,
            }
        )
        _atomic_write(status_path, status)
        _atomic_write(output_dir / "summary.json", status)
        return 0
    except WorkerStopped:
        status.update({"state": "stopped", "stopped_at": _utc_now().isoformat(), "stop_reason": "stop_requested"})
        _atomic_write(status_path, status)
        return 0
    except Exception as exc:
        status.update(
            {
                "state": "failed",
                "failed_at": _utc_now().isoformat(),
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        )
        _atomic_write(status_path, status)
        raise
    finally:
        _release_pid(pid_path)
        if restart_periodic:
            _restart_periodic_worker(log_path)


def _status(config: Mapping[str, Any]) -> dict[str, Any]:
    pid_path = _resolve(str(config["pid_path"]))
    status = _read_object(_resolve(str(config["status_path"])), missing_ok=True)
    return {**status, "pid": _pid(pid_path), "process_alive": _alive(_pid(pid_path))}


def _start(config: Mapping[str, Any]) -> int:
    pid_path = _resolve(str(config["pid_path"]))
    if _alive(_pid(pid_path)):
        print(json.dumps(_status(config), ensure_ascii=False, indent=2))
        return 0
    stop_path = _resolve(str(config["stop_path"]))
    if stop_path.exists():
        stop_path.unlink()
    log_path = _resolve(str(config["log_path"]))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "tools.public_fact_auto_expansion", "run"],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(f"{process.pid}\n", encoding="utf-8")
    print(f"started pid={process.pid} log={log_path.relative_to(ROOT)}")
    return 0


def _stop(config: Mapping[str, Any]) -> int:
    stop_path = _resolve(str(config["stop_path"]))
    stop_path.parent.mkdir(parents=True, exist_ok=True)
    stop_path.touch(exist_ok=True)
    pid = _pid(_resolve(str(config["pid_path"])))
    if _alive(pid):
        os.kill(int(pid), signal.SIGTERM)
        print(f"stop requested pid={pid}")
    else:
        print("auto expansion worker is not running; stop marker created")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "start", "status", "stop"))
    args = parser.parse_args(argv)
    config = config_loader.load("public_fact_auto_expansion")
    if args.command == "run":
        return run()
    if args.command == "start":
        return _start(config)
    if args.command == "stop":
        return _stop(config)
    print(json.dumps(_status(config), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
