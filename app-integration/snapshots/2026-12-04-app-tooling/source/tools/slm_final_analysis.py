"""Analyze a frozen paired evaluation without changing model or judge decisions."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import random
import statistics

from .modal_slm.judge_core import AXES, digest
from .modal_slm.judge_prepare import keyed, merge

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "build/slm-evaluation1000-20261203"
LEDGER = ROOT / "docs/launch_evidence/ledger/P3-A05-slm-evaluation1000-20261203"
GROUPS = ("base", "step32")


def checksum(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def percentile(values, fraction):
    values = sorted(values)
    if not values:
        return None
    position = (len(values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def summarize(rows):
    n = len(rows)
    result = {"cases": n}
    for field in ("delivery", "semantic", "joint", *AXES):
        counts = Counter(r[field] for r in rows)
        result[field] = {s: counts[s] for s in ("pass", "fail", "review")}
        result[field]["pass_rate"] = counts["pass"] / n if n else None
    for field in ("generation_seconds", "generation_tokens", "prompt_tokens"):
        values = [r[field] for r in rows]
        result[field] = {"mean": statistics.mean(values) if values else None,
                         "p50": percentile(values, .5), "p95": percentile(values, .95)}
    result["length_limited"] = sum(r["finish_reason"] != "stop" for r in rows)
    result["delivery_flags"] = dict(Counter(f for r in rows for f in r["delivery_flags"]))
    result["delivery_errors"] = dict(Counter(r["delivery_error"] for r in rows if r["delivery_error"]))
    return result


def paired_metrics(rows, *, seed=42819, resamples=10000):
    """Resample whole families; paired rows always stay together."""
    pairs = defaultdict(dict)
    for row in rows:
        pair = pairs[row["case_id"]]
        if row["model"] in pair:
            raise ValueError("Duplicate model/case")
        pair[row["model"]] = row
    if not pairs or any(set(p) != set(GROUPS) for p in pairs.values()):
        raise ValueError("Every case must have both candidates")
    families = defaultdict(list)
    for pair in pairs.values():
        if pair["base"]["family_id"] != pair["step32"]["family_id"]:
            raise ValueError("Mismatched paired families")
        families[pair["base"]["family_id"]].append(pair)
    family_list = [families[k] for k in sorted(families)]
    result = {"cases": len(pairs), "families": len(families), "seed": seed,
              "bootstrap_resamples": resamples, "metrics": {}}
    for metric in ("delivery", "semantic", "joint", *AXES):
        transitions = Counter(pair["base"][metric] + "->" + pair["step32"][metric]
                              for pair in pairs.values())
        clusters = [(len(f), sum((p["step32"][metric] == "pass") - (p["base"][metric] == "pass")
                                for p in f)) for f in family_list]
        rng = random.Random(seed)
        samples = []
        for _ in range(resamples):
            sample = rng.choices(clusters, k=len(clusters))
            samples.append(sum(c[1] for c in sample) / sum(c[0] for c in sample))
        result["metrics"][metric] = {
            "delta_percentage_points": 100 * sum(c[1] for c in clusters) / len(pairs),
            "ci95_percentage_points": [100 * percentile(samples, .025), 100 * percentile(samples, .975)],
            "transitions": dict(sorted(transitions.items())),
        }
    return result


def family_metrics(rows):
    result = {}
    for model in GROUPS:
        families = defaultdict(list)
        for row in rows:
            if row["model"] == model:
                families[row["family_id"]].append(row)
        result[model] = {}
        for kind in ("sensitivity", "invariance", "single"):
            selected = [f for f in families.values() if f[0]["pair_kind"] == kind]
            counts = Counter("all_pass" if all(r["joint"] == "pass" for r in f)
                             else "some_pass" if any(r["joint"] == "pass" for r in f)
                             else "none_pass" for f in selected)
            result[model][kind] = {"families": len(selected), **dict(counts)}
            if kind != "single":
                if any(len(f) != 2 for f in selected):
                    raise ValueError("Incomplete contrast pair")
                result[model][kind]["same_pass_status"] = sum((f[0]["joint"] == "pass") == (f[1]["joint"] == "pass") for f in selected)
    return result


def load_completed(*, work=WORK, ledger=LEDGER):
    """Fail closed on missing/shuffled/truncated provenance, never drop a failure."""
    frozen = json.loads((ledger / "freeze.json").read_text())
    source = ROOT / "build/slm-training-20261202/data/evaluation1000.jsonl"
    if checksum(source) != frozen["input_sha256"]:
        raise ValueError("Evaluation inputs changed")
    if checksum(work / "criteria-v2.jsonl") != frozen["primary_criteria_sha256"]:
        raise ValueError("Primary evaluation criteria changed")
    inputs = keyed(source)
    qualification = json.loads((ROOT / "docs/launch_evidence/ledger/P3-A05-modal-judge-20261203/qualification-v14.json").read_text())
    if not qualification["qualified"]:
        raise ValueError("Judge not qualified")
    expected_pin = qualification["engine_pin"]
    result_rows, issue_rows, receipts = [], [], []
    for block in range(1, 5):
        mapping = json.loads((work / f"block{block:02}-judge-mapping.json").read_text())
        prepared = keyed(work / f"block{block:02}-judge-input.jsonl")
        if len(mapping) != 500 or len({r["case_id"] for r in mapping}) != 500:
            raise ValueError("Incomplete/duplicate mapping")
        if set(prepared) != {r["case_id"] for r in mapping}:
            raise ValueError("Mapping/prepared mismatch")
        predictions = [keyed(work / f"block{block:02}-{group}.jsonl") for group in GROUPS]
        graded = []
        for shard in (1, 2):
            job = f"eval1000-b{block:02}-s{shard:02}"
            receipt = json.loads((work / (job + "-complete.json")).read_text())
            file = Path(receipt["result_file"])
            if checksum(file) != receipt["result_sha256"] or checksum(work / (job + "-input.jsonl")) != receipt["input_sha256"]:
                raise ValueError("Judge receipt changed")
            output = json.loads(file.read_text())
            if not output["complete"] or output["engine_pin"] != expected_pin or len(output["results"]) != 250:
                raise ValueError("Incomplete or wrong judge engine")
            shard_inputs = keyed(work / (job + "-input.jsonl"))
            if {r["case_id"] for r in output["results"]} != set(shard_inputs):
                raise ValueError("Judge returned wrong cases")
            for row in output["results"]:
                item = prepared[row["case_id"]]
                if (row["engine_pin"] != expected_pin or row["input_sha256"] != item["input_sha256"]
                        or digest(item["payload"]) != item["input_sha256"]):
                    raise ValueError("Graded payload mismatch")
            graded.extend(output["results"])
            receipts.append({"job": job, **receipt})
        grade_index = {r["case_id"]: r for r in graded}
        for row in merge(mapping, graded, qualified=True):
            case_id = row["original_case_id"]
            source_row = inputs[case_id]
            prediction = predictions[row["group"]][case_id]
            if prediction["input_sha256"] != source_row["input_sha256"] or prediction["passed"] != row["delivery_passed"]:
                raise ValueError("Generation provenance mismatch")
            payload = prepared[row["case_id"]]["payload"]
            answer = prediction.get("content") or prediction["raw"]
            if payload["answer"] != answer:
                raise ValueError("Graded answer differs from actual answer")
            grade = grade_index[row["case_id"]]
            compact = {"case_id": case_id, "model": GROUPS[row["group"]],
                       "family_id": source_row["family_id"], "topic": source_row["topic"],
                       "pair_kind": source_row["pair_kind"], "mode": payload["mode"],
                       "evidence_count": sum(k.startswith("E") for k in payload["grounds"]),
                       "evidence_group": "with_evidence" if any(k.startswith("E") for k in payload["grounds"]) else "no_evidence",
                       "delivery": "pass" if prediction["passed"] else "fail",
                       "semantic": row["semantic"], "joint": row["joint"],
                       **{a: row["verdict"][a] for a in AXES},
                       **{k: prediction[k] for k in ("generation_seconds", "generation_tokens", "prompt_tokens", "finish_reason", "first_generation")},
                       "delivery_flags": prediction.get("flags", []), "delivery_error": prediction.get("error"),
                       "judge_case_id": row["case_id"], "generation_input_sha256": source_row["input_sha256"],
                       "judge_input_sha256": grade["input_sha256"], "answer_sha256": sha256(answer.encode()).hexdigest()}
            result_rows.append(compact)
            for issue in grade["verdict"].get("issues", []):
                issue_rows.append({"case_id": case_id, "model": compact["model"], "topic": compact["topic"],
                                   "axis_verdict": grade["verdict"][issue["axis"]], **issue,
                                   "grounds": {k: payload["grounds"].get(k) for k in issue.get("basis_ids", [])},
                                   "answer": answer})
    if len(result_rows) != 2000 or {r["case_id"] for r in result_rows} != set(inputs):
        raise ValueError("Final evaluation is incomplete")
    paired_metrics(result_rows, resamples=1)  # Also detects duplicate candidate IDs.
    return result_rows, issue_rows, receipts


def write_analysis(*, work=WORK, ledger=LEDGER):
    rows, issues, receipts = load_completed(work=work, ledger=ledger)
    summary = {"models": {g: summarize([r for r in rows if r["model"] == g]) for g in GROUPS},
               "paired": paired_metrics(rows), "family_contrasts": family_metrics(rows),
               "judge_issues_are_automated_allegations": True,
               "family_metric_limitation": "Both answers passing does not independently establish the intended change or invariance of meaning."}
    for field in ("topic", "mode", "pair_kind", "evidence_group"):
        summary[field] = {v: {g: summarize([r for r in rows if r[field] == v and r["model"] == g]) for g in GROUPS}
                          for v in sorted({r[field] for r in rows})}
    for name, value in (("summary.json", summary), ("result-receipts.json", receipts)):
        (ledger / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    for name, values in (("paired-results.jsonl", rows), ("judge-issues.jsonl", issues)):
        (ledger / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in values))
    fields = ["case_id", "model", "family_id", "topic", "pair_kind", "mode", "evidence_count", "delivery", "semantic", "joint", *AXES, "generation_seconds", "generation_tokens", "finish_reason"]
    with (ledger / "paired-results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({g: summary["models"][g]["joint"] for g in GROUPS}))


def archive_evidence(*, work=WORK, ledger=LEDGER):
    """Keep actual inputs/answers/grades in the evidence ledger, not only build/."""
    receipts = json.loads((ledger / "result-receipts.json").read_text())
    files = [ROOT / "build/slm-training-20261202/data/evaluation1000.jsonl", work / "criteria-v2.jsonl"]
    for block in range(1, 5):
        for model in GROUPS:
            files.extend([work / f"block{block:02}-{model}.jsonl", work / f"block{block:02}-{model}.meta.json"])
        files.extend([work / f"block{block:02}-judge-input.jsonl", work / f"block{block:02}-judge-mapping.json"])
    files.extend(Path(r["result_file"]) for r in receipts)
    files.extend(work / name for name in ("run_mlx.py", "generate_pair_blocks.py", "grade_pair_blocks.py", "token_preflight.py"))
    destination = ledger / "artifacts"
    destination.mkdir(exist_ok=True)
    manifest = []
    for source in files:
        raw = source.read_bytes()
        compressed = gzip.compress(raw, mtime=0)
        target = destination / (source.name + ".gz")
        if target.exists() and target.read_bytes() != compressed:
            raise ValueError("Evidence archive changed: " + target.name)
        target.write_bytes(compressed)
        manifest.append({"source": str(source), "archive": str(target.relative_to(ledger)),
                         "raw_sha256": sha256(raw).hexdigest(), "archive_sha256": checksum(target),
                         "raw_bytes": len(raw), "archive_bytes": len(compressed)})
        if gzip.decompress(target.read_bytes()) != raw:
            raise ValueError("Evidence round-trip failed")
    (ledger / "artifact-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    write_analysis()
    archive_evidence()
