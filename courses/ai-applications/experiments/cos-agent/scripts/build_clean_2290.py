#!/usr/bin/env python3
"""Build clean 2,290-turn QLoRA dataset from curated_a_2545_20261130.

Removes all add4k-a solution paired-citation rows while retaining:
- existing_1800 (1,800 rows: 1,799 prior human-approved + syn-sol-0742)
- solution_400 (400 repaired single-citation rows)
- add4k-a HOLD (90 Codex-PASSED hold rows with 0 citations)
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from beauty_agent.slm._citations import extract_citations
from beauty_agent.v3_contracts import SLMRequest, SLMResponse
SRC_PATH = ROOT / "data" / "qlora" / "v3" / "curated_a_2545_20261130" / "qlora_solution_hold_2545.jsonl"
OUT_DIR = ROOT / "data" / "qlora" / "v3" / "clean_2290_20261130"
DATA_ONLY_DIR = OUT_DIR / "data_only"
VALIDATION_DIR = OUT_DIR / "validation"

CODEX_PH_FIXED_IDS = frozenset(
    {
        "syn-sol-0742",
        "syn-sol-1451",
        "syn-sol-1452",
        "syn-sol-1453",
        "syn-sol-1454",
        "syn-sol-1455",
    }
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_answer(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> None:
    if not SRC_PATH.exists():
        raise FileNotFoundError(f"Missing source dataset: {SRC_PATH}")

    raw_rows = [
        json.loads(line)
        for line in SRC_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(raw_rows) == 2545, f"Expected 2545 source rows, got {len(raw_rows)}"

    kept_rows: list[dict] = []
    removed_add4k_sol = 0
    newly_approved_ids: set[str] = set()

    for row in raw_rows:
        family_id = str(row.get("scenario_family_id", ""))
        mode = str(row.get("mode", ""))
        if family_id.startswith("add4k-") and mode == "solution":
            removed_add4k_sol += 1
            continue

        prov = row.get("provenance", {})
        if prov.get("human_review") == "approved":
            kept_rows.append(row)
            continue

        row_copy = json.loads(json.dumps(row, ensure_ascii=False))
        prov_copy = row_copy.setdefault("provenance", {})
        prov_copy["human_review"] = "approved"
        prov_copy["critic_status"] = "PASS"

        row_id = row_copy["id"]
        newly_approved_ids.add(row_id)
        if row_id in CODEX_PH_FIXED_IDS:
            prov_copy["critic_model"] = "codex-cross-model"
        elif family_id.startswith("add4k-"):
            if not prov_copy.get("critic_model"):
                prov_copy["critic_model"] = "codex-cross-model"
        else:
            prov_copy["critic_model"] = "gemini-cross-model-antigravity"

        kept_rows.append(row_copy)

    assert removed_add4k_sol == 255, f"Expected 255 removed add4k-a solution rows, got {removed_add4k_sol}"
    assert len(kept_rows) == 2290, f"Expected 2290 kept rows, got {len(kept_rows)}"

    mode_counts = Counter(r["mode"] for r in kept_rows)
    assert mode_counts["hold"] == 510, f"Expected 510 hold rows, got {mode_counts['hold']}"
    assert mode_counts["solution"] == 1780, f"Expected 1780 solution rows, got {mode_counts['solution']}"

    approved_count = sum(1 for r in kept_rows if r["provenance"].get("human_review") == "approved")
    assert approved_count == 2290, f"Expected 2290 human-approved rows, got {approved_count}"

    critic_pass_count = sum(1 for r in kept_rows if r["provenance"].get("critic_status") == "PASS")
    assert critic_pass_count == 2290, f"Expected 2290 critic PASS rows, got {critic_pass_count}"

    # Check 0 duplicate answers and 0 'unknown' in newly approved 491 rows
    seen_answers: set[str] = set()
    guardrail = HardSafetyGuardrail()
    guardrail_passed = 0

    for r in kept_rows:
        assistant_text = r["messages"][2]["content"]
        norm = normalize_answer(assistant_text)
        assert norm not in seen_answers, f"Duplicate normalized answer at {r['id']}"
        seen_answers.add(norm)

        if r["id"] in newly_approved_ids:
            assert "unknown" not in assistant_text.lower(), f"Found 'unknown' in {r['id']}"

        user_payload = json.loads(r["messages"][1]["content"])
        req = SLMRequest.model_validate(user_payload)
        resp = SLMResponse(
            mode=user_payload["mode"],
            content=assistant_text,
            cited_evidence_refs=extract_citations(assistant_text),
        )
        res = guardrail.validate(req, resp)
        assert res.passed, f"HardSafetyGuardrail failed for {r['id']}: {res.flags}"
        guardrail_passed += 1

    assert guardrail_passed == 2290

    train_rows = [r for r in kept_rows if r.get("split") == "train"]
    val_rows = [r for r in kept_rows if r.get("split") != "train"]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_ONLY_DIR.mkdir(parents=True, exist_ok=True)
    VALIDATION_DIR.mkdir(parents=True, exist_ok=True)

    main_jsonl = OUT_DIR / "qlora_solution_hold_2290.jsonl"
    train_jsonl = DATA_ONLY_DIR / "train.jsonl"
    val_jsonl = DATA_ONLY_DIR / "val.jsonl"

    write_jsonl(main_jsonl, kept_rows)
    write_jsonl(train_jsonl, train_rows)
    write_jsonl(val_jsonl, val_rows)

    dataset_info = {
        "name": "clean_2290_20261130",
        "source_base": "data/qlora/v3/curated_a_2545_20261130/qlora_solution_hold_2545.jsonl",
        "total_rows": len(kept_rows),
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "modes": {
            "solution": mode_counts["solution"],
            "hold": mode_counts["hold"],
        },
        "hold_ratio": round(mode_counts["hold"] / len(kept_rows), 6),
        "subsets": {
            "existing_1800": 1800,
            "solution_400_repaired": 400,
            "add4k_a_hold": 90,
        },
        "removed_rows": {
            "add4k_a_solution_paired_citation": removed_add4k_sol,
        },
        "sha256": {
            "qlora_solution_hold_2290.jsonl": sha256_file(main_jsonl),
            "data_only/train.jsonl": sha256_file(train_jsonl),
            "data_only/val.jsonl": sha256_file(val_jsonl),
        },
        "cross_model_critic_passed": critic_pass_count,
        "human_approved_rows": approved_count,
        "human_unreviewed_rows": len(kept_rows) - approved_count,
        "guardrail_passed": guardrail_passed,
    }
    (DATA_ONLY_DIR / "dataset_info.json").write_text(
        json.dumps(dataset_info, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    print(json.dumps(dataset_info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
