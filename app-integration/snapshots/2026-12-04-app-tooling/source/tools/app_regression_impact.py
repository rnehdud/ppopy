"""Read-only APP-05 regression impact and static runtime dependency audit."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from tools.python_source_facts import python_source_facts


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "skin_engine/config/app_regression_impact.json"
DEFAULT_LOG = ROOT / "build/test_logs/p3_a05_app_full_regression_20260911_after_regression_impact.log"
EXPECTED_FAILURE_PATHS = {
    "tests/test_track_b_candidate_triage.py",
    "tests/test_track_b_dataset.py",
}
EXPECTED_FORBIDDEN_PREFIXES = {"tools.track_b_", "skin_engine.rd"}


class RegressionImpactError(ValueError):
    pass


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RegressionImpactError(f"unreadable_config:{path}") from exc
    if not isinstance(value, dict):
        raise RegressionImpactError("impact_config_must_be_object")
    return value


def _project_file(root: Path, value: object) -> Path:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise RegressionImpactError("project_relative_file_required")
    root = root.resolve()
    path = (root / value).resolve()
    if root not in path.parents or not path.is_file() or path.is_symlink():
        raise RegressionImpactError(f"unsafe_or_missing_file:{value}")
    return path


def _module_for_path(path: Path, root: Path) -> str:
    relative = path.resolve().relative_to(root.resolve()).with_suffix("")
    parts = list(relative.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _module_path(module: str, root: Path) -> Path | None:
    base = root.joinpath(*module.split("."))
    candidates = (base.with_suffix(".py"), base / "__init__.py")
    return next((path for path in candidates if path.is_file() and not path.is_symlink()), None)


def _imports(path: Path, root: Path) -> set[str]:
    module = _module_for_path(path, root)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    try:
        facts = python_source_facts(path)
    except (OSError, SyntaxError) as exc:
        raise RegressionImpactError(f"runtime_import_parse_failed:{path}") from exc
    found: set[str] = set(facts.imports)
    for imported_module, level, names in facts.from_imports:
        if level:
            parts = package.split(".") if package else []
            remove = level - 1
            if remove > len(parts):
                raise RegressionImpactError(f"invalid_relative_import:{path}")
            base = ".".join(parts[:len(parts) - remove])
            if imported_module:
                base = ".".join(part for part in (base, imported_module) if part)
        else:
            base = imported_module
        if base:
            found.add(base)
        for name in names:
            if name != "*":
                candidate = ".".join(part for part in (base, name) if part)
                if candidate:
                    found.add(candidate)
    return found


def runtime_dependency_closure(entrypoints: list[str], *, root: Path = ROOT) -> list[str]:
    queue = [_project_file(root, value) for value in entrypoints]
    visited: dict[str, Path] = {}
    while queue:
        path = queue.pop()
        module = _module_for_path(path, root)
        if module in visited:
            continue
        visited[module] = path
        for imported in _imports(path, root):
            if imported == "skin_engine" or imported.startswith("skin_engine.") or imported == "tools" or imported.startswith("tools."):
                candidate = _module_path(imported, root)
                if candidate is not None and _module_for_path(candidate, root) not in visited:
                    queue.append(candidate)
    return sorted(visited)


def audit_regression_impact(
    log_path: Path = DEFAULT_LOG,
    *,
    config_path: Path = DEFAULT_CONFIG,
    root: Path = ROOT,
) -> dict[str, Any]:
    config = _read_json(config_path)
    if config.get("version") != "0.1.0-app-draft" or config.get("scope") != "static_runtime_dependency_and_pytest_failure_isolation":
        raise RegressionImpactError("unsupported_regression_impact_contract")
    allowed = config.get("research_failure_test_paths")
    forbidden = config.get("forbidden_runtime_module_prefixes")
    if set(allowed or []) != EXPECTED_FAILURE_PATHS or set(forbidden or []) != EXPECTED_FORBIDDEN_PREFIXES:
        raise RegressionImpactError("regression_isolation_boundary_changed")
    entrypoints = config.get("runtime_entrypoints")
    if not isinstance(entrypoints, list) or not entrypoints:
        raise RegressionImpactError("runtime_entrypoints_required")
    closure = runtime_dependency_closure(entrypoints, root=root)
    forbidden_dependencies = sorted(
        module for module in closure
        if any(module == prefix.rstrip("_") or module.startswith(prefix) for prefix in forbidden)
    )
    try:
        log = log_path.read_text()
    except OSError as exc:
        raise RegressionImpactError(f"unreadable_pytest_log:{log_path}") from exc
    failure_ids = re.findall(r"^FAILED ([^\n]+)$", log, re.MULTILINE)
    summary_matches = re.findall(r"(\d+) failed, (\d+) passed, (\d+) skipped", log)
    if len(summary_matches) != 1:
        raise RegressionImpactError("single_pytest_summary_required")
    failed, passed, skipped = map(int, summary_matches[0])
    if failed != len(failure_ids):
        raise RegressionImpactError("pytest_failure_count_mismatch")
    failure_paths = sorted({failure.split("::", 1)[0] for failure in failure_ids})
    unexpected_failures = [failure for failure in failure_ids if failure.split("::", 1)[0] not in allowed]
    static_isolation = not forbidden_dependencies and not unexpected_failures
    hashed_inputs = {}
    for value in [*entrypoints, *allowed]:
        path = _project_file(root, value)
        hashed_inputs[value] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "contract_version": config["version"],
        "assessment": "STATICALLY_ISOLATED_PENDING_FROZEN_RELEASE_CANDIDATE" if static_isolation else "UNISOLATED_FAILURE",
        "a10_gate_status": "PENDING",
        "pytest": {
            "passed": passed, "failed": failed, "skipped": skipped,
            "log_sha256": hashlib.sha256(log.encode()).hexdigest(),
            "failure_ids": failure_ids, "failure_paths": failure_paths,
            "unexpected_failure_ids": unexpected_failures,
        },
        "runtime_entrypoints": entrypoints,
        "runtime_dependency_modules": closure,
        "forbidden_runtime_dependencies": forbidden_dependencies,
        "hashed_inputs": hashed_inputs,
        "limitations": config["limitations"],
        "track_b_expectations_or_labels_modified": False,
        "public_pilot_recommendation": "NO-GO",
    }


def main() -> None:
    report = audit_regression_impact()
    output = ROOT / "build/app_regression_impact_20260911/report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
