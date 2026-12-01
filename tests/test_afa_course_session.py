from copy import deepcopy
import json

import pytest

from tools.afa_preview import FIXTURE, assess, digest, edit, restore, save_session, start


def test_saved_question_resumes_and_can_be_corrected(tmp_path):
    bridge, doc = start()
    question = assess(bridge, doc)[0]["question"]
    doc = edit(bridge, doc, question["id"], "ordinary")
    pending = assess(bridge, doc)[0]
    assert pending["question"]["id"] != question["id"]
    path = tmp_path / "saved.json"
    fixture_hash = digest(json.loads(FIXTURE.read_text()))
    save_session(path, doc, fixture_hash)
    fresh, restored = start()
    restore(path, fixture_hash, restored)
    assert assess(fresh, restored)[0] == pending
    with pytest.raises(FileExistsError):
        save_session(path, doc, fixture_hash)
    with pytest.raises(ValueError, match="original synthetic fixture"):
        restore(path, "changed", restored)
    fixed = edit(fresh, restored, question["id"], "exception")
    follow, _ = assess(fresh, fixed)
    assert dict(fixed["afa_review"]["history"])[question["id"]] == "exception"
    assert not follow["question"] or follow["question"]["id"] != pending["question"]["id"]


def test_stop_and_resume_preserve_pending_work():
    bridge, doc = start()
    before = assess(bridge, doc)[0]
    stopped = edit(bridge, doc, "afa.stop", "stop")
    assert assess(bridge, stopped)[0]["stop_trigger"] == "USER_REQUEST"
    resumed = edit(bridge, stopped, "afa.resume", "resume")
    assert assess(bridge, resumed)[0]["question"] == before["question"]


def test_completed_demo_matches_recorded_app_decisions():
    bridge, doc = start()
    seen = []
    while True:
        result, _ = assess(bridge, doc)
        question = result["question"]
        if question is None:
            break
        key = question["id"]
        assert key not in seen
        seen.append(key)
        value = {"method.friction": "strong", "method.drying": "rubbing_strongly"}.get(
            key.split("|")[-1], "ordinary" if "ordinary" in question["choices"] else "unknown"
        )
        doc = edit(bridge, doc, key, value)
    assert len(seen) == 12
    assert {a["id"] for a in result["decisions"]} == {"reduce_rubbing", "pat_dry"}
    assert result["judgment"]["status"] == "PARTIAL"
    changed = deepcopy(doc)
    changed["afa_review"]["policy_hash"] = "different"
    with pytest.raises(ValueError, match="hash mismatch"):
        assess(bridge, changed)
