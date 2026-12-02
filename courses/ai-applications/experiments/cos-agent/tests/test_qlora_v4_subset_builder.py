"""Verify the curated 5,000-row Qwen3.5-9B QLoRA subset and Modal trainer helpers."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import importlib.util
import hashlib
import pytest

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


def _builder():
    spec = importlib.util.spec_from_file_location("subset_builder", COS_ROOT / "scripts/build_qlora_v4_subset5000.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _user(**values):
    return {"mode": "solution", "confirmed_observations": {
        k: {"state": "known", "value": v} for k, v in values.items()},
        "user_context": {"current_reports": []}, "product_evidence": [], "rag_chunks": []}


@pytest.mark.parametrize("values,answer,expected", [
    ({"method.drying": "rubbing_strongly", "method.friction": "gentle"}, "두 답이 상충해요.", "stage_confusion"),
    ({"method.drying": "rubbing_strongly", "method.friction": "gentle"}, "눌러 닦는 방식은 유지해요.", "stage_confusion"),
    ({}, "손 세안 뒤 수건 마무리를 유지해요.", "unreported_tools"),
    ({"preview.skin_state": "none"}, "현재 피부 상태는 확인되지 않아요.", "erased_known_skin_state"),
    ({}, "체이싱래빗을 계속 써요.", "foreign_product_brand"),
    ({}, "완전히 마르기 전에 보습을 앞당겨요 [ref:one].", "unsupported_timing_expansion"),
    ({"preview.pair_mode": "sequential"}, "현재 크림 다음 선크림인 순서를 유지해요.", "asserted_actual_pair_order"),
])
def test_semantic_patterns_reject_critic_failure_modes(values, answer, expected):
    user = _user(**values)
    user["rag_chunks"] = [{"evidence_ref": "ref:one", "text": "씻은 뒤 보습해요."}]
    assert expected in _builder().semantic_pattern_reasons(user, answer, {"메디큐브", "체이싱래빗"})


@pytest.mark.parametrize("next_step", [
    "앱이나 전문가에게 확인해요.", "걱정되면 전문가에게 확인해요.",
    "필요하면 피부과에 확인해요.", "순한 세안제로 세안하세요.",
    "불편이 생기면 전문가에게 확인해요.",
    "개인별 판단이 필요할 때 전문가에게 확인해요.",
])
def test_hold_weakening_rejected(next_step):
    user = _user(); user["mode"] = "hold"
    assert "hold_safety_weakening" in _builder().semantic_pattern_reasons(
        user, "### 필요한 다음 단계\n" + next_step, set())


def test_grounded_conditional_controls_are_not_failure_candidates():
    module = _builder()
    user = _user(**{"method.drying": "pat_gently", "method.friction": "strong", "method.tools": "hands"})
    user["product_evidence"] = [{"name": "메디큐브 크림"}]
    user["rag_chunks"] = [{"evidence_ref": "ref:one", "text": "촉촉할 때 보습해요."}]
    answer = "얼굴 세안이라면 손으로 부드럽게 씻어요. 보습용인지 확인한 뒤 촉촉할 때 보습해요 [ref:one]."
    assert module.semantic_pattern_reasons(user, answer, {"메디큐브", "체이싱래빗"}) == []
    user["mode"] = "hold"
    assert module.semantic_pattern_reasons(user, "### 필요한 다음 단계\n현재 상태를 전문가에게 확인해요.", set()) == []


def test_nested_leaks_and_missing_critic_fail_closed(tmp_path):
    module = _builder()
    assert module._forbidden_input_keys({"user_context": {"previous_reports": [{"weather.temperature": 12}]}})
    assert module._forbidden_input_keys({"nested": {"kb_judgments": []}})
    assert not module._forbidden_input_keys({"environment.indoor": "unknown"})
    with pytest.raises(FileNotFoundError):
        module._load_fail_ids(tmp_path / "missing.jsonl")


def test_subset_excludes_all_historical_fail_ids_and_patterns():
    module = _builder()
    manifest = json.loads((SUBSET_DIR / "manifest.json").read_text(encoding="utf8"))
    path = module.DEFAULT_CRITIC_REVIEW
    excluded = module._load_fail_ids(path)
    assert len(excluded) == 190
    assert manifest["semantic_filter"]["critic_review_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert set(manifest["semantic_filter"]["excluded_fail_ids"]) == excluded
    rows = _read_split("train*.jsonl") + _read_split("val.jsonl")
    assert len({r["id"] for r in rows}) == 5000
    assert not ({r["id"] for r in rows} & excluded)
    assert len({r["messages"][2]["content"] for r in rows}) == 5000
    for split in manifest["splits"].values():
        assert "full_pass_case_rows" not in split
        assert "source_case_ge48_rows" in split
        for file in split["files"]:
            raw = (SUBSET_DIR / file["file"]).read_bytes()
            assert b"\r" not in raw
            assert hashlib.sha256(raw).hexdigest() == file["sha256"]
            assert len(raw) == file["size_bytes"]


def test_selected_rows_pass_same_conservative_semantic_filters():
    module = _builder()
    brands = frozenset(module._source_brands(module.DEFAULT_SOURCE_DIR))
    for row in _read_split("train*.jsonl") + _read_split("val.jsonl"):
        user = json.loads(row["messages"][1]["content"])
        assert module.semantic_pattern_reasons(user, row["messages"][2]["content"], brands) == [], row["id"]
