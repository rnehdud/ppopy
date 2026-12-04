"""등록된 공식몰의 발견→영속 큐→품질 배치 수집. 모델/API 호출 없음.

기존 URL 발견/정규화, source policy, ScopedCollector와 품질 gate를 재사용한다.
새 공식몰의 신뢰/파서는 AI가 등록하지만 정상 공식몰의 다음 배치는 사람이 열지
않는다. SQLite는 공개 수집 작업 상태뿐이며 사용자/프로덕션 DB가 아니다.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import json
import re
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from zoneinfo import ZoneInfo
from urllib.parse import parse_qsl, urlencode, urlparse, urljoin, urlunparse, unquote

from skin_engine import config_loader
from tools.public_fact_auto_expansion import (
    DiscoveryFetcher, SourceStopped, WorkerStopped, _acquire_pid, _release_pid,
    _alive, _pid, discover_source, evaluate_quality, normalize_product_url,
    _html_links, _xml_locations,
)
from tools.public_fact_collector import CollectionPolicyError, _atomic_write_json
from tools.public_fact_korean_sources import ROOT, ScopedCollector, source_policy
from tools.public_fact_state import collection_state_lock, read_collection_state, collection_group_members

DEFAULT_CONFIG = ROOT / "skin_engine/config/public_fact_pipeline.json"
CONTROLLED_RECAPTURE_ACTION = "public_fact_current_profile_controlled_recapture"
CONTROLLED_RECAPTURE_SCHEMA_VERSION = "1.0.0"
CONTROLLED_RECAPTURE_MAX_JOBS = 8


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def source_profile_sha256(source: dict) -> str:
    return hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()


class Queue:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, state TEXT NOT NULL,
                    reason TEXT, checked_at TEXT, profile_hash TEXT NOT NULL, resume_at TEXT);
                CREATE TABLE IF NOT EXISTS jobs(source TEXT NOT NULL, identity TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE, payload TEXT NOT NULL, state TEXT NOT NULL,
                    capture TEXT, ingredient_hash TEXT, PRIMARY KEY(source,identity));
                CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL, manifest TEXT NOT NULL, assessment TEXT, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS discovery(source TEXT PRIMARY KEY,
                    progress TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS raw_daily_budget(day TEXT PRIMARY KEY,
                    reserved_or_created_count INTEGER NOT NULL CHECK(reserved_or_created_count >= 0));
            """)
            if "resume_at" not in {row[1] for row in db.execute("PRAGMA table_info(sources)")}:
                db.execute("ALTER TABLE sources ADD COLUMN resume_at TEXT")
            if "finished_at" not in {row[1] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN finished_at TEXT")

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def register(self, source: dict) -> None:
        digest = source_profile_sha256(source)
        with self.connect() as db:
            row = db.execute("SELECT profile_hash FROM sources WHERE id=?", (source["id"],)).fetchone()
            if row and row[0] != digest:
                raise ValueError(f"기존 source profile 변경은 검토·새 registry version 필요: {source['id']}")
            db.execute("INSERT OR IGNORE INTO sources(id,state,reason,checked_at,profile_hash) VALUES (?, 'active', NULL, NULL, ?)", (source["id"], digest))
            if db.execute("SELECT 1 FROM jobs WHERE source=? AND state='reserved'", (source["id"],)).fetchone():
                # A parser/access/operator pause is more specific evidence than
                # the remaining batch reservations. Restart must not erase it.
                db.execute("UPDATE sources SET state='paused',reason='interrupted_request_requires_reconciliation' WHERE id=? AND state!='paused'", (source["id"],))

    def discovery_progress(self, source_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT progress FROM discovery WHERE source=?", (source_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_discovery_progress(self, source_id: str, progress: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO discovery(source,progress) VALUES (?,?) "
                       "ON CONFLICT(source) DO UPDATE SET progress=excluded.progress",
                       (source_id, json.dumps(progress, ensure_ascii=False)))

    def source(self, source_id: str) -> tuple:
        with self.connect() as db:
            return db.execute("SELECT state,reason,checked_at FROM sources WHERE id=?", (source_id,)).fetchone()

    def backup(self, path: Path) -> None:
        """Create a consistent SQLite backup without copying a live WAL piecemeal."""
        if path.exists():
            raise ValueError("큐 backup 경로가 이미 존재합니다.")
        path.parent.mkdir(parents=True, exist_ok=True)
        source = sqlite3.connect(self.path, timeout=30)
        target = sqlite3.connect(path)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

    def controlled_recapture(
        self,
        *,
        source_id: str,
        source_profile_sha256: str,
        jobs: list[dict],
        reason: str,
        evidence_path: str,
        evidence_sha256: str,
        selection_ledger_path: str,
        selection_ledger_sha256: str,
        queue_backup_path: str,
        queue_backup_sha256: str,
    ) -> dict:
        """Atomically requeue only an evidence-pinned ``previously_seen`` set."""
        if not 1 <= len(jobs) <= CONTROLLED_RECAPTURE_MAX_JOBS:
            raise ValueError("controlled recapture는 1~8개 작업으로 제한됩니다.")
        if any(not isinstance(job, dict) or set(job) != {"identity", "canonical_url"} for job in jobs):
            raise ValueError("controlled recapture 작업은 identity와 canonical_url만 가져야 합니다.")
        identities = [job["identity"] for job in jobs]
        if len(identities) != len(set(identities)):
            raise ValueError("controlled recapture identity는 중복될 수 없습니다.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            source_row = db.execute(
                "SELECT state,reason,profile_hash FROM sources WHERE id=?", (source_id,)
            ).fetchone()
            if source_row is None:
                raise ValueError("영속 큐에 등록되지 않은 source입니다.")
            if source_row[2] != source_profile_sha256:
                raise ValueError("영속 큐 source profile hash가 현재 고정값과 다릅니다.")
            placeholders = ",".join("?" for _ in identities)
            rows = db.execute(
                f"SELECT identity,url,state FROM jobs WHERE source=? AND identity IN ({placeholders})",
                (source_id, *identities),
            ).fetchall()
            by_identity = {row[0]: row for row in rows}
            for job in jobs:
                row = by_identity.get(job["identity"])
                if row is None:
                    raise ValueError(f"선택 작업이 영속 큐에 없습니다: {job['identity']}")
                if row[1] != job["canonical_url"]:
                    raise ValueError(f"선택 URL이 큐의 정확 canonical URL과 다릅니다: {job['identity']}")
                if row[2] != "previously_seen":
                    raise ValueError(
                        f"선택 작업 상태는 정확히 previously_seen이어야 합니다: "
                        f"{job['identity']}={row[2]}"
                    )
            changed = db.execute(
                f"UPDATE jobs SET state='pending' WHERE source=? "
                f"AND identity IN ({placeholders}) AND state='previously_seen'",
                (source_id, *identities),
            ).rowcount
            if changed != len(jobs):
                raise ValueError("선택 집합 전체를 원자적으로 재대기열화하지 못했습니다.")
            source_reason = (
                f"controlled_current_profile_recapture:{reason}:"
                f"evidence_sha256={evidence_sha256}"
            )
            db.execute(
                "UPDATE sources SET state='active',reason=?,resume_at=NULL WHERE id=?",
                (source_reason, source_id),
            )
            created_at = now()
            audit_jobs = json.dumps(jobs, ensure_ascii=False, sort_keys=True)
            db.execute("""
                CREATE TABLE IF NOT EXISTS controlled_recaptures(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL, reason TEXT NOT NULL,
                    evidence_path TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
                    selection_ledger_path TEXT NOT NULL,
                    selection_ledger_sha256 TEXT NOT NULL,
                    jobs TEXT NOT NULL, queue_backup_path TEXT NOT NULL,
                    queue_backup_sha256 TEXT NOT NULL, created_at TEXT NOT NULL)
            """)
            audit_id = db.execute(
                "INSERT INTO controlled_recaptures(source,reason,evidence_path,evidence_sha256,"
                "selection_ledger_path,selection_ledger_sha256,jobs,queue_backup_path,"
                "queue_backup_sha256,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    reason,
                    evidence_path,
                    evidence_sha256,
                    selection_ledger_path,
                    selection_ledger_sha256,
                    audit_jobs,
                    queue_backup_path,
                    queue_backup_sha256,
                    created_at,
                ),
            ).lastrowid
        return {
            "audit_id": audit_id,
            "source": source_id,
            "source_previous_state": source_row[0],
            "source_previous_reason": source_row[1],
            "source_new_state": "active",
            "source_reason": source_reason,
            "requeued_job_count": changed,
            "jobs": jobs,
            "previous_job_state": "previously_seen",
            "new_job_state": "pending",
            "created_at": created_at,
        }

    def state(self, source_id: str, state: str, reason: str | None = None, *, checked=False):
        with self.connect() as db:
            db.execute("UPDATE sources SET state=?,reason=?,checked_at=CASE WHEN ? THEN ? ELSE checked_at END WHERE id=?", (state, reason, checked, now(), source_id))

    def defer(self, source_id: str, reason: str, resume_at: str, retry_url: str | None = None):
        with self.connect() as db:
            db.execute("UPDATE sources SET state='deferred',reason=?,resume_at=? WHERE id=?", (reason, resume_at, source_id))
            # collector가 명시한 cooldown/한도만 재개한다. 미요청 예약도 되돌리며,
            # 강제종료의 불명확한 reserved는 register에서 계속 검토 대상으로 남긴다.
            db.execute("UPDATE jobs SET state='pending' WHERE source=? AND (state='reserved' OR url=?)", (source_id, retry_url))

    def reconcile_transient_dns_failure(self, source_id: str, identity: str) -> dict:
        """Repair the old DNS-as-policy-error classification without a request.

        This is intentionally narrower than a general resume: an existing
        failure capture must prove that no network dispatch was confirmed and
        that the only error was temporary DNS resolution.  The capture itself
        is never changed or removed.  Since the original one-hour cooldown has
        already elapsed before a manual reconciliation is permitted, the
        source can return to ``active`` and the pipeline will apply its normal
        current DNS guard before any subsequent request.
        """
        allowed_prefixes = (
            "CollectionPolicyError: 수집 대상 도메인의 DNS를 확인할 수 없습니다:",
            "CollectionPolicyError: 수집 대상 도메인의 공개 주소를 확인할 수 없습니다:",
        )
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            source_row = db.execute(
                "SELECT state,reason FROM sources WHERE id=?", (source_id,)
            ).fetchone()
            job_row = db.execute(
                "SELECT url,state,capture FROM jobs WHERE source=? AND identity=?",
                (source_id, identity),
            ).fetchone()
            if source_row is None or job_row is None:
                raise ValueError("등록된 source와 정확한 작업 identity가 필요합니다.")
            if source_row[0] != "paused" or job_row[1] != "collection_policy_error":
                raise ValueError("기존 DNS policy-error 상태만 조정할 수 있습니다.")
            capture_path = Path(str(job_row[2] or ""))
            if not capture_path.is_file():
                raise ValueError("원래 DNS 실패 capture가 없습니다.")
            capture_bytes = capture_path.read_bytes()
            capture = json.loads(capture_bytes)
            results = capture.get("results")
            if not isinstance(results, list) or len(results) != 1 or results[0].get("status") != "collection_policy_error":
                raise ValueError("DNS 실패 capture의 결과 구조가 올바르지 않습니다.")
            failure = results[0]
            reason = failure.get("reason")
            if (
                not isinstance(reason, str)
                or not reason.startswith(allowed_prefixes)
                or failure.get("network_dispatch_confirmed") is not None
                or capture.get("candidates") not in ([], None)
                or source_row[1] != reason
            ):
                raise ValueError("네트워크 미전송 DNS 실패 증거와 source 상태가 정확히 일치해야 합니다.")
            failure_requeued = db.execute(
                "UPDATE jobs SET state='pending' WHERE source=? AND identity=? AND state='collection_policy_error'",
                (source_id, identity),
            ).rowcount
            reserved_requeued = db.execute(
                "UPDATE jobs SET state='pending' WHERE source=? AND state='reserved'",
                (source_id,),
            ).rowcount
            capture_sha256 = hashlib.sha256(capture_bytes).hexdigest()
            audit_reason = (
                f"transient_dns_resolution_reconciled:{identity}:"
                f"failure_capture_sha256={capture_sha256}"
            )
            db.execute(
                "UPDATE sources SET state='active',reason=?,resume_at=NULL WHERE id=?",
                (audit_reason, source_id),
            )
            db.execute("""
                CREATE TABLE IF NOT EXISTS operational_reconciliations(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL, identity TEXT NOT NULL, kind TEXT NOT NULL,
                    failure_capture TEXT NOT NULL, failure_capture_sha256 TEXT NOT NULL,
                    previous_source_state TEXT NOT NULL, previous_source_reason TEXT NOT NULL,
                    created_at TEXT NOT NULL)
            """)
            audit_id = db.execute(
                "INSERT INTO operational_reconciliations(source,identity,kind,failure_capture,"
                "failure_capture_sha256,previous_source_state,previous_source_reason,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    identity,
                    "transient_dns_resolution_reclassified",
                    str(capture_path),
                    capture_sha256,
                    source_row[0],
                    source_row[1],
                    now(),
                ),
            ).lastrowid
        return {
            "audit_id": audit_id,
            "kind": "transient_dns_resolution_reclassified",
            "source": source_id,
            "identity": identity,
            "url": job_row[0],
            "failure_capture": str(capture_path),
            "failure_capture_sha256": capture_sha256,
            "failure_capture_preserved": True,
            "network_request_performed": False,
            "requeued_failed_job_count": failure_requeued,
            "requeued_reserved_job_count": reserved_requeued,
            "source_new_state": "active",
            "catalog_write_performed": False,
            "recommendation_eligibility_granted": False,
        }

    def resume_due(self, source_id: str) -> bool:
        with self.connect() as db:
            row = db.execute("SELECT state,resume_at FROM sources WHERE id=?", (source_id,)).fetchone()
            if row[0] != "deferred":
                return True
            if not row[1] or datetime.fromisoformat(row[1]) > datetime.now(timezone.utc):
                return False
            db.execute("UPDATE sources SET state='active',reason=NULL,resume_at=NULL WHERE id=?", (source_id,))
            return True

    def recent_quality_window(self, source_id: str, size: int) -> dict:
        with self.connect() as db:
            rows = list(db.execute("SELECT payload,capture FROM jobs WHERE source=? AND state IN ('candidate_created','captured_but_fact_validation_failed') ORDER BY rowid DESC", (source_id,)))
        selected = []
        skipped_contract_mismatch = 0
        for payload, path in rows:
            captured = json.loads(Path(path).read_text())
            if captured.get("extraction_contract") != json.loads(payload):
                skipped_contract_mismatch += 1
                continue
            selected.append(captured)
            if len(selected) >= size:
                break
        result = {"results": [], "candidates": [], "quality_window_provenance": {
            "selection": "current_effective_extraction_contract_exact_match",
            "requested_size": size,
            "matched_capture_count": len(selected),
            "skipped_contract_mismatch_count": skipped_contract_mismatch,
        }}
        for captured in reversed(selected):
            result["results"].extend(captured["results"])
            result["candidates"].extend(captured["candidates"])
        return result

    def enqueue(self, source: dict, jobs: list[dict], known_urls: set[str]) -> int:
        added = 0
        # 같은 공개 URL의 한글 slug가 percent-encoded/decoded로 관측돼도
        # 별도 상품으로 재요청하지 않는다. 저장 URL 자체는 출처 관측값을 보존한다.
        known_urls = {unquote(normalized[0]) for url in known_urls if (normalized := normalize_product_url(url, discovery_url=url, source=source))}
        with self.connect() as db:
            for job in jobs:
                normalized = normalize_product_url(job["url"], discovery_url=job["url"], source=source)
                if not normalized:
                    raise ValueError("발견 결과가 registry URL 계약을 벗어났습니다.")
                url, identity = normalized
                already_known = unquote(url) in known_urls
                result = db.execute("INSERT OR IGNORE INTO jobs(source,identity,url,payload,state,capture,ingredient_hash,finished_at) VALUES (?,?,?,?,?,NULL,NULL,NULL)", (source["id"], identity, url, json.dumps(job, ensure_ascii=False), "previously_seen" if already_known else "pending"))
                added += result.rowcount if not already_known else 0
        return added

    def claim(self, source_id: str, limit: int) -> tuple[int | None, list[dict]]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT identity,payload FROM jobs WHERE source=? AND state='pending' ORDER BY rowid LIMIT ?", (source_id, limit)).fetchall()
            jobs = [json.loads(row[1]) for row in rows]
            if not jobs:
                return None, []
            for identity, _ in rows:
                db.execute("UPDATE jobs SET state='reserved' WHERE source=? AND identity=?", (source_id, identity))
            result = db.execute("INSERT INTO batches(source,manifest,created_at) VALUES (?,?,?)", (source_id, json.dumps({"version": 1, "jobs": jobs}, ensure_ascii=False), now()))
            return result.lastrowid, jobs

    def reserve_raw_slot(self, day: str, cap: int) -> bool:
        """Atomically reserve one global raw-record slot before network dispatch."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO raw_daily_budget(day,reserved_or_created_count) VALUES (?,0)", (day,))
            used = db.execute("SELECT reserved_or_created_count FROM raw_daily_budget WHERE day=?", (day,)).fetchone()[0]
            if used >= cap:
                return False
            db.execute("UPDATE raw_daily_budget SET reserved_or_created_count=reserved_or_created_count+1 WHERE day=?", (day,))
        return True

    def release_raw_slot(self, day: str) -> None:
        with self.connect() as db:
            changed = db.execute("UPDATE raw_daily_budget SET reserved_or_created_count=reserved_or_created_count-1 WHERE day=? AND reserved_or_created_count>0", (day,)).rowcount
            if changed != 1:
                raise ValueError("raw record reservation is missing")

    def raw_budget(self, day: str) -> int:
        with self.connect() as db:
            row = db.execute("SELECT reserved_or_created_count FROM raw_daily_budget WHERE day=?", (day,)).fetchone()
        return int(row[0]) if row else 0

    def finish(self, source_id: str, job: dict, result: dict, capture: Path):
        row = result["results"][0]
        candidates = result.get("candidates", [])
        with self.connect() as db:
            db.execute("UPDATE jobs SET state=?,capture=?,ingredient_hash=?,finished_at=? WHERE source=? AND url=?", (row["status"], str(capture), candidates[0]["normalized_ingredient_hash"] if candidates else None, now(), source_id, job["url"]))

    def exclude_missing_fact_after_inspection(
        self, source_id: str, identity: str, evidence_path: Path
    ) -> dict:
        """200 응답 구조 진단으로 필수 사실 부재가 확인된 한 URL만 제외한다.

        접근 실패를 지우거나 성공으로 바꾸지 않는다. 실패 캡처는 그대로 두고,
        해당 source의 미요청 예약만 pending으로 되돌려 다음 URL 수집을 재개한다.
        """
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        inspections = evidence.get("inspections")
        if not isinstance(inspections, list) or len(inspections) != 1:
            raise ValueError("단일 URL 구조 진단 evidence가 필요합니다.")
        inspection = inspections[0]
        if inspection.get("status") != "inspected" or inspection.get("http_status") != 200:
            raise ValueError("HTTP 200 구조 진단만 필수 사실 부재 제외 근거로 사용할 수 있습니다.")
        with self.connect() as db:
            row = db.execute(
                "SELECT url,state,capture,payload FROM jobs WHERE source=? AND identity=?",
                (source_id, identity),
            ).fetchone()
            if row is None or row[1] not in {
                "captured_but_required_facts_missing",
                "collection_policy_error",
            }:
                raise ValueError("예상한 필수 사실 누락 상태의 작업이 아닙니다.")
            if unquote(str(row[0])) != unquote(str(inspection.get("url") or "")):
                raise ValueError("구조 진단 URL과 큐 작업 URL이 다릅니다.")
            job = json.loads(row[3])
            ingredient_extractor = job.get("fact_extractors", {}).get("full_ingredients", {})
            required_label = ingredient_extractor.get("label") or "화장품법에 따라 기재해야 하는 모든 성분"
            if not isinstance(required_label, str) or not required_label.strip():
                raise ValueError("전성분 label 기반 작업만 구조 부재로 조정할 수 있습니다.")
            labels = {
                item.get("label")
                for item in inspection.get("fact_scope_structure", [])
                if isinstance(item, dict)
            }
            if required_label in labels:
                raise ValueError("구조 진단에 전성분 표제가 존재하므로 자동 제외할 수 없습니다.")
            if row[1] == "collection_policy_error":
                if not row[2] or not Path(row[2]).is_file():
                    raise ValueError("scope 오류의 원래 실패 캡처가 없습니다.")
                failure = json.loads(Path(row[2]).read_text(encoding="utf-8"))
                failure_rows = failure.get("results")
                reason = failure_rows[0].get("reason") if isinstance(failure_rows, list) and len(failure_rows) == 1 else None
                if not isinstance(reason, str) or not re.search(
                    r"^CollectionPolicyError: 사실 필드 범위가 유일하지 않습니다: .+ \(0\)$",
                    reason,
                ):
                    raise ValueError("0개 사실 범위로 확인된 scope 오류만 자동 제외할 수 있습니다.")
            db.execute(
                "UPDATE jobs SET state='excluded_required_fact_scope_absent' WHERE source=? AND identity=?",
                (source_id, identity),
            )
            released = db.execute(
                "UPDATE jobs SET state='pending' WHERE source=? AND state='reserved'",
                (source_id,),
            ).rowcount
            db.execute(
                "UPDATE sources SET state='active',reason=?,resume_at=NULL WHERE id=?",
                (f"required_fact_scope_absent_excluded:{identity}", source_id),
            )
        return {
            "source": source_id,
            "identity": identity,
            "previous_state": row[1],
            "new_state": "excluded_required_fact_scope_absent",
            "failure_capture_preserved": row[2],
            "inspection_evidence": str(evidence_path),
            "reserved_jobs_released_to_pending": released,
            "source_resumed": True,
            "candidate_created": False,
        }

    def exclude_response_size_after_state_evidence(
        self, source_id: str, identity: str, state_path: Path, canonical_host: str
    ) -> dict:
        """응답 상한 초과가 공유 상태에 남은 fetch 실패 URL만 격리한다."""
        with collection_state_lock(state_path):
            state = read_collection_state(state_path)
        matching_events = [
            event for event in state.get("events", [])
            if event.get("domain") == canonical_host
            and event.get("event") == "response_size_limit_exceeded"
            and event.get("purpose") == "product"
        ]
        if not matching_events:
            raise ValueError("공유 상태에 상품 응답 크기 상한 초과 근거가 없습니다.")
        with self.connect() as db:
            row = db.execute(
                "SELECT state,capture FROM jobs WHERE source=? AND identity=?",
                (source_id, identity),
            ).fetchone()
            if row is None or row[0] != "fetch_not_completed":
                raise ValueError("예상한 fetch_not_completed 작업이 아닙니다.")
            db.execute(
                "UPDATE jobs SET state='excluded_response_size_review_required' WHERE source=? AND identity=?",
                (source_id, identity),
            )
            released = db.execute(
                "UPDATE jobs SET state='pending' WHERE source=? AND state='reserved'",
                (source_id,),
            ).rowcount
            db.execute(
                "UPDATE sources SET state='active',reason=?,resume_at=NULL WHERE id=?",
                (f"response_size_review_excluded:{identity}", source_id),
            )
        return {
            "source": source_id,
            "identity": identity,
            "previous_state": row[0],
            "new_state": "excluded_response_size_review_required",
            "failure_capture_preserved": row[1],
            "state_evidence": str(state_path),
            "latest_matching_event": matching_events[-1],
            "reserved_jobs_released_to_pending": released,
            "source_resumed": True,
            "candidate_created": False,
        }

    def exclude_multiple_options_after_capture(
        self, source_id: str, identity: str, option_labels: list[str]
    ) -> dict:
        """명시 옵션 경계가 원캡처에 함께 있는 잘못된 단일 후보를 격리한다.

        제품명과 전성분 모두에 두 개 이상의 옵션명이 있어야 하며, 전성분에는
        ``[01 옵션]`` 같은 구획 표지가 있어야 한다. 후보·원캡처 hash가 큐와
        정확히 맞지 않으면 어떤 상태도 바꾸지 않는다.
        """
        labels = [label.strip() for label in option_labels if label.strip()]
        if len(labels) < 2 or len({label.casefold() for label in labels}) != len(labels):
            raise ValueError("서로 다른 옵션 label이 두 개 이상 필요합니다.")
        with self.connect() as db:
            row = db.execute(
                "SELECT url,state,capture,ingredient_hash FROM jobs WHERE source=? AND identity=?",
                (source_id, identity),
            ).fetchone()
            if row is None or row[1] != "candidate_created" or not row[2] or not row[3]:
                raise ValueError("예상한 후보 상태·캡처·성분 hash가 아닙니다.")
            capture_path = Path(row[2])
            capture = json.loads(capture_path.read_text(encoding="utf-8"))
            candidates = capture.get("candidates")
            if not isinstance(candidates, list) or len(candidates) != 1:
                raise ValueError("단일 캡처 후보만 옵션 격리할 수 있습니다.")
            candidate = candidates[0]
            if unquote(str(candidate.get("ingredient_source_url") or "")) != unquote(str(row[0])):
                raise ValueError("캡처 후보 URL과 큐 작업 URL이 다릅니다.")
            if candidate.get("normalized_ingredient_hash") != row[3]:
                raise ValueError("캡처 후보 hash와 큐 성분 hash가 다릅니다.")
            facts = candidate.get("facts") if isinstance(candidate.get("facts"), dict) else {}
            product_name = str(facts.get("product_name") or "")
            ingredients = str(facts.get("full_ingredients") or "")
            for label in labels:
                if label.casefold() not in product_name.casefold():
                    raise ValueError(f"제품명에 옵션 label이 없습니다: {label}")
                marker = re.compile(rf"\[\s*\d*\s*{re.escape(label)}\s*\]", re.I)
                if marker.search(ingredients) is None:
                    raise ValueError(f"전성분에 명시 옵션 구획이 없습니다: {label}")

            invalidated: dict[str, dict] = {}
            for batch_id, manifest_raw, assessment_raw in db.execute(
                "SELECT id,manifest,assessment FROM batches WHERE source=? AND assessment IS NOT NULL",
                (source_id,),
            ):
                manifest = json.loads(manifest_raw)
                if not any(job.get("job_id") == candidate.get("job_id") for job in manifest.get("jobs", [])):
                    continue
                assessment = json.loads(assessment_raw)
                was_passed = bool(assessment.get("passed"))
                assessment["passed_before_post_capture_reconciliation"] = was_passed
                assessment["passed"] = False
                reasons = list(assessment.get("reasons", []))
                reason = "captured_candidate_later_excluded_multiple_options"
                if reason not in reasons:
                    reasons.append(reason)
                assessment["reasons"] = reasons
                assessment["post_capture_reconciliation"] = {
                    "identity": identity,
                    "option_labels": labels,
                    "candidate_removed": True,
                }
                db.execute(
                    "UPDATE batches SET assessment=? WHERE id=?",
                    (json.dumps(assessment, ensure_ascii=False), batch_id),
                )
                invalidated[str(batch_id)] = assessment

            db.execute(
                "UPDATE jobs SET state='excluded_multiple_options',ingredient_hash=NULL "
                "WHERE source=? AND identity=?",
                (source_id, identity),
            )
        return {
            "source": source_id,
            "identity": identity,
            "previous_state": row[1],
            "new_state": "excluded_multiple_options",
            "failure_capture_preserved": row[2],
            "removed_ingredient_hash": row[3],
            "option_labels": labels,
            "invalidated_batch_assessments": invalidated,
            "candidate_created": False,
        }

    def assess(self, batch_id: int, assessment: dict):
        with self.connect() as db:
            db.execute("UPDATE batches SET assessment=? WHERE id=?", (json.dumps(assessment), batch_id))

    def has_passed(self, source_id: str) -> bool:
        with self.connect() as db:
            return any(json.loads(row[0]).get("passed") for row in db.execute("SELECT assessment FROM batches WHERE source=? AND assessment IS NOT NULL", (source_id,)))

    def snapshot(self) -> dict:
        with self.connect() as db:
            return {"sources": [dict(zip(["id", "state", "reason", "checked_at", "resume_at"], r)) for r in db.execute("SELECT id,state,reason,checked_at,resume_at FROM sources")], "job_states": dict(db.execute("SELECT state,COUNT(*) FROM jobs GROUP BY state")), "daily_raw_record_budget": dict(db.execute("SELECT day,reserved_or_created_count FROM raw_daily_budget ORDER BY day")), "distinct_candidate_ingredient_hashes": db.execute("SELECT COUNT(DISTINCT ingredient_hash) FROM jobs WHERE ingredient_hash IS NOT NULL").fetchone()[0], "note": "처방 hash는 이 파이프라인 내 수치이며 전체 catalog 신규 처방/함량 정답 수가 아니다."}

    def lookup_url(self, url: str) -> dict | None:
        """Return a canonical URL's durable queue record without changing it."""
        with self.connect() as db:
            row = db.execute(
                "SELECT source,identity,url,state,capture,ingredient_hash FROM jobs WHERE url=?",
                (url,),
            ).fetchone()
        if row is None:
            return None
        return dict(zip(("source", "identity", "url", "state", "capture", "ingredient_hash"), row))

    def lookup_identity(self, source_id: str, identity: str) -> dict | None:
        """Resolve an already registered item despite harmless slug encoding differences."""
        with self.connect() as db:
            row = db.execute(
                "SELECT source,identity,url,state,capture,ingredient_hash FROM jobs WHERE source=? AND identity=?",
                (source_id, identity),
            ).fetchone()
        if row is None:
            return None
        return dict(zip(("source", "identity", "url", "state", "capture", "ingredient_hash"), row))


