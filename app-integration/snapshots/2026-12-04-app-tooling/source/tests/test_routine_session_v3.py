"""Verify the local v3 artifacts, including v2 compatibility and the reported contrasts."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data/afa"
V2 = DATA / "routine_sessions_v2"
V3 = DATA / "routine_sessions_v3"


def rows(name, root=V3):
    return list(map(json.loads, (root / (name + ".jsonl")).read_text().splitlines()))


def by_id(name, root=V3):
    return {r["case_id"]: r for r in rows(name, root)}


def fingerprint(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def test_portfolios_origin_and_frozen_inputs():
    old = by_id("sources", V2)
    old_actions = by_id("baseline", V2)
    actions = by_id("baseline")
    lineage = by_id("lineage")
    products = {p["product_id"]: p for p in rows("catalog")}
    families = defaultdict(set)
    fresh = Counter()
    basic = 0
    for s in rows("sources"):
        key = s["case_id"]
        p = s["portfolio"]
        families[s["family"]].add(fingerprint(p))
        am, pm = (p["periods"][slot] for slot in ("am", "pm"))
        if {"cleanser", "moisturizer"} <= {products[i]["category"] for i in am + pm}:
            basic += 1
        if lineage[key]["origin"] == "v2":
            assert old[key] == s and old_actions[key] == actions[key]
        else:
            assert key not in old
            fresh[s["topic"]] += 1
            assert {"cleanser", "moisturizer"} <= {products[i]["category"] for i in pm}
        for item in p["products"]:
            product = products[item["id"]]
            assert product["name"] == item["name"] and product["formula_verified"]
    assert len(families) == len(set.union(*families.values())) == 200
    assert all(len(group) == 1 for group in families.values())
    assert basic == 900
    assert len(fresh) == 10 and set(fresh.values()) == {50}
    assert Counter(r["origin"] for r in lineage.values()) == {"v2": 500, "new": 500}


def test_split_groups_and_eligible_messages():
    manifest = json.loads((V3 / "manifest.json").read_text())
    for name, checksum in manifest["sha256"].items():
        assert sha256((V3 / name).read_bytes()).hexdigest() == checksum
    splits = {r["routine_shape"]: r["split"] for r in rows("sources", V2)}
    cases = by_id("sources")
    refs = by_id("reference_responses")
    criteria = by_id("criteria")
    training = {}
    seen = set()
    for split in ("train", "dev", "test"):
        for r in rows(split):
            key = r["case_id"]
            s = cases[key]
            assert splits.setdefault(s["routine_shape"], split) == s["split"] == split
            digest = fingerprint(r["messages"])
            assert digest == r["input_sha256"] and digest not in seen
            seen.add(digest)
            req = r["request"]
            for q in s["questions"]:
                fact = req["context"]["scoped_answers"][q["id"]]
                assert (fact["raw_value"], fact["answer_label"]) == (q["answer"], q["choices"][q["answer"]])
            assert (key in refs) == (criteria[key]["reference_status"] == "validated_silver")
            if key in refs:
                target = refs[key]["structured_target"]
                allowed = {chunk["evidence_ref"] for chunk in req["rag_chunks"]}
                for item in target["items"]:
                    assert set(item["evidence_refs"]) <= allowed
                if split == "train":
                    training[digest] = target
    for row in rows("sft_train"):
        *prompt, answer = row["messages"]
        assert training.pop(fingerprint(prompt)) == json.loads(answer["content"])
    assert len(seen) == 1000 and not training


def test_new_sun_removal_and_exposure_contrasts():
    criteria = by_id("criteria")
    examples = by_id("reference_responses")
    inputs = {r["case_id"]: r["request"] for s in ("train", "dev", "test") for r in rows(s)}
    control_splits = defaultdict(set)
    for n in range(21, 31):
        for v, (raw, label) in enumerate(zip(("water", "water_rinse", "foam"), ("클렌징 워터", "맹물", "클렌징폼")), 1):
            key = f"sun_removal-{n}-{v}"
            req = inputs[key]
            fact, = [f for f in req["context"]["scoped_answers"].values() if f["variable_id"].startswith("removal_method:")]
            assert fact["raw_value"] == raw
            answer = examples[key]["final"]
            assert label in answer["content"] and "이중 세안" not in answer["content"]
            assert "ref:cleansing-001" in answer["cited_evidence_refs"]
            control_splits[v].add(criteria[key]["split"])
        for v, marker in ((1, "2시간"), (3, "어려워요"), (4, "땀이")):
            key = f"sun_exposure-{n}-{v}"
            answer = examples[key]["final"]
            assert marker in answer["content"]
            if v == 1:
                assert "이어진다면" in answer["content"] and "땀이" not in answer["content"]
            elif v == 3:
                assert answer["mode"] == "hold"
    assert all(s == {"train", "dev", "test"} for s in control_splits.values())
