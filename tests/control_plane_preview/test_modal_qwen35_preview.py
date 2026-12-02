"""Verify modal_qwen35_preview.py pins PPO-50 compatible 9B QLoRA/Base versions and routes."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODAL_PREVIEW = ROOT / "courses/ai-applications/experiments/cos-agent/deploy/modal_qwen35_preview.py"


def test_modal_qwen35_preview_pins_ppo50_versions_and_dual_routes():
    source = MODAL_PREVIEW.read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"load", "_infer", "generate", "generate_solution", "generate_daily", "health", "main"} <= fn_names

    for required in (
        'REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"',
        "transformers==5.17.0",
        "peft==0.22.0",
        "accelerate==1.16.0",
        "bitsandbytes==0.50.2",
        "flash-linear-attention==0.6.0",
        "triton==3.7.1",
        "enable_thinking=False",
        "disable_adapter()",
        "daily_slm_client=",
    ):
        assert required in source, f"Missing required pin/config: {required}"