def _sha256_path(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tracked_json(path: Path, repo_root: Path, *, label: str) -> tuple[Path, dict, str]:
    root = repo_root.resolve()
    if path.suffix.lower() != ".json" or path.is_symlink() or not path.is_file():
        raise ValueError(f"{label}는 symlink가 아닌 기존 JSON 파일이어야 합니다.")
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{label}는 저장소 안에 있어야 합니다.") from exc
    top = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if Path(top).resolve() != root:
        raise ValueError("repo_root는 현재 Git 저장소의 정확한 최상위 경로여야 합니다.")
    tracked = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--error-unmatch", "--", relative.as_posix()],
        capture_output=True,
        text=True,
    )
    if tracked.returncode != 0:
        raise ValueError(f"{label}는 Git index에 추적된 파일이어야 합니다.")
    unchanged = subprocess.run(
        ["git", "-C", str(root), "diff", "--quiet", "--", relative.as_posix()]
    )
    if unchanged.returncode != 0:
        raise ValueError(f"{label} 내용은 Git index에 고정된 blob과 정확히 같아야 합니다.")
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label}가 유효한 UTF-8 JSON이 아닙니다.") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} JSON 최상위 값은 객체여야 합니다.")
    return resolved, payload, _sha256_path(resolved)


def _controlled_recapture_contract(
    config: dict, evidence_path: Path, *, repo_root: Path
) -> dict:
    evidence_path, evidence, evidence_sha256 = _tracked_json(
        evidence_path, repo_root, label="controlled recapture evidence"
    )
    if evidence.get("schema_version") != CONTROLLED_RECAPTURE_SCHEMA_VERSION:
        raise ValueError("지원하는 controlled recapture evidence schema_version이 아닙니다.")
    if evidence.get("action") != CONTROLLED_RECAPTURE_ACTION:
        raise ValueError("evidence action이 controlled recapture 계약과 다릅니다.")
    source_id = evidence.get("source_id")
    source = next(
        (item for item in config["sources"] if item.get("enabled") and item["id"] == source_id),
        None,
    )
    if source is None:
        raise ValueError("evidence source_id가 현재 활성 source 하나와 일치하지 않습니다.")
    profile_sha256 = source_profile_sha256(source)
    if evidence.get("source_profile_sha256") != profile_sha256:
        raise ValueError("evidence source profile hash가 현재 profile과 다릅니다.")
    reason = evidence.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 160 or "\n" in reason:
        raise ValueError("evidence reason은 1~160자의 한 줄 문자열이어야 합니다.")

    pin = evidence.get("selection_ledger")
    if not isinstance(pin, dict) or set(pin) != {"path", "sha256"}:
        raise ValueError("evidence에는 selection_ledger path와 sha256만 정확히 고정해야 합니다.")
    ledger_relative = pin.get("path")
    if not isinstance(ledger_relative, str) or not ledger_relative:
        raise ValueError("selection ledger path가 필요합니다.")
    ledger_path = Path(ledger_relative)
    if ledger_path.is_absolute():
        raise ValueError("selection ledger path는 저장소 상대 경로여야 합니다.")
    ledger_path, ledger, ledger_sha256 = _tracked_json(
        repo_root / ledger_path, repo_root, label="selection ledger"
    )
    if pin.get("sha256") != ledger_sha256:
        raise ValueError("selection ledger SHA-256이 고정값과 다릅니다.")
    if ledger.get("source_id") != source_id:
        raise ValueError("selection ledger source_id가 evidence와 다릅니다.")
    selected = ledger.get("selected_jobs")
    if not isinstance(selected, list) or not 1 <= len(selected) <= CONTROLLED_RECAPTURE_MAX_JOBS:
        raise ValueError("selection ledger는 1~8개의 selected_jobs를 가져야 합니다.")
    jobs: list[dict] = []
    seen_identities: set[str] = set()
    seen_urls: set[str] = set()
    for item in selected:
        if not isinstance(item, dict) or set(item) != {"identity", "canonical_url"}:
            raise ValueError("각 selected job은 identity와 canonical_url만 가져야 합니다.")
        identity, canonical_url = item.get("identity"), item.get("canonical_url")
        if not isinstance(identity, str) or not identity or not isinstance(canonical_url, str):
            raise ValueError("selected job identity와 canonical_url은 비어 있지 않은 문자열이어야 합니다.")
        normalized = normalize_product_url(
            canonical_url, discovery_url=canonical_url, source=source
        )
        if normalized != (canonical_url, identity):
            raise ValueError(f"선택 URL+identity가 현재 source canonical 계약과 정확히 다릅니다: {identity}")
        if identity in seen_identities or canonical_url in seen_urls:
            raise ValueError("selection ledger에 중복 identity 또는 URL이 있습니다.")
        seen_identities.add(identity)
        seen_urls.add(canonical_url)
        jobs.append({"identity": identity, "canonical_url": canonical_url})
    return {
        "source": source,
        "source_profile_sha256": profile_sha256,
        "reason": reason.strip(),
        "jobs": jobs,
        "evidence_path": evidence_path,
        "evidence_sha256": evidence_sha256,
        "selection_ledger_path": ledger_path,
        "selection_ledger_sha256": ledger_sha256,
    }


