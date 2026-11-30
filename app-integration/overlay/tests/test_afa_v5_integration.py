"""Real KB / protected-service integration using nonpersonal synthetic users."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from skin_engine.dev_afa import v5_adapter, v5_policy, sun_removal
from skin_engine.dev_afa.decision import observation
from skin_engine.kb_preview import member_afa
from skin_engine.kb_preview.app_bridge import AppBridge, digest
from tools.evaluate_whole_routine_afa import setup


@pytest.fixture(scope="module")
def bridge():
    return AppBridge()


@pytest.fixture
def doc(bridge, tmp_path):
    _, doc = setup(bridge, tmp_path, {"context.concern": "none", "context.discomfort": "none"})
    doc.update(catalog_sha256=digest(bridge.engine.catalog),
               product_versions={r["product_id"]: bridge.engine.product(r).get("version") for r in doc["rows"]})
    member_afa.begin(doc, datetime(2026, 11, 28, 2, tzinfo=timezone.utc), "none", policy_version=member_afa.ADAPTIVE_VERSION)
    return doc


def assess(bridge, doc):
    result = member_afa.assess(bridge, doc)
    return result, json.loads(result["afa_display"])


def answer_until(bridge, doc, bank, limit=50):
    seen = []
    for _ in range(limit):
        result, display = assess(bridge, doc)
        doc = result["input"]
        if not result["questions"]:
            return doc, display, seen
        q = result["questions"][0]
        value = bank.get(q["path"], bank.get(q["path"].split("|")[-1], "unknown"))
        if q["path"].split("|")[-1].startswith("context.ordinary"):
            value = "ordinary"
        assert value in q["options"], (q["path"], value)
        seen.append(q["path"])
        doc = member_afa.edit(bridge, doc, q["path"], value)
    raise AssertionError("Acquisition did not terminate")


def test_Q07_real_multiple_actions_continue_after_first_and_stop_adaptively(bridge, doc):
    doc, display, seen = answer_until(bridge, doc, {"method.friction": "strong", "method.drying": "rubbing_strongly"})
    actions = display["behavior_guidance"]["actions"]
    assert len([a for a in actions if a["action_id"] in ("reduce_rubbing", "pat_dry")]) == 4
    assert len(seen) > 4 and len(seen) == len(set(seen))
    assert display["afa_v5"]["stop_trigger"] == "NO_ELIGIBLE_ACQUISITION"
    assert display["afa_v5"]["judgment"]["status"] == "PARTIAL"


def test_Q01_Q02_Q03_only_real_answerable_mapped_questions(bridge, doc):
    env = member_afa._environment(bridge, doc)
    view = v5_adapter.snapshot(env, {})
    fields = {q.source for q in view.questions.values()}
    assert "sun.coverage_gaps" in fields
    assert not fields.intersection({"skin.barrier_damage", "product.ph", "cause_ingredient", "storage", "hand_contamination"})
    key = "r1~morning|method.friction"
    known = v5_adapter.snapshot(env, {key: observation("strong", 1, at="2026-11-28")})
    assert not known.questions[key].eligible
    assert all(not q.eligible for k, q in known.questions.items() if k == key)


@pytest.mark.parametrize("nonanswer", ["unknown", "skipped", "declined", "conflicting"])
def test_Q05_unknown_does_not_recur_or_become_false(bridge, doc, nonanswer):
    env = member_afa._environment(bridge, doc)
    key = "r1~morning|method.friction"
    view = v5_adapter.snapshot(env, {key: observation(nonanswer, 1, at="2026-11-28")})
    assert not view.questions[key].eligible
    assert view.targets["r1~morning:cleansing_friction"].status == "DEFERRED"


def test_E12_repeated_assess_same_bytes_and_correction_retracts_evidence(bridge, doc):
    doc, display, _ = answer_until(bridge, doc, {"method.friction": "strong", "method.drying": "rubbing_strongly"})
    before, _ = assess(bridge, doc)
    again, _ = assess(bridge, before["input"])
    assert before["afa_display"] == again["afa_display"] and before["input"] == again["input"]
    cost = display["afa_v5"]["question_accounting"]["offered_burden"]
    corrected = member_afa.edit(bridge, doc, "r1~morning|method.friction", "gentle")
    _, after = assess(bridge, corrected)
    assert not any(a["action_id"] == "reduce_rubbing" and "r1~morning" in a["use_ids"] for a in after["behavior_guidance"]["actions"])
    assert after["afa_v5"]["question_accounting"]["offered_burden"] >= cost


def test_E02_stop_is_not_answer_or_complete_and_issued_cost_is_not_refunded(bridge, doc):
    first, _ = assess(bridge, doc)
    stopped = member_afa.edit(bridge, first["input"], "afa.stop", "stop")
    result, display = assess(bridge, stopped)
    assert not result["questions"] and display["afa_v5"]["stop_trigger"] == "USER_REQUEST"
    assert display["afa_v5"]["judgment"]["status"] == "PARTIAL"
    assert display["afa_v5"]["question_accounting"] == {"offered_count": 1, "offered_burden": 1, "answered_count": 0, "status": "design_cost_not_measured_time"}


def test_E12_pinned_configuration_tampering_fails_closed(bridge, doc):
    first, _ = assess(bridge, doc)
    changed = deepcopy(first["input"])
    changed["afa_review"]["policy_snapshot"]["rho"]["numerator"] = 0
    with pytest.raises(ValueError, match="Pinned AFA"):
        assess(bridge, changed)


def test_E13_no_cross_session_answers_or_action_leak(bridge, doc):
    fresh = deepcopy(doc)
    changed, _, _ = answer_until(bridge, doc, {"method.friction": "strong", "method.drying": "rubbing_strongly"})
    result, display = assess(bridge, fresh)
    assert display["afa_v5"]["question_accounting"]["answered_count"] == 0
    assert not display["behavior_guidance"]["actions"]
    assert changed["afa_review"]["history"] and not fresh["afa_review"]["history"]


def test_Q08_Q09_Q10_no_functional_label_or_cause_based_restriction(bridge, doc):
    # The candidate reuses the reviewed per-product discomfort rule. It must
    # not manufacture a blanket functional-product stop from concern alone.
    doc["afa_review"]["recent_change_concern"] = True
    doc["context"]["discomfort"] = "current"
    env = member_afa._environment(bridge, doc)
    answers = {"safety": observation("ordinary", 1), "breakout_focus": observation("done", 2)}
    out = v5_adapter.select(env, answers)
    assert all("functional" not in a["id"] and a["id"] != "pause_uncomfortable_cosmetic" for a in out["decisions"])
    assert all("cause" not in q for q in out["snapshot"]["targets"])
    answers["safety"] = observation("individual", 3)
    held = v5_adapter.select(env, answers)
    assert not held["decisions"] and held["judgment"]["status"] == "PARTIAL"


def test_real_reviewed_removal_mapping_material_future_cost_and_resolution(bridge, doc):
    env = member_afa._environment(bridge, doc)
    pid, review = next(iter(sun_removal.RULE["reviewed_labels"].items()))
    env["removal_suns"] = {"r3~morning": {"id": pid, "name": "reviewed sunscreen fixture", "version": review["version"]}}
    view = v5_adapter.snapshot(env, {})
    target = view.targets["sunscreen-removal-review"]
    assert set(target.questions) == {"removal_method:r3~morning", "milk_directions:r3~morning"}
    assert sum(view.questions[k].cost for k in target.questions) == 5
    assert any(c.target == target.id and c.materiality == "MATERIAL" for c in view.comparisons)
    assert not view.questions["milk_directions:r3~morning"].eligible
    answers = {"removal_method:r3~morning": observation("foam", 1)}
    resolved = v5_adapter.snapshot(env, answers)
    assert resolved.targets[target.id].status == "APPLICABLE"
    assert not any(k.startswith("milk_directions") for k in resolved.questions)
    assert any(a["id"] == "keep_sun_removal" for a in resolved.actions)


def test_Q01_remembered_habit_reused_with_live_provenance(bridge, doc):
    from skin_engine.kb_preview import member_context
    key = "r1~morning|method.friction"
    doc["afa_review"]["memory"] = {"version": member_context.VERSION, "sources": [], "risks": [],
        "items": [{"scope": member_context.scope(doc, key), "value": "strong", "confirmed_at": "2026-11-27",
                   "source": {"operation_ref": "synthetic-source"}}]}
    result, display = assess(bridge, doc)
    assert any(c["path"] == key and c["current"] == "strong" for c in result["answer_controls"])
    assert display["reused_context"]
    corrected = member_afa.edit(bridge, result["input"], key, "gentle")
    result, _ = assess(bridge, corrected)
    assert any(c["path"] == key and c["current"] == "gentle" for c in result["answer_controls"])


def test_operating_limit_credits_pending_question_only_once(bridge, doc, monkeypatch):
    original = v5_policy.policy_config()
    original["operating_limits"] = {"questions": 1, "burden": 3}
    monkeypatch.setattr("skin_engine.kb_preview.member_afa_v5.policy_config", lambda: deepcopy(original))
    first, display = assess(bridge, doc)
    again, other = assess(bridge, first["input"])
    assert first["afa_display"] == again["afa_display"]
    q = first["questions"][0]
    next_doc = member_afa.edit(bridge, first["input"], q["path"], "ordinary")
    result, finished = assess(bridge, next_doc)
    assert not result["questions"] and finished["afa_v5"]["stop_trigger"] == "QUESTION_BUDGET_REACHED"
    assert finished["afa_v5"]["question_accounting"]["offered_count"] == 1


def test_shared_registry_conflict_stays_local(bridge, doc):
    env = member_afa._environment(bridge, doc)
    judge, state = next((j, s) for j, s in env["groups"] if j.topic == "cleansing")
    conflicting = deepcopy(judge)
    conflicting.questions["friction"]["choices"] = {"different_contract": "different question definition"}
    env["groups"].append((conflicting, deepcopy(state)))
    out = v5_adapter.select(env, {})
    assert out["control"] == "CONTINUE"
    assert state["target"] + ":cleansing_friction" in out["judgment"]["support_gaps"]
    assert out["question"]["id"] != state["target"] + "|method.friction"


def test_replay_hashes_contract_once_per_walk_and_reuses_only_code_digest(bridge, doc, monkeypatch):
    from pathlib import Path
    from skin_engine.kb_preview import member_afa_v5
    doc, _, _ = answer_until(bridge, doc, {})
    calls = []
    original = member_afa_v5.contract
    def counted(*args):
        calls.append(True)
        return original(*args)
    monkeypatch.setattr(member_afa_v5, "contract", counted)
    read = Path.read_bytes
    def no_code_reread(path):
        if path.name in ("v5_adapter.py", "v5_policy.py", "v5_plan.py", "v5_removal.py"):
            raise AssertionError("Warm replay must not reread deployment code")
        return read(path)
    monkeypatch.setattr(Path, "read_bytes", no_code_reread)
    assert len(doc["afa_review"]["history"]) > 1
    assess(bridge, doc)
    assert len(calls) == 1
