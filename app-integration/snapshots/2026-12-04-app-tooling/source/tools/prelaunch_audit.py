"""Read-only audit of the deployed A04 artifact against the current worktree."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "build/p3_a04/runtime-callback-return-20260908.zip"
EXPECTED_BASELINE = "810c2e3eb154b19a3036061a3078abc8f024884f38d86fa0665731b3cf715652"
PRESERVE = (
    "docs/launch_evidence/P3-A04.md",
    "docs/launch_evidence/ledger/P3-A04-in-progress-20260907.json",
    "docs/launch_evidence/ledger/beta35_owner_approval.json",
    "data/제품카탈로그_입력.xlsx",
    "2026-2_AI/research/decision_sufficiency_v1/followup_20260908/DOMAIN_REVIEW.md",
)
EXPECTED_PRESERVED = {
    PRESERVE[0]: "e189666ce2c91298f2462b598d5c42aa3253b3be5497d13e396e61fe87c5eee5",
    PRESERVE[1]: "73f1a5d16032c04137d3ed286884220903ebbf3a0698289d13e859dbc37a9352",
    PRESERVE[2]: "d4182bcf9a13251149f9801f58188a7f0b6a81c2abbbd1d2a04c41d85d71323b",
    PRESERVE[3]: "3e305ecf04f4722f129b39c7c53942fd9b6438e450882ca71d06e85215ba241b",
    PRESERVE[4]: "43436cb9ace72e6d30df166ce15e5f19a8c2924a92af4b3169c19feaf2fb38ae",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def audit() -> dict:
    for path, expected in EXPECTED_PRESERVED.items():
        if sha((ROOT / path).read_bytes()) != expected:
            raise ValueError(f"protected historical evidence changed: {path}")
    if sha(BASELINE.read_bytes()) != EXPECTED_BASELINE:
        raise ValueError("A04 historical artifact digest mismatch")
    changes = []
    with zipfile.ZipFile(BASELINE) as archive:
        catalog = json.loads(archive.read("runtime_assets/catalog.json"))
        for name in archive.namelist():
            if name.startswith("runtime_assets/") or name == "skin_engine/__init__.py":
                continue
            current = ROOT / name
            old = sha(archive.read(name))
            new = sha(current.read_bytes()) if current.exists() else None
            changes.append({"path": name, "baseline_sha256": old, "current_sha256": new,
                            "changed": old != new})
    return {"baseline_task": "P3-A04", "baseline_artifact_sha256": EXPECTED_BASELINE,
            "historical_owner_count": sum(e["product"].get("verified_by_owner") is True
                                          for e in catalog["products"]),
            "artifact_comparison": changes,
            "preserved_files": {p: sha((ROOT / p).read_bytes()) for p in PRESERVE},
            "scope_limit": "Artifact comparison is not a commit chronology or live AWS attestation."}


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