def controlled_recapture_from_evidence(
    config: dict,
    queue_path: Path,
    evidence_path: Path,
    *,
    repo_root: Path = ROOT,
    state_path: Path | None = None,
) -> dict:
    """Apply one bounded, tracked, current-profile recapture authorization."""
    if not queue_path.is_file():
        raise ValueError("영속 큐가 없습니다.")
    contract = _controlled_recapture_contract(config, evidence_path, repo_root=repo_root)
    source = contract["source"]
    collection_path = state_path or repo_root / config["state_path"]
    queue = Queue(queue_path)
    with collection_state_lock(collection_path):
        state = read_collection_state(collection_path)
        members = sorted(collection_group_members(source["canonical_host"], state))
        access_states = {
            member: state["domains"].get(member, {}).get("status", "active")
            for member in members
        }
        blocked = {name: value for name, value in access_states.items() if value != "active"}
        if blocked:
            raise ValueError(f"source 수집 그룹이 access-active 상태가 아닙니다: {blocked}")

        with queue.connect() as db:
            source_row = db.execute(
                "SELECT profile_hash FROM sources WHERE id=?", (source["id"],)
            ).fetchone()
        if source_row is None or source_row[0] != contract["source_profile_sha256"]:
            raise ValueError("영속 큐 source profile hash가 현재 profile과 다릅니다.")
        for job in contract["jobs"]:
            row = queue.lookup_identity(source["id"], job["identity"])
            if row is None or row["url"] != job["canonical_url"] or row["state"] != "previously_seen":
                observed = None if row is None else {"url": row["url"], "state": row["state"]}
                raise ValueError(
                    f"선택 작업은 큐의 정확 URL+previously_seen 상태여야 합니다: "
                    f"{job['identity']}={observed}"
                )

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = queue_path.with_name(f"queue.pre-controlled-recapture-{stamp}.sqlite3")
        queue.backup(backup_path)
        backup_sha256 = _sha256_path(backup_path)
        result = queue.controlled_recapture(
            source_id=source["id"],
            source_profile_sha256=contract["source_profile_sha256"],
            jobs=contract["jobs"],
            reason=contract["reason"],
            evidence_path=str(contract["evidence_path"]),
            evidence_sha256=contract["evidence_sha256"],
            selection_ledger_path=str(contract["selection_ledger_path"]),
            selection_ledger_sha256=contract["selection_ledger_sha256"],
            queue_backup_path=str(backup_path),
            queue_backup_sha256=backup_sha256,
        )
    result.update({
        "source_profile_sha256": contract["source_profile_sha256"],
        "evidence_path": str(contract["evidence_path"]),
        "evidence_sha256": contract["evidence_sha256"],
        "selection_ledger_path": str(contract["selection_ledger_path"]),
        "selection_ledger_sha256": contract["selection_ledger_sha256"],
        "queue_backup": str(backup_path),
        "queue_backup_sha256": backup_sha256,
        "access_states": access_states,
        "network_requests_performed": 0,
        "history_deleted": False,
    })
    return result


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text())
    maximum_groups = config_loader.load("public_fact_concurrency")["maximum_independent_groups"]
    if not 1 <= config["max_parallel_sites"] <= maximum_groups or not 1 <= config["batch_size"] <= 30 or not 1 <= config["canary_size"] <= 30:
        raise ValueError("사이트 동시성 1~3 / batch 1~30 계약 위반")
    if type(config.get("maximum_daily_raw_records")) is not int or not 1 <= config["maximum_daily_raw_records"] <= 1000:
        raise ValueError("일일 raw record 상한은 1~1000이어야 합니다.")
    try:
        ZoneInfo(config["reporting_timezone"])
    except (KeyError, ValueError) as exc:
        raise ValueError("유효한 reporting timezone이 필요합니다.") from exc
    if (ROOT / config["state_path"]).resolve() != (ROOT / "build/public_fact_worker/collector_state.json").resolve():
        raise ValueError("기존 공유 수집 이력을 사용해야 합니다.")
    if not (ROOT / config["output_dir"]).resolve().is_relative_to((ROOT / "build").resolve()):
        raise ValueError("출력은 build 아래로 제한합니다.")
    ids = [s["id"] for s in config["sources"]]
    if len(ids) != len(set(ids)):
        raise ValueError("source ID 중복")
    for source in config["sources"]:
        _validate_job_overrides(source)
        for url in source["discovery"]["urls"]:
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.hostname != source["canonical_host"] or parsed.username or parsed.password:
                raise ValueError("발견 seed는 확인된 공식 host의 HTTPS URL이어야 합니다.")
    return config


