"""Actual B-I01 table relations; no new efficacy or personal-outcome labels."""
from copy import deepcopy

import pytest

from tools.afa_preview import start
from skin_engine.dev_afa import sun_removal, v5_adapter, v5_removal, v5_policy
from skin_engine.dev_afa.decision import observation
from skin_engine.kb_preview import member_afa


@pytest.fixture
def env():
    bridge, doc = start()
    value = member_afa._environment(bridge, doc)
    pid, label = next(iter(sun_removal.RULE["reviewed_labels"].items()))
    value["removal_suns"] = {"sun": {"id": pid, "name": "synthetic routine with reviewed product version", "version": label["version"]}}
    return value


def view(env, **answers):
    return v5_adapter.snapshot(env, {k: observation(v, i) for i, (k, v) in enumerate(answers.items(), 1)})


def relation(snapshot):
    return next(c for c in snapshot.comparisons if c.id == "compare:sunscreen-removal-review")


def test_reviewed_change_pair_is_not_label_lookup_or_nonanswer(env):
    s = view(env)
    c = relation(s)
    assert c.materiality == "MATERIAL"
    assert {o["change"] for o in c.outcomes} == {"maintain", "change_recurring_method"}
    assert all(not set(o["conditions"].values()) & v5_removal.NONANSWERS for o in c.outcomes)
    assert "milk_directions:sun" in s.targets[c.target].questions  # still costs 3
    assert "milk_directions:sun" not in c.questions  # not in these witnesses
    assert len({c.id for c in s.comparisons}) == len(s.comparisons)


def test_multistep_label_contributes_then_same_execution_loses_boost(env):
    env["removal_suns"]["sun"]["version"] = "unreviewed-version"
    before = view(env)
    c = relation(before)
    assert c.materiality == "MATERIAL"
    assert "removal_label:sun" in c.questions and "removal_method:sun" in c.questions
    after = view(env, **{"removal_label:sun": "plain_water"})
    assert relation(after).materiality == "NONE"
    assert {o["execution"] for o in relation(after).outcomes} == {"rinse_by_label"}
    assert after.targets[c.target].questions == ("removal_method:sun",)
    changed = view(env, **{"removal_label:sun": "oil_required"})
    assert relation(changed).materiality == "MATERIAL"
    assert changed.targets[c.target].questions == ("removal_method:sun",)


def test_information_only_and_already_fixed_method_do_not_get_material(env):
    special = relation(view(env, **{"removal_label:sun": "special"}))
    assert special.materiality == "UNKNOWN"  # lookup-only branches are not proven zero burden
    assert "execution_still_requires_information" in special.basis
    milk = view(env, **{"removal_method:sun": "milk"})
    assert relation(milk).materiality == "NONE"
    assert milk.questions["milk_directions:sun"].eligible
    assert {o["conditions"]["removal_method:sun"] for o in relation(milk).outcomes} == {"milk"}


@pytest.mark.parametrize("answer", ["unknown", "skipped"])
def test_nonanswer_retains_guidance_but_not_completed_judgment(env, answer):
    s = view(env, **{"removal_method:sun": "milk", "milk_directions:sun": answer})
    assert s.targets["sunscreen-removal-review"].status == "DEFERRED"
    assert s.actions and not any(q.eligible and q.id.startswith("milk_directions:") for q in s.questions.values())
    out = v5_policy.advance(s)
    assert out["judgment"]["status"] == "PARTIAL"
    assert not out["acquisition"]["all_required_resolved"]


def test_relation_missing_or_rule_version_changed_is_local_unknown(env, monkeypatch):
    config = deepcopy(v5_removal.relation_config())
    config["profiles"].pop("foam_water")
    monkeypatch.setattr(v5_removal, "relation_config", lambda: config)
    s = view(env)
    assert relation(s).materiality == "UNKNOWN"
    assert v5_policy.advance(s)["question"]  # other obligations still work
    config["rule_sha256"] = "new-unreviewed-rule"
    assert "source_contract_mismatch" in relation(view(env)).basis


def test_actual_relation_changes_non_tie_rank_but_required_is_not_optional(env):
    s = view(env)
    target = s.targets["sunscreen-removal-review"]
    questions = {k: s.questions[k] for k in target.questions}
    for key, cost in (("control", 1), ("later-a", 3), ("later-b", 3)):
        questions[key] = v5_policy.Question(key, key, {"yes": "yes"}, cost, eligible=key == "control")
    other = v5_policy.Target("control-target", ("control", "later-a", "later-b"), weight=3)
    isolated = v5_policy.Snapshot(questions, {target.id: target, other.id: other},
        (*[c for c in s.comparisons if c.target == target.id], v5_policy.Comparison("control", other.id, other.questions, "NONE")))
    p0 = v5_policy.advance(isolated, rank="P0", gate="G1")
    p1 = v5_policy.advance(isolated, rank="P1", gate="G1")
    assert p0["question"]["id"] == "control"  # 3/7 > 2/5
    assert p1["question"]["id"] == "removal_method:sun"  # (2/5)*1.25 > 3/7
    assert p1["acquisition"]["optional_omissions"] == []
    assert not any(t.obligation == "OPTIONAL" for t in s.targets.values())


def test_unrelated_product_nonanswer_is_not_current_scope(env):
    env["removal_suns"]["another"] = {**env["removal_suns"]["sun"]}
    s = view(env, **{"removal_product": "sun", "removal_method:sun": "foam", "removal_method:another": "unknown"})
    assert s.targets["sunscreen-removal-review"].status == "APPLICABLE"
