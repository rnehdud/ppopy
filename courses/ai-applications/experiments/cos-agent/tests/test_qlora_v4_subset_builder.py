"""Verify the curated 5,000-row Qwen3.5-9B QLoRA subset and Modal trainer helpers."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re

COS_ROOT = Path(__file__).resolve().parents[1]
SUBSET_DIR = COS_ROOT / "data/qlora/v4/qwen35_9b_subset_5000_20261202"
MODAL_SCRIPT = COS_ROOT / "deploy/modal_train_qwen35_9b.py"
CITE_PATTERN = re.compile(r"\[((?:ref|catalog):[^\]]+)\]")
WEATHER_FORBIDDEN_EXACT = {
    "environment.weather",
    "environment.forecast",
    "environment.future_uv_index",
    "environment.temperature_c",
    "environment.humidity_percent",
}


def _read_split(pattern: str) -> list[dict]:
    files = sorted(SUBSET_DIR.glob(pattern))
    assert files, f"No files matching {pattern}"
    rows = []
    for path in files:
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path.name}"
        assert len(raw) < 50 * 1024 * 1024, f"{path.name} exceeds 50 MiB"
        for line in raw.decode("utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def test_subset_5000_invariants_and_zero_leakage():
    manifest = json.loads((SUBSET_DIR / "manifest.json").read_text(encoding="utf-8"))
    train_rows = _read_split("train*.jsonl")
    val_rows = _read_split("val*.jsonl")

    assert len(train_rows) == 4500
    assert len(val_rows) == 500
    assert manifest["train_val_case_overlap"] == 0
    assert manifest["human_review"] == "unreviewed"
    assert manifest["training_ready"] is False

    train_cases = {r["case_id"] for r in train_rows}
    val_cases = {r["case_id"] for r in val_rows}
    assert not (train_cases & val_cases)

    for split_name, rows, expected_hold in (("train", train_rows, 900), ("val", val_rows, 100)):
        hold_count = sum(1 for r in rows if r["mode"] == "hold")
        assert hold_count == expected_hold, f"{split_name} hold mismatch: {hold_count}"
        for row in rows:
            msgs = row["messages"]
            assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
            user_json = json.loads(msgs[1]["content"])
            assert "kb_judgments" not in user_json
            obs = user_json.get("confirmed_observations") or {}
            assert not any(k.startswith("weather.") or k in WEATHER_FORBIDDEN_EXACT for k in obs)
            assert user_json["user_context"]["schema_version"] == "authenticated-user-context-v3"
            allowed = set(user_json.get("allowed_evidence_refs") or [])
            cites = CITE_PATTERN.findall(msgs[2]["content"])
            assert all(c in allowed for c in cites)
            if row["mode"] == "solution":
                assert len(cites) >= 1
            else:
                assert len(cites) == 0


def test_modal_trainer_script_syntax_and_completion_masking():
    source = MODAL_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"build_completion_only_example", "train_qlora", "main"} <= fn_names
    assert "enable_thinking=False" in source
    assert 'gpu="H100"' in source