def _product_href_provenance(raw: str, *, discovery_url: str, source: dict) -> tuple[str, dict] | None:
    """Retain a public product link, not tracking/session credentials in its URL.

    Discovery behavior still uses the existing canonicalizer. Provenance keeps
    the observed product path but only query facts that exactly agree with its
    validated canonical identity. The decoded href hash preserves a comparison
    handle without retaining discarded query/fragment/parameter plaintext.
    """
    parsed = urlparse(urljoin(discovery_url, raw))
    if parsed.username or parsed.password:
        return None
    normalized = normalize_product_url(raw, discovery_url=discovery_url, source=source)
    if normalized is None:
        return None
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    allowed_pairs = set(parse_qsl(urlparse(normalized[0]).query, keep_blank_values=True))
    retained = [pair for pair in pairs if pair in allowed_pairs]
    url = urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", urlencode(retained), ""))
    return normalized[0], {
        "url": url,
        "original_href_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "query_parameters_removed": len(retained) != len(pairs),
        "fragment_removed": bool(parsed.fragment),
        "path_parameters_removed": bool(parsed.params),
    }


def discover_registered(source: dict, fetcher: DiscoveryFetcher, *, progress: dict | None = None,
                        checkpoint=None, restart=False) -> tuple[list[dict], list[dict]]:
    """Bounded discovery resumes its durable frontier, never silently truncates it.

    Results include the entire current sweep so a crash between a successful page
    checkpoint and Queue.enqueue does not lose the page's products. The caller
    schedules pending frontiers immediately and exhausted sweeps only after its
    configured rediscovery interval with restart=True. Exhausted progress otherwise
    returns cached products for recovery after a checkpoint/enqueue interruption.
    """
    seeds = list(source["discovery"]["urls"])
    follow_pattern = source["discovery"].get("follow_url_pattern")
    maximum = int(source["discovery"].get("maximum_pages", len(seeds)))
    if not 1 <= maximum <= 30 or len(seeds) > maximum:
        raise ValueError("발견 회차는 최대 30개 목록/sitemap 페이지입니다.")
    if progress is not None:
        if not isinstance(progress, dict) or progress.get("version") != 1 or progress.get("source_id") != source["id"]:
            raise ValueError("발견 frontier의 버전/출처가 일치하지 않습니다.")
        if any(not isinstance(progress.get(key), list) for key in ("pending", "visited", "jobs", "evidence")) or not isinstance(progress.get("exhausted"), bool):
            raise ValueError("발견 frontier가 손상되었습니다.")
        if progress["exhausted"] != (not progress["pending"]):
            raise ValueError("발견 frontier 소진 상태가 일치하지 않습니다.")
    if restart and progress is not None and not progress["exhausted"]:
        raise ValueError("미완료 발견 frontier를 새 탐색으로 덮어쓸 수 없습니다.")
    if progress is None or restart:
        progress = {"version": 1, "source_id": source["id"], "pending": seeds,
                    "visited": [], "jobs": [], "evidence": [], "exhausted": not seeds,
                    "started_at": now(), "completed_at": None}
    else:
        progress = json.loads(json.dumps(progress))
    pending = list(progress["pending"])
    visited = set(progress["visited"])
    jobs = {job["job_id"]: job for job in progress["jobs"]}
    evidence = list(progress["evidence"])
    for url in pending + list(visited):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != source["canonical_host"] or parsed.username or parsed.password or not (url in seeds or (follow_pattern and re.fullmatch(follow_pattern, url))):
            raise ValueError("저장된 발견 frontier가 등록된 공식 URL 계약을 벗어났습니다.")

    def save():
        progress.update(pending=list(pending), visited=sorted(visited), jobs=list(jobs.values()),
                        evidence=list(evidence), exhausted=not pending, updated_at=now())
        if not pending and progress.get("completed_at") is None:
            progress["completed_at"] = now()
        if checkpoint is not None:
            # A callback may retain this value; do not mutate previous checkpoints.
            checkpoint(json.loads(json.dumps(progress)))

    save()

    class Recorder:
        response = None

        def fetch(self, url, allowed_content_types):
            self.response = fetcher.fetch(url, allowed_content_types)
            return self.response

    pages = 0
    while pending and pages < maximum:
        # Keep the current URL pending until fetching AND parsing succeed. A
        # cooldown/exception must not silently mark an unseen page visited.
        url = pending[0]
        if url in visited:
            pending.pop(0)
            save()
            continue
        recorder = Recorder()
        profile = {**source, "discovery": {**source["discovery"], "urls": [url]}}
        found, observations = discover_source(profile, recorder)
        response = recorder.response
        links = _xml_locations(response.body) if source["discovery"]["kind"] == "xml_urlset" else _html_links(response.body, response.content_type)
        observed_urls: dict[str, list[dict]] = {}
        for raw in links:
            # Only matching public product URL metadata is retained, never link
            # text, marketing, reviews, credentials or unrelated navigation.
            provenance = _product_href_provenance(raw, discovery_url=url, source=source)
            if provenance:
                normalized_url, record = provenance
                records = observed_urls.setdefault(normalized_url, [])
                if record not in records:
                    records.append(record)
        for job in found:
            saved = jobs.setdefault(job["job_id"], job)
            normalized = normalize_product_url(job["url"], discovery_url=url, source=source)
            aliases = observed_urls.get(normalized[0], []) if normalized else []
            if aliases:
                observation = {"discovery_url": url, "response_body_sha256": response.body_sha256,
                               "observed_product_urls": sorted({alias["url"] for alias in aliases}),
                               "observed_product_url_records": sorted(aliases, key=lambda alias: (alias["url"], alias["original_href_sha256"]))}
                provenance = saved.setdefault("discovery_evidence", [])
                if observation not in provenance:
                    provenance.append(observation)
        evidence.extend(observations)
        if follow_pattern:
            for raw in links:
                linked = urljoin(url, raw).split("#", 1)[0]
                parsed = urlparse(linked)
                if parsed.scheme == "https" and parsed.hostname == source["canonical_host"] and not parsed.username and not parsed.password and re.fullmatch(follow_pattern, linked) and linked not in visited and linked not in pending:
                    pending.append(linked)
        pending.pop(0)
        visited.add(url)
        pages += 1
        save()
    return list(jobs.values()), evidence


