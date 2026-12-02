"""Offline integrity check only; does not apply code, start servers, or call AWS."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import subprocess


def main() -> None:
    here = Path(__file__).resolve().parent
    root = here.parents[2]
    index = json.loads((here / "CODE_INDEX.json").read_text(encoding="utf-8"))
    assert index["production_enabled"] is False and index["AWS_connected"] is False
    for entry in index["runtime_sources"]:
        blob = subprocess.check_output(["git", "show", f"{entry['revision']}:{entry['path']}"], cwd=root)
        assert hashlib.sha256(blob).hexdigest() == entry["sha256"], entry["path"]
        assert len(blob) == entry["bytes"], entry["path"]
    patch = here / index["patch"]["path"]
    assert hashlib.sha256(patch.read_bytes()).hexdigest() == index["patch"]["sha256"]
    patch_paths = subprocess.check_output(["git", "apply", "--numstat", str(patch)], cwd=root).decode().splitlines()
    allowed = {e["path"] for e in index["addon_sources"]}
    assert all(line.split("\t", 2)[2] in allowed for line in patch_paths)
    subprocess.run(["git", "apply", "--check", str(patch)], cwd=root, check=True)
    current = index["current_runtime_snapshot"]
    current_patch = here / current["patch"]["path"]
    assert hashlib.sha256(current_patch.read_bytes()).hexdigest() == current["patch"]["sha256"]
    current_paths = subprocess.check_output(["git", "apply", "--numstat", str(current_patch)], cwd=root).decode().splitlines()
    current_allowed = {e["path"] for e in current["files"]}
    assert all(line.split("\t", 2)[2] in current_allowed for line in current_paths)
    subprocess.run(["git", "apply", "--check", str(current_patch)], cwd=root, check=True)
    with (here / "FUNCTIONAL_PARITY.csv").open(encoding="utf-8", newline="") as stream:
        checks = list(csv.DictReader(stream))
    assert len(checks) == len({c["id"] for c in checks}) == 24
    assert all(c["AWS_verification_status"] == "NOT_VERIFIED" for c in checks)
    print(json.dumps({"indexed_runtime_files_checked": len(index["runtime_sources"]),
                      "patch_integrity": "passed", "patch_applied": False,
                      "functional_requirements": len(checks), "AWS_tested": False,
                      "current_runtime_snapshot_files": len(current["files"]),
                      "current_runtime_patch_applicable": True,
                      "servers_started": False, "raspberry_pi_verified": False}))


if __name__ == "__main__":
    main()
