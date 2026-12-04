"""수집 상태의 프로세스 간 잠금과 명시적·비파괴 상태 병합.

기본 명령은 dry-run 계획만 쓴다. --apply는 입력을 다시 읽어 검사한 뒤 공유 상태의
이전 바이트를 백업하고 교체한다. 과거 개별 상태 파일은 수정하거나 삭제하지 않는다.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Callable, Iterator, Mapping

from skin_engine import config_loader


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def collection_state_lock(path: Path) -> Iterator[None]:
    # 이 잠금 안에서는 짧은 상태 읽기/병합/저장만 한다. 네트워크/대기는
    # collection_group_lock으로 보호해야 독립 공식몰끼리 진행할 수 있다.
    lock_path = path.resolve().with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lease, fcntl.LOCK_UN)


def _host(value: str) -> str:
    host = str(value).lower().rstrip(".")
    if not host or any(char in host for char in "/:@ "):
        raise ValueError("수집 그룹에는 URL 대신 정상화한 hostname이 필요합니다.")
    return host


def _group_config() -> dict[str, str]:
    config = config_loader.load("public_fact_concurrency")
    if config.get("version") != 1 or not isinstance(config.get("groups"), dict):
        raise ValueError("유효한 수집 동시성 그룹 설정이 필요합니다.")
    groups: dict[str, str] = {}
    for canonical, aliases in config["groups"].items():
        canonical = _host(canonical)
        if not isinstance(aliases, list) or canonical not in aliases:
            raise ValueError("수집 그룹은 canonical host를 포함한 별칭 배열이어야 합니다.")
        for alias in aliases:
            alias = _host(alias)
            if alias in groups:
                raise ValueError(f"중복 수집 그룹 별칭: {alias}")
            groups[alias] = canonical
    return groups


def collection_group(domain: str) -> str:
    """등록되지 않은 host는 독립 그룹이며 임의 subdomain 추정은 하지 않는다."""
    host = _host(domain)
    return _group_config().get(host, host)


def collection_group_members(domain: str, state: Mapping[str, Any] | None = None) -> set[str]:
    aliases = _group_config()
    host = _host(domain)
    canonical = aliases.get(host, host)
    members = {name for name, group in aliases.items() if group == canonical} | {host}
    if state is not None:
        # 과거 대소문자/trailing-dot 이력도 다른 서버로 취급하지 않는다.
        names = set(state["domains"])
        for counts in state["daily_requests"].values():
            names.update(counts)
        members.update(name for name in names if aliases.get(_host(name), _host(name)) == canonical)
    return members


@contextmanager
def collection_group_lock(path: Path, domain: str) -> Iterator[None]:
    """같은 서비스의 모바일/PC host를 프로세스 간 하나의 장기 lease로 묶는다."""
    digest = hashlib.sha256(collection_group(domain).encode("utf-8")).hexdigest()
    group_path = path.resolve().parent / (path.name + ".groups") / digest
    with collection_state_lock(group_path):
        yield


@contextmanager
def collection_network_slot(path: Path, *, sleep: Callable[[float], None] = time.sleep) -> Iterator[int]:
    """모든 worker의 실제 네트워크 요청 수를 제한한다. 간격 대기 전에 잡지 않는다.

    flock은 정상 종료뿐 아니라 프로세스 사망 시에도 OS가 반환하므로 stale PID
    semaphore 복구가 필요 없다. 공유 상태와 같은 경로를 쓰는 모든 진입점에 적용한다.
    """
    config = config_loader.load("public_fact_concurrency")
    maximum = config.get("maximum_independent_groups")
    delay = float(config.get("network_slot_poll_seconds", 0))
    if type(maximum) is not int or maximum < 1 or not math.isfinite(delay) or delay <= 0:
        raise ValueError("네트워크 slot 수와 양수 polling 간격이 필요합니다.")
    directory = path.resolve().parent / (path.name + ".network-slots")
    directory.mkdir(parents=True, exist_ok=True)
    while True:
        for slot in range(maximum):
            lease = (directory / f"{slot}.lock").open("a+", encoding="utf-8")
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lease.close()
                continue
            except BaseException:
                lease.close()
                raise
            try:
                yield slot
            finally:
                try:
                    fcntl.flock(lease, fcntl.LOCK_UN)
                finally:
                    lease.close()
            return
        sleep(delay)


def read_collection_state(path: Path) -> dict[str, Any]:
    # 새 테스트/명시적 신규 상태만 초기화한다. 존재하지만 깨진 파일은 복원하지 않는다.
    shared = Path(config_loader.load("public_fact_shared_state")["shared_state_path"])
    shared = (shared if shared.is_absolute() else ROOT / shared).resolve()
    if not path.exists() and path.resolve() == shared:
        raise ValueError("운영 공유 수집 상태가 없습니다. 차단/요청 이력을 빈 값으로 초기화하지 않습니다.")
    value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "version": 2, "domains": {}, "daily_requests": {}, "events": [],
    }
    return deepcopy(_validate_state(value))


class CollectionStateTransaction:
    """호출자는 동일 group lease를 보유해야 한다. 전역 잠금은 I/O에만 쓴다.

    다른 그룹이 요청 중 저장한 counters/events/차단 이력을 덮지 않는다. 동일 그룹을
    구버전 무잠금 프로그램/마이그레이션이 바꿨다면 계속 요청하지 않고 fail closed다.
    """

    def __init__(self, path: Path, domain: str) -> None:
        self.path, self.domain = path, _host(domain)
        with collection_state_lock(path):
            self._existed = path.exists()
            self.state = read_collection_state(path)
        self._saved = deepcopy(self.state)

    def save(self, state: Mapping[str, Any]) -> None:
        _validate_state(state)
        members = collection_group_members(self.domain, state)
        before = self._saved
        # Each save starts at our own last checkpoint, not the whole shared snapshot.
        # No record removal or unrelated-domain mutation is an authorized operation.
        for name in set(before["domains"]) | set(state["domains"]):
            if name not in members and before["domains"].get(name) != state["domains"].get(name):
                raise ValueError("수집 transaction이 다른 그룹의 상태를 변경했습니다.")
            if name in before["domains"] and name not in state["domains"]:
                raise ValueError("수집 transaction은 도메인 이력을 삭제할 수 없습니다.")
        if state["events"][:len(before["events"])] != before["events"]:
            raise ValueError("수집 transaction은 이전 사건 이력을 삭제/수정할 수 없습니다.")
        events = state["events"][len(before["events"]):]
        if any(event.get("domain") not in members for event in events):
            raise ValueError("수집 transaction의 사건은 해당 그룹에 속해야 합니다.")
        with collection_state_lock(self.path):
            if self._existed and not self.path.exists():
                raise ValueError("수집 중 공유 상태가 사라졌습니다. 빈 이력으로 재개하지 않습니다.")
            merged = read_collection_state(self.path)
            members.update(collection_group_members(self.domain, merged))
            for name in members:
                if merged["domains"].get(name) != before["domains"].get(name):
                    raise ValueError("같은 수집 그룹 상태가 lease 밖에서 변경되었습니다. 구버전 worker/마이그레이션을 확인하세요.")
                if name in state["domains"]:
                    merged["domains"][name] = deepcopy(state["domains"][name])
            for day in set(before["daily_requests"]) | set(state["daily_requests"]):
                old_counts = before["daily_requests"].get(day, {})
                counts = state["daily_requests"].get(day, {})
                target = merged["daily_requests"].setdefault(day, {})
                for name in set(old_counts) | set(counts):
                    delta = counts.get(name, 0) - old_counts.get(name, 0)
                    if delta < 0 or (delta and name not in members):
                        raise ValueError("수집 transaction은 요청 이력을 줄이거나 다른 그룹 예산을 변경할 수 없습니다.")
                    if name in members and target.get(name, 0) != old_counts.get(name, 0):
                        raise ValueError("같은 수집 그룹 요청 예산이 lease 밖에서 변경되었습니다.")
                    if delta:
                        target[name] = target.get(name, 0) + delta
            merged["events"].extend(deepcopy(events))
            merged["version"] = 2
            _atomic_write(self.path, _validate_state(merged))
            self._existed = True
        self._saved = deepcopy(state)


def _timestamp(value: Any) -> datetime:
    result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("수집 상태 timestamp에는 timezone이 필요합니다.")
    return result


def _latest(*values: Any) -> Any:
    present = [value for value in values if value is not None]
    return max(present, key=_timestamp) if present else None


def _validate_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("version") not in {1, 2}:
        raise ValueError("유효한 version 1/2 수집 상태 객체가 필요합니다.")
    if not isinstance(value.get("domains"), dict) or not isinstance(value.get("daily_requests"), dict) or not isinstance(value.get("events"), list):
        raise ValueError("상태의 domains/daily_requests/events 구조가 올바르지 않습니다.")
    if any(not isinstance(event, dict) for event in value["events"]):
        raise ValueError("수집 사건 이력은 객체 배열이어야 합니다.")
    for record in value["domains"].values():
        if not isinstance(record, dict) or record.get("status") not in {"active", "cooldown", "review_required", "stopped"}:
            raise ValueError("알 수 없는 domain 상태는 병합하지 않습니다.")
        for key in ("last_request_at", "updated_at", "resume_at"):
            if record.get(key) is not None:
                _timestamp(record[key])
        if record["status"] == "cooldown" and not record.get("resume_at"):
            raise ValueError("cooldown 상태에는 resume_at이 필요합니다.")
        if not isinstance(record.get("signals", {}), dict):
            raise ValueError("domain signals는 객체여야 합니다.")
        multiplier = float(record.get("rate_multiplier", 1))
        if not math.isfinite(multiplier) or multiplier < 1:
            raise ValueError("요청 간격 multiplier는 유한한 1 이상의 값이어야 합니다.")
        for signal in record.get("signals", {}).values():
            if not isinstance(signal, dict) or type(signal.get("count")) is not int or signal["count"] < 0:
                raise ValueError("신호 횟수는 음수가 아닌 정수여야 합니다.")
            if signal.get("last_at") is not None:
                _timestamp(signal["last_at"])
    for day, domains in value["daily_requests"].items():
        datetime.strptime(day, "%Y-%m-%d")
        if not isinstance(domains, dict) or any(type(count) is not int or count < 0 for count in domains.values()):
            raise ValueError("일일 요청 횟수는 음수가 아닌 정수여야 합니다.")
    return value


def _merge_domain(current: Mapping[str, Any], incoming: Mapping[str, Any]) -> dict[str, Any]:
    severity = {"active": 0, "cooldown": 1, "review_required": 2, "stopped": 2}
    selected = incoming if severity[incoming["status"]] > severity[current["status"]] else current
    result = deepcopy(dict(selected))
    if result["status"] == "stopped":
        result.update({"status": "review_required", "migrated_from": "v1_stopped"})
    for key in ("last_request_at", "updated_at"):
        latest = _latest(current.get(key), incoming.get(key))
        if latest is not None:
            result[key] = latest
    if result["status"] == "cooldown":
        result["resume_at"] = _latest(current.get("resume_at"), incoming.get("resume_at"))
    result["rate_multiplier"] = max(float(current.get("rate_multiplier", 1)), float(incoming.get("rate_multiplier", 1)))
    signals = deepcopy(current.get("signals", {}))
    for name, signal in incoming.get("signals", {}).items():
        previous = signals.get(name, {})
        signals[name] = {
            "count": int(previous.get("count", 0)) + int(signal.get("count", 0)),
            "last_at": _latest(previous.get("last_at"), signal.get("last_at")),
        }
    result["signals"] = signals
    return result


def merge_states(base: Mapping[str, Any], sources: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """동일 파일 재적용은 skip, 이미 적용한 파일 내용 변경은 명시적 오류다."""

    merged = deepcopy(_validate_state(dict(base)))
    merged["version"] = 2
    history = merged.setdefault("state_migrations", [])
    if not isinstance(history, list):
        raise ValueError("state_migrations 원장 구조가 올바르지 않습니다.")
    existing = {item["source_path"]: item["source_sha256"] for item in history}
    applied: list[str] = []
    event_keys = {json.dumps(event, sort_keys=True) for event in merged["events"]}
    for source in sources:
        path, digest = source["source_path"], source["source_sha256"]
        if path in existing:
            if existing[path] != digest:
                raise ValueError(f"이미 병합한 과거 상태가 변경되었습니다: {path}")
            continue
        incoming = _validate_state(source["state"])
        for domain, record in incoming["domains"].items():
            previous = merged["domains"].get(domain, {"status": "active", "signals": {}})
            merged["domains"][domain] = _merge_domain(previous, record)
        # 분리된 과거 프로세스의 요청은 합산한다. 복사된 이력은 과대 집계될 수
        # 있으나 한도 이하로 잘못 보이는 것보다 안전하고 원본은 모두 보존한다.
        for day, counts in incoming["daily_requests"].items():
            target = merged["daily_requests"].setdefault(day, {})
            for domain, count in counts.items():
                target[domain] = target.get(domain, 0) + count
        for event in incoming["events"]:
            identity = json.dumps(event, sort_keys=True)
            if identity not in event_keys:
                merged["events"].append(deepcopy(event))
                event_keys.add(identity)
        history.append({"source_path": path, "source_sha256": digest})
        existing[path] = digest
        applied.append(path)
    return merged, applied


def _resolve(value: str) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else ROOT / path).resolve()


def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def migrate(config: Mapping[str, Any], *, apply: bool = False) -> dict[str, Any]:
    target = _resolve(str(config["shared_state_path"]))
    sources = [_resolve(str(path)) for path in config["legacy_state_paths"]]
    diagnostics = [_resolve(str(path)) for path in config["rejection_diagnostic_paths"]]
    if target in sources or len(set(sources + diagnostics)) != len(sources + diagnostics):
        raise ValueError("공유 상태 자신 또는 중복 입력은 병합할 수 없습니다.")
    with ExitStack() as locks:
        for path in sorted({target, *sources, *diagnostics}):
            locks.enter_context(collection_state_lock(path))
        target_bytes = target.read_bytes()
        base = _validate_state(json.loads(target_bytes))
        inputs = []
        for path in sources + diagnostics:
            content = path.read_bytes()  # 누락/손상 입력을 빈 상태로 대체하지 않는다.
            state = json.loads(content)
            if path in diagnostics:
                if state.get("outcome") not in {"access_rejected", "challenge_detected"}:
                    raise ValueError(f"거부 근거가 아닌 진단을 가져올 수 없습니다: {path}")
                domain, observed = state["domain"], state["generated_at"]
                _timestamp(observed)
                state = {
                    "version": 2,
                    "domains": {domain: {"status": "review_required", "reason": "imported_access_rejection_diagnostic", "updated_at": observed, "signals": {}}},
                    "daily_requests": {},
                    "events": [{"at": observed, "domain": domain, "event": "imported_access_rejection_diagnostic", "source_path": str(path)}],
                }
            inputs.append({"source_path": str(path), "source_sha256": hashlib.sha256(content).hexdigest(), "state": state})
        merged, applied = merge_states(base, inputs)
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "apply" if apply else "dry_run",
            "shared_state_path": str(target),
            "target_before_sha256": hashlib.sha256(target_bytes).hexdigest(),
            "input_count": len(inputs),
            "newly_merged_source_count": len(applied),
            "source_inputs": [{key: value for key, value in row.items() if key != "state"} for row in inputs],
            "legacy_sources_modified": False,
            "daily_budget_merge_policy": "conservative_sum_may_overcount_inherited_history",
            "merged_state": merged,
        }
        if apply and applied:
            backup = _resolve(str(config["backup_dir"])) / f"shared-state-{report['target_before_sha256']}.json"
            backup.parent.mkdir(parents=True, exist_ok=True)
            if backup.exists() and backup.read_bytes() != target_bytes:
                raise ValueError("동일 backup hash 경로의 기존 파일과 바이트가 다릅니다.")
            if not backup.exists():
                backup.write_bytes(target_bytes)
            report["target_backup_path"] = str(backup)
            _atomic_write(target, merged)
        _atomic_write(_resolve(str(config["report_path"])), report)
        return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="검증 후 이전 공유 상태를 백업하고 명시적으로 병합 적용")
    args = parser.parse_args(argv)
    report = migrate(config_loader.load("public_fact_shared_state"), apply=args.apply)
    print(json.dumps({key: value for key, value in report.items() if key not in {"merged_state", "source_inputs"}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