def known_urls(config: dict) -> set[str]:
    urls = set()
    # 정본이 누락되면 빈 데이터로 재수집하지 않는다. 모든 이력 입력은 명시한다.
    for entry in config["history_inputs"]:
        payload = json.loads((ROOT / entry["path"]).read_text())
        if entry["kind"] == "source_ledger":
            urls.update(c["ingredient_source_url"] for c in payload["source_candidates"])
        elif entry["kind"] == "result":
            urls.update(c["ingredient_source_url"] for c in payload["candidates"])
        elif entry["kind"] == "manifest":
            urls.update(j["url"] for j in payload["jobs"])
        else:
            raise ValueError("알 수 없는 history input")
    return urls


def lookup_registered_url(config: dict, queue: Queue | None, raw_url: str, *, known: set[str] | None = None) -> dict:
    """Canonical preflight for avoiding duplicate standalone collection.

    Only a URL matching exactly one enabled registered source is accepted. The
    original query is never returned; tracker/session parameters are discarded
    by the existing source canonicalizer before queue/history comparison.
    """
    matches = []
    for source in config["sources"]:
        if not source.get("enabled"):
            continue
        normalized = normalize_product_url(raw_url, discovery_url=raw_url, source=source)
        if normalized is not None:
            matches.append((source["id"], normalized[0], normalized[1]))
    if len(matches) != 1:
        raise ValueError("URL이 활성 공식 source 계약 하나와 정확히 일치해야 합니다.")
    source_id, canonical_url, identity = matches[0]
    record = queue.lookup_url(canonical_url) if queue is not None else None
    if record is None and queue is not None:
        record = queue.lookup_identity(source_id, identity)
    history = known_urls(config) if known is None else known
    history_keys = {unquote(url) for url in history}
    return {
        "source": source_id,
        "identity": identity,
        "canonical_url": canonical_url,
        "queue_record": record,
        "known_from_history": unquote(canonical_url) in history_keys,
        "standalone_request_needed": record is None and unquote(canonical_url) not in history_keys,
        "note": "false means reuse/reconcile existing evidence before any network request",
    }


