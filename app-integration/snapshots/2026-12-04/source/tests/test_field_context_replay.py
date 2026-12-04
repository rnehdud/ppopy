"""Exact deployment replay mapping; unknown edits never inherit an old identity."""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from skin_engine.kb_preview.release_catalog import evaluation_identity


def test_exact_new_context_hooks_preserve_previous_identity(tmp_path):
    cfg = json.loads(Path('skin_engine/kb_preview/evaluation_compatibility.json').read_text())
    old = deepcopy(cfg)
    mapping = old.pop('new_plan_context_replay')
    before = tmp_path/'before.json'; before.write_text(json.dumps(old))
    after = tmp_path/'after.json'; after.write_text(json.dumps(cfg))
    expected = evaluation_identity(mapping['baseline_runtime_files_sha256'], before)
    current = deepcopy(mapping['candidate_runtime_files_sha256'])
    assert evaluation_identity(current, after) == expected
    assert current == mapping['candidate_runtime_files_sha256']
    current['app_bridge.py'] = '0'*64
    assert evaluation_identity(current, after) != expected


def test_context_replay_cannot_alias_judgment_change(tmp_path):
    cfg = json.loads(Path('skin_engine/kb_preview/evaluation_compatibility.json').read_text())
    cfg['new_plan_context_replay']['candidate_runtime_files_sha256']['engine.py'] = '0'*64
    path = tmp_path/'policy.json'; path.write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match='cannot change judgment'):
        evaluation_identity(cfg['new_plan_context_replay']['candidate_runtime_files_sha256'], path)
