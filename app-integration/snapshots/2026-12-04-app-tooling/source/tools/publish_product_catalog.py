"""Bounded catalog publisher; no credential values in CLI arguments or output.

seed: historical ZIP -> PostgreSQL. sync: canonical local compiler -> new release.
Uses DATABASE_* environment settings with a dedicated catalog-operator secret.
Does not accept user-supplied PASS booleans or perform network product scraping.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import zipfile

from skin_engine.config_loader import load
from skin_engine.catalog_verification import digest, observation_current
from skin_engine.persistent_catalog import CatalogRepository, make_release
from tools.prelaunch_audit import BASELINE, ROOT, EXPECTED_BASELINE


def legacy_catalog():
    if hashlib.sha256(BASELINE.read_bytes()).hexdigest() != EXPECTED_BASELINE:
        raise ValueError("historical catalog artifact mismatch")
    with zipfile.ZipFile(BASELINE) as archive:
        catalog = json.loads(archive.read("runtime_assets/catalog.json"))
    if len(catalog["products"]) != load("persistent_catalog")["legacy_owner_count"]:
        raise ValueError("legacy catalog count mismatch")
    if not all(e["product"].get("verified_by_owner") is True for e in catalog["products"]):
        raise ValueError("legacy owner provenance mismatch")
    return catalog


def seed_release():
    catalog = legacy_catalog()
    return make_release(catalog, {e["product"]["product_id"]: "LEGACY_OWNER" for e in catalog["products"]},
                        {"legacy_artifact_sha256": EXPECTED_BASELINE,
                         "owner_ledger_sha256": hashlib.sha256((ROOT / "docs/launch_evidence/ledger/beta35_owner_approval.json").read_bytes()).hexdigest(),
                         "policy_sha256": digest(load("persistent_catalog")), "publisher": "legacy_lossless_v1"})


def verified_release():
    from skin_engine.ax.catalog_overlay import trusted_snapshot, compose_overlay
    from skin_engine.ax.catalog_automation import build_automation_report
    snapshot = trusted_snapshot()  # Recompile canonical evidence, NOT build/*.json.
    canonical_input = snapshot['input_sha256']
    # Extend with current registered-pipeline captures. Keep the historical ledger
    # untouched. All captures are revalidated, not granted PASS by collector state.
    live_candidates, live_inputs = current_capture_candidates()
    if live_candidates:
        overlay_policy = load("catalog_overlay")
        old_raw = json.loads((ROOT / overlay_policy["source_ledger"]).read_text())["source_candidates"]
        candidates = list({digest(c): c for c in old_raw + live_candidates}.values())
        base = {"products": [e for e in snapshot["products"] if e["product"].get("verified_by_automation") is not True]}
        dictionary = json.loads((ROOT / load("catalog_automation")["dictionary_path"]).read_text())
        report = build_automation_report(candidates, base, dictionary_terms=set(dictionary["terms"]))
        input_hash = digest({"canonical_input": snapshot["input_sha256"], "live_inputs": live_inputs})
        composed = compose_overlay(base, report, overlay_policy, input_hash)
        snapshot = {**snapshot, **composed, "input_sha256": input_hash,
                    "entry_hashes": {e["product"]["product_id"]: digest(e) for e in composed["new_entries"]}}
    legacy = legacy_catalog()
    old = {e["product"]["product_id"]: e for e in legacy["products"]}
    products = deepcopy(legacy["products"])
    verdicts = {pid: "LEGACY_OWNER" for pid in old}
    owner_conflicts = []
    for entry in snapshot["products"]:
        pid = entry["product"]["product_id"]
        if pid in old:
            if digest(entry) != digest(old[pid]):
                owner_conflicts.append({"product_id": pid, "legacy_hash": digest(old[pid]), "candidate_hash": digest(entry)})
            continue  # No owner record overwrite, even when new compiler differs.
        if entry["product"].get("verified_by_owner") is True:
            owner_conflicts.append({"product_id": pid, "candidate_hash": digest(entry)})
            continue  # New owner attestation requires separately bound provenance.
        products.append(deepcopy(entry))
        verdicts[pid] = ("PASS" if snapshot["entry_hashes"].get(pid) == digest(entry)
                         and observation_current(entry["product"].get("automation_evidence", {}).get("observed_at"), snapshot["policy"])
                         else "REVIEW")
    release = make_release({**legacy, "products": products}, verdicts, {
        "legacy_artifact_sha256": EXPECTED_BASELINE, "input_sha256": snapshot["input_sha256"],
        "policy_sha256": digest(load("persistent_catalog")), "publisher": "canonical_recompile_v1"})
    if current_capture_candidates()[1] != live_inputs or trusted_snapshot()['input_sha256'] != canonical_input:
        raise ValueError("capture inputs changed while compiling; retry without publishing")
    return release, snapshot["deferred"], owner_conflicts


def current_capture_candidates():
    from tools.public_fact_pipeline import enrich_job
    config = load("public_fact_pipeline")
    sources = {s["id"]: s for s in config["sources"] if s.get("enabled")}
    queue = ROOT / config["output_dir"] / "queue.sqlite3"
    if not queue.exists():
        return [], []
    candidates, inputs = [], []
    with sqlite3.connect(f"file:{queue}?mode=ro", uri=True) as db:
        jobs = db.execute("SELECT source,payload,capture FROM jobs WHERE state='candidate_created' ORDER BY source,identity").fetchall()
    for source_id, payload, capture in jobs:
        if source_id not in sources or not capture:
            continue
        path = Path(capture)
        if not path.is_absolute():
            path = ROOT / path
        # Missing canonical capture is an error, never rebuild/re-request it.
        blob = path.read_bytes()
        record = json.loads(blob)
        contract = enrich_job(sources[source_id], json.loads(payload))
        if record.get("extraction_contract") != contract:
            continue  # Old extraction contract is not current evidence.
        if not record.get("results") or any(r.get("status") != "candidate_created" for r in record["results"]):
            continue
        candidates.extend(record["candidates"])
        inputs.append({"capture_sha256": hashlib.sha256(blob).hexdigest(), "extraction_contract_sha256": digest(contract)})
    return candidates, inputs


def verify_legacy(catalog):
    expected = {e["product"]["product_id"]: e for e in legacy_catalog()["products"]}
    actual = {e["product"]["product_id"]: e for e in catalog["products"] if e["product"].get("verified_by_owner") is True}
    if actual != expected:
        raise ValueError("lossless owner migration check failed")


def export_discovery(repo, queue_path):
    """One read-only snapshot of the existing durable queue; never restart jobs."""
    if not queue_path.exists():
        return 0
    count = 0
    with sqlite3.connect(f"file:{queue_path}?mode=ro", uri=True) as connection:
        for source, identity, state, capture in connection.execute("SELECT source,identity,state,capture FROM jobs"):
            # Capture candidates alone never qualify for PASS.
            status = "FAIL" if state.startswith("excluded_") or state == "collection_policy_error" else "REVIEW" if capture else "DISCOVERED"
            evidence = {"source_id": source, "queue_state": state}
            if capture:
                path = Path(capture)
                if not path.is_absolute():
                    path = ROOT / path
                if path.is_file():
                    evidence["capture_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                    capture_value = json.loads(path.read_text())
                    # Public fact candidates only: no response HTML/image/user data.
                    evidence["source_candidates"] = capture_value.get("candidates", [])
                    evidence["extraction_contract"] = capture_value.get("extraction_contract")
            repo.record_discovery(digest([source, identity]), status, evidence)
            count += 1
    return count


def sync(repo):
    head = repo.current_id()
    if not head:
        raise ValueError("seed and verify historical catalog first")
    release, deferred, conflicts = verified_release()
    verify_legacy({"products": [r["entry"] for r in release["revisions"]]})
    for row in release["revisions"]:
        if row["verdict"] != "LEGACY_OWNER":
            repo.record_discovery(row["product_id"], row["verdict"],
                                  {"revision_hash": row["revision_id"], "input_hash": release["provenance"]["input_sha256"]})
    for row in deferred:
        repo.record_discovery(row["group_id"], "REVIEW", row)
    for row in conflicts:
        repo.record_discovery(row["product_id"], "REVIEW", row)
    if head != release["release_id"]:
        repo.publish(release, expected_head=head)
    verify_legacy(repo.read()[0])
    config = load("public_fact_pipeline")
    export_discovery(repo, ROOT / config["output_dir"] / "queue.sqlite3")
    return {"release_id": release["release_id"], "products": len(release["revisions"]),
            "owner_preserved": 35, "owner_conflicts_queued": len(conflicts)}


def repository():
    # Same parameterized adapter, but separate publisher credentials.
    import os
    from tools import p3_a04_runtime as runtime
    if os.environ.get("CATALOG_PUBLISHER_AUTHORIZED") != "true":
        raise RuntimeError("catalog publisher credentials must be configured explicitly")
    identity = runtime._rows(runtime._execute('SELECT current_user AS role', formatted=True))
    if identity != [{'role':'miray_catalog_operator'}]:
        raise RuntimeError('dedicated catalog role required; runtime/master credentials are prohibited')
    return CatalogRepository(runtime._execute, runtime._transaction, runtime._commit, runtime._rollback)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["plan", "seed", "sync", "verify", "rollback"])
    parser.add_argument("--release-id")
    parser.add_argument("--expected-head")
    args = parser.parse_args()
    if args.command == "plan":
        release = seed_release()
        print(json.dumps({"seed_release_id": release["release_id"], "owner_count": len(release["revisions"])}))
        return
    repo = repository()
    if args.command == "seed":
        release = seed_release()
        head = repo.current_id()
        if head is None:
            repo.publish(release, expected_head=None)
        elif head != release["release_id"]:
            raise ValueError("existing head: seed cannot replace published catalog")
        verify_legacy(repo.read()[0])
    elif args.command == "sync":
        print(json.dumps(sync(repo)))
    elif args.command == "rollback":
        if not args.release_id or not args.expected_head:
            raise ValueError("rollback requires exact release and expected head")
        repo.rollback_to(args.release_id, expected_head=args.expected_head)
        verify_legacy(repo.read()[0])
    else:
        verify_legacy(repo.read()[0])
    print("catalog operation verified; no credentials or product payload printed")


if __name__ == "__main__":
    main()