def _validate_job_overrides(source: dict) -> None:
    overrides = source.get("job_overrides", {})
    allowed = {"html_scope_css", "scope_field_selectors", "fact_extractors", "product_version_hint"}
    if not isinstance(overrides, dict):
        raise ValueError("job_overrides는 명시 제품 식별자별 계약이어야 합니다.")
    for identity, override in overrides.items():
        if not isinstance(identity, str) or not identity or not isinstance(override, dict) or not override or set(override) - allowed:
            raise ValueError("제품 override는 사실 추출 계약만 변경할 수 있습니다.")
        if "html_scope_css" in override and (not isinstance(override["html_scope_css"], str) or not override["html_scope_css"].strip()):
            raise ValueError("제품 override로 사실 범위를 해제할 수 없습니다.")
        selectors = override.get("scope_field_selectors")
        if "scope_field_selectors" in override and (not isinstance(selectors, dict) or not selectors or any(not isinstance(key, str) or not isinstance(value, str) or not value.strip() for key, value in selectors.items())):
            raise ValueError("제품 override 필드는 비어 있지 않은 명시 selector여야 합니다.")
        extractors = override.get("fact_extractors")
        if not isinstance(extractors, dict):
            raise ValueError("제품 override의 사실 추출 계약이 필요합니다.")
        name = extractors.get("product_name")
        if not isinstance(name, dict) or name.get("kind") != "exact_text" or not isinstance(name.get("value"), str) or not name["value"].strip():
            raise ValueError("제품 override에는 원문으로 확인한 정확 제품명 계약이 필요합니다.")


def enrich_job(source: dict, job: dict) -> dict:
    job["fact_extractors"].update(source.get("additional_fact_extractors", {}))
    for key in ("html_scope_css", "scope_field_selectors"):
        if key in source:
            job[key] = source[key]
    if source.get("job_overrides"):
        _validate_job_overrides(source)
        normalized = normalize_product_url(job["url"], discovery_url=job["url"], source=source)
        if normalized is None:
            raise ValueError("제품 override 대상 URL이 source 계약을 벗어났습니다.")
        override = source["job_overrides"].get(normalized[1], {})
        for key, value in override.items():
            value = json.loads(json.dumps(value))
            if key == "fact_extractors":
                job[key].update(value)
            else:
                job[key] = value
    return job


def defer_or_pause(config: dict, source: dict, queue: Queue, reason: str, retry_url: str | None = None):
    """정본 차단 상태가 기한 있는 재개를 허용할 때만 큐를 예약한다."""
    path = ROOT / config["state_path"]
    with collection_state_lock(path):
        state = read_collection_state(path)
    members = collection_group_members(source["canonical_host"], state)
    rows = [state["domains"].get(domain, {}) for domain in members]
    if any(row.get("status") in {"review_required", "stopped"} for row in rows):
        queue.state(source["id"], "paused", reason)
        return
    resumes = [row["resume_at"] for row in rows if row.get("status") == "cooldown" and row.get("resume_at")]
    if resumes:
        queue.defer(source["id"], reason, max(resumes, key=datetime.fromisoformat), retry_url)
        return
    today = datetime.now(timezone.utc).date()
    used = sum(state["daily_requests"].get(today.isoformat(), {}).get(domain, 0) for domain in members)
    cap = config_loader.load("ingredient_source_policy")["branching_policy"]["collection_limits"]["daily_request_cap_per_domain"]
    if used >= cap:
        resume = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).isoformat()
        queue.defer(source["id"], "daily_budget_exhausted", resume, retry_url)
    else:
        queue.state(source["id"], "paused", reason)


def process_source(config: dict, source: dict, queue: Queue, known: set[str], stop: Path) -> None:
    sid = source["id"]
    if queue.source(sid)[0] == "paused" or stop.exists() or not queue.resume_due(sid):
        return
    output = ROOT / config["output_dir"]
    policy = source_policy(config)
    try:
        _, _, checked_at = queue.source(sid)
        interval = config["discovery_interval_hours"] * 3600
        progress = queue.discovery_progress(sid)
        collector = ScopedCollector(policy, state_path=ROOT / config["state_path"])
        # 마지막 성공 페이지 checkpoint와 enqueue 사이 강제종료도 복구한다.
        if progress:
            recovered = [enrich_job(source, json.loads(json.dumps(job))) for job in progress["jobs"]]
            for job in recovered:
                collector._validate_job(job)
            queue.enqueue(source, recovered, known)
        completed_at = progress.get("completed_at") if progress else checked_at
        due = not completed_at or (datetime.now(timezone.utc) - datetime.fromisoformat(completed_at)).total_seconds() >= interval
        if (progress and progress["pending"]) or due:
            queue.state(sid, "discovering")
            fetcher = DiscoveryFetcher(policy, ROOT / config["state_path"], stop)
            jobs, evidence = discover_registered(source, fetcher, progress=progress,
                checkpoint=lambda value: queue.save_discovery_progress(sid, value),
                restart=bool(progress and progress["exhausted"] and due))
            jobs = [enrich_job(source, job) for job in jobs]
            collector = ScopedCollector(policy, state_path=ROOT / config["state_path"])
            for job in jobs:
                collector._validate_job(job)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            _atomic_write_json(output / sid / f"discovery-{timestamp}.json", {"obtained_at": now(), "evidence": evidence, "jobs": jobs})
            queue.enqueue(source, jobs, known)
            queue.state(sid, "active", checked=True)
        collector = ScopedCollector(policy, state_path=ROOT / config["state_path"])
        gate = config_loader.load("public_fact_auto_expansion")["quality_gate"]
        attempts = 0
        while not stop.exists() and attempts < config["max_products_per_site_cycle"]:
            continuation = queue.has_passed(sid)
            batch_size = config["batch_size"] if continuation else config["canary_size"]
            batch_id, jobs = queue.claim(sid, min(batch_size, config["max_products_per_site_cycle"] - attempts))
            if not jobs:
                queue.state(sid, "waiting_for_new_urls")
                return
            queue.state(sid, "collecting")
            batch_output = output / sid / f"batch-{batch_id:06d}"
            _atomic_write_json(batch_output / "manifest.json", {"version": 1, "jobs": jobs})
            aggregate = {"results": [], "candidates": []}
            for job in jobs:
                if stop.exists():
                    # 남은 reserved 작업은 재시작 시 자동 재요청하지 않고 검토한다.
                    queue.state(sid, "paused", "operator_stop_mid_batch")
                    return
                local_now = datetime.now(ZoneInfo(config["reporting_timezone"]))
                budget_day = local_now.date().isoformat()
                if not queue.reserve_raw_slot(budget_day, config["maximum_daily_raw_records"]):
                    next_midnight = datetime.combine(
                        local_now.date() + timedelta(days=1), datetime.min.time(),
                        tzinfo=ZoneInfo(config["reporting_timezone"]),
                    ).astimezone(timezone.utc).isoformat()
                    queue.defer(sid, "daily_raw_record_cap_reached", next_midnight)
                    return
                collector.scope = job.get("html_scope_css")
                collector.field_selectors = job.get("scope_field_selectors")
                try:
                    captured = collector.collect({"version": 1, "jobs": [job]})
                except CollectionPolicyError as exc:
                    # Scoped extraction previously lost the failed job itself,
                    # leaving it indistinguishable from unsent reserved jobs.
                    # Preserve a failure record; do not retry, skip the gate,
                    # invent response facts, or claim network dispatch occurred.
                    captured = {"results": [{"job_id": job["job_id"], "url": job["url"],
                        "status": "collection_policy_error", "reason": f"{type(exc).__name__}: {exc}",
                        "recorded_at": now(), "network_dispatch_confirmed": None}], "candidates": [],
                        "catalog_write_performed": False, "owner_verification_performed": False,
                        "recommendation_eligibility_granted": False}
                captured["extraction_contract"] = job
                capture = batch_output / f"{job['job_id']}.json"
                _atomic_write_json(capture, captured)
                queue.finish(sid, job, captured, capture)
                if captured["results"][0]["status"] not in {"candidate_created", "captured_but_fact_validation_failed"}:
                    queue.release_raw_slot(budget_day)
                aggregate["results"].extend(captured["results"])
                aggregate["candidates"].extend(captured["candidates"])
                _atomic_write_json(batch_output / "result.json", aggregate)
                attempts += 1
                print(sid, job["job_id"], captured["results"][0]["status"], flush=True)
                if captured["results"][0]["status"] not in {"candidate_created", "captured_but_fact_validation_failed"}:
                    reason = captured["results"][0].get("reason", "access_or_extraction_signal")
                    if captured["results"][0]["status"] == "collection_policy_error":
                        queue.state(sid, "paused", reason)
                    else:
                        defer_or_pause(config, source, queue, reason, job["url"])
                    return
            # 정상 마지막 1~2건은 같은 profile의 최근 관측창으로 평가한다.
            # 전체 표본도 적으면 성공을 선언하지 않고 다음 새 URL까지 보류한다.
            evaluation = aggregate if len(aggregate["results"]) >= gate["minimum_evaluated_jobs"] else queue.recent_quality_window(sid, config["canary_size"])
            assessment = evaluate_quality(evaluation, gate, continuation=continuation)
            assessment["evaluation_scope"] = "batch" if evaluation is aggregate else "current_effective_contract_recent_observations"
            if evaluation is not aggregate:
                assessment["quality_window_provenance"] = evaluation["quality_window_provenance"]
            queue.assess(batch_id, assessment)
            _atomic_write_json(batch_output / "quality.json", assessment)
            if not assessment["passed"]:
                if assessment["reasons"] == ["too_few_evaluated_jobs"]:
                    queue.state(sid, "waiting_for_new_urls", "quality_sample_pending")
                else:
                    queue.state(sid, "paused", "quality_gate_requires_ai_review")
                return
        queue.state(sid, "active", "cycle_budget_reached")
    except WorkerStopped:
        # Discovery keeps the current URL pending until both fetch and parsing
        # finish, so a graceful operator stop is safe to resume.  Do not turn
        # an ordinary process stop into a permanent source-policy pause.
        queue.state(sid, "active", "operator_stop_after_discovery_checkpoint")
    except SourceStopped as exc:
        defer_or_pause(config, source, queue, str(exc))
    except Exception as exc:
        queue.state(sid, "paused", f"{type(exc).__name__}: {exc}")


def run(config_path: Path, once=False) -> None:
    config = load_config(config_path)
    output = ROOT / config["output_dir"]
    output.mkdir(parents=True, exist_ok=True)
    pid_path, stop = output / "worker.pid", output / "STOP"
    _acquire_pid(pid_path)
    try:
        queue = Queue(output / "queue.sqlite3")
        sources = [s for s in config["sources"] if s.get("enabled")]
        for source in sources:
            queue.register(source)
        known = known_urls(config)
        while not stop.exists():
            with ThreadPoolExecutor(max_workers=config["max_parallel_sites"]) as pool:
                futures = [pool.submit(process_source, config, source, queue, known, stop) for source in sources]
                for future in futures:
                    future.result()
            _atomic_write_json(output / "summary.json", {"at": now(), "uses_language_model": False, "catalog_write_performed": False, **queue.snapshot()})
            # Optional existing-worker sink: no new daemon and no consumer credentials.
            # Failures preserve source states and retry idempotently next scheduler cycle.
            if config_loader.load("persistent_catalog").get("sync_enabled") is True:
                try:
                    from tools.publish_product_catalog import repository, sync
                    result = sync(repository())
                    _atomic_write_json(output / "catalog_sync.json", {"at": now(), "status": "synced", **result})
                except Exception as exc:
                    _atomic_write_json(output / "catalog_sync.json", {"at": now(), "status": "retry_required", "error_type": type(exc).__name__})
            if once:
                return
            for _ in range(config["scheduler_poll_seconds"]):
                if stop.exists():
                    break
                time.sleep(1)
    finally:
        _release_pid(pid_path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["start", "run", "once", "status", "lookup", "stop", "controlled-recapture", "reconcile-missing-facts", "reconcile-response-size", "reconcile-multiple-options", "reconcile-transient-dns"])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--url", help="lookup용 공식 상품 URL; 네트워크 요청 없음")
    parser.add_argument("--source", help="예외 조정 대상 source ID")
    parser.add_argument("--identity", help="예외 조정 대상 source 내부 상품 identity")
    parser.add_argument("--evidence", type=Path, help="명령별 필수 evidence JSON")
    parser.add_argument("--option-label", action="append", default=[], help="캡처에 명시된 서로 다른 옵션명; 두 번 이상 지정")
    args = parser.parse_args()
    config = load_config(args.config)
    output = ROOT / config["output_dir"]
    output.mkdir(parents=True, exist_ok=True)
    if args.command in {"run", "once"}:
        run(args.config, once=args.command == "once")
    elif args.command == "start":
        if _alive(_pid(output / "worker.pid")):
            raise ValueError("이미 실행 중입니다.")
        if (output / "STOP").exists():
            raise ValueError("운영자가 중단한 파이프라인입니다. 중단 사유 검토 없이 재개하지 않습니다.")
        with (output / "worker.log").open("a") as log:
            process = subprocess.Popen([sys.executable, "-m", "tools.public_fact_pipeline", "run", "--config", str(args.config.resolve())], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        print(json.dumps({"dispatched_pid": process.pid, "status_confirmation_required": True}))
    elif args.command == "lookup":
        if not args.url:
            raise ValueError("lookup에는 --url이 필요합니다.")
        queue_path = output / "queue.sqlite3"
        queue = Queue(queue_path) if queue_path.exists() else None
        print(json.dumps(lookup_registered_url(config, queue, args.url), ensure_ascii=False, indent=2))
    elif args.command == "controlled-recapture":
        if not args.evidence:
            raise ValueError("controlled-recapture에는 --evidence가 필요합니다.")
        evidence_path = args.evidence if args.evidence.is_absolute() else ROOT / args.evidence
        result = controlled_recapture_from_evidence(
            config,
            output / "queue.sqlite3",
            evidence_path,
            repo_root=ROOT,
            state_path=ROOT / config["state_path"],
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "reconcile-missing-facts":
        if not args.source or not args.identity or not args.evidence:
            raise ValueError("reconcile-missing-facts에는 --source, --identity, --evidence가 필요합니다.")
        queue_path = output / "queue.sqlite3"
        if not queue_path.exists():
            raise ValueError("영속 큐가 없습니다.")
        evidence_path = args.evidence if args.evidence.is_absolute() else ROOT / args.evidence
        backup = queue_path.with_name(
            f"queue.pre-missing-fact-reconcile-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.sqlite3"
        )
        shutil.copy2(queue_path, backup)
        result = Queue(queue_path).exclude_missing_fact_after_inspection(
            args.source, args.identity, evidence_path
        )
        result["queue_backup"] = str(backup)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "reconcile-response-size":
        if not args.source or not args.identity:
            raise ValueError("reconcile-response-size에는 --source, --identity가 필요합니다.")
        source = next((item for item in config["sources"] if item["id"] == args.source), None)
        if source is None:
            raise ValueError("등록되지 않은 source입니다.")
        queue_path = output / "queue.sqlite3"
        backup = queue_path.with_name(
            f"queue.pre-response-size-reconcile-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.sqlite3"
        )
        shutil.copy2(queue_path, backup)
        result = Queue(queue_path).exclude_response_size_after_state_evidence(
            args.source, args.identity, ROOT / config["state_path"], source["canonical_host"]
        )
        result["queue_backup"] = str(backup)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "reconcile-multiple-options":
        if not args.source or not args.identity or len(args.option_label) < 2:
            raise ValueError("reconcile-multiple-options에는 source, identity, option-label 두 개 이상이 필요합니다.")
        queue_path = output / "queue.sqlite3"
        backup = queue_path.with_name(
            f"queue.pre-multiple-options-reconcile-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.sqlite3"
        )
        shutil.copy2(queue_path, backup)
        result = Queue(queue_path).exclude_multiple_options_after_capture(
            args.source, args.identity, args.option_label
        )
        for batch_id, assessment in result["invalidated_batch_assessments"].items():
            quality_path = output / args.source / f"batch-{int(batch_id):06d}" / "quality.json"
            if quality_path.exists():
                _atomic_write_json(quality_path, assessment)
        result["queue_backup"] = str(backup)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "reconcile-transient-dns":
        if not args.source or not args.identity:
            raise ValueError("reconcile-transient-dns에는 --source와 --identity가 필요합니다.")
        queue_path = output / "queue.sqlite3"
        if not queue_path.exists():
            raise ValueError("영속 큐가 없습니다.")
        backup = queue_path.with_name(
            f"queue.pre-transient-dns-reconcile-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.sqlite3"
        )
        shutil.copy2(queue_path, backup)
        result = Queue(queue_path).reconcile_transient_dns_failure(args.source, args.identity)
        result["queue_backup"] = str(backup)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "stop":
        (output / "STOP").touch()
        print("중단 요청: 현재 요청 이후 다음 작업 전에 멈춥니다.")
    else:
        snapshot = Queue(output / "queue.sqlite3").snapshot() if (output / "queue.sqlite3").exists() else {}
        print(json.dumps({"process_alive": _alive(_pid(output / "worker.pid")), **snapshot}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
