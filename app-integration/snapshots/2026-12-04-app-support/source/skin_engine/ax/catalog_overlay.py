"""재수집/손입력 덮어쓰기 없이 정본 사실 원장에서 additive catalog를 재빌드한다."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import re

from skin_engine import config_loader
from skin_engine.catalog_build import read_rows, build_product, enrich_regulatory_strength
from skin_engine.catalog_verification import ROOT, digest, observation_current
from .catalog_automation import build_automation_report, create_build_context


def compose_overlay(base: dict, report: dict, policy: dict, input_hash: str) -> dict:
    """Pure composition: proposals are recompiled, never trust compiled_preview.

    Source links bind a formula, not a bundle/volume. Keep these as additional
    evidence only; an unresolved link must not become a duplicate/new SKU.
    """
    context = create_build_context()
    products = deepcopy(base["products"])
    by_id = {p["product"]["product_id"]: p for p in products}
    proposals = {p["group_id"]: p for p in report["catalog_proposals"]}
    links, deferred, new_entries = [], [], []
    url_groups: dict[str, set[str]] = {}
    for row in report["observations"]:
        for url in row["source_urls"]:
            url_groups.setdefault(url, set()).add(row["verification_evidence"]["exact_ordered_token_sha256"])
    for row in report["observations"]:
        if not row["verified_by_automation"] or row["scope"] != "main_service":
            continue
        proposal = proposals.get(row["group_id"])
        reasons = []
        if row["catalog_link_decision"] not in policy["accepted_new_listing_decisions"]:
            reasons.append("existing_identity_or_version_needs_AI_reconciliation")
        if len(row["source_urls"]) != 1 or any(len(url_groups[u]) != 1 for u in row["source_urls"]):
            reasons.append("multiple_listing_or_formula_options")
        name = row["product_name"]
        evidence = row["verification_evidence"]
        declared_volume = evidence.get("declared_volume_or_weight")
        volume_text = declared_volume if declared_volume else name
        volumes = re.findall(policy["volume_pattern"], volume_text)
        name_volumes = re.findall(policy["volume_pattern"], name)
        if declared_volume and name_volumes and volumes != name_volumes:
            reasons.append("name_and_declared_volume_conflict")
        if len(volumes) != 1 or float(volumes[0][0]) <= 0:
            reasons.append("explicit_single_volume_evidence_needed")
        if any(term.casefold() in (name + " " + volume_text).casefold() for term in policy["ambiguous_option_patterns"]):
            reasons.append("bundle_or_option_evidence_needed")
        if evidence.get("checks_passed") is not True or evidence.get("exceptions"):
            reasons.append("incomplete_verification")
        if not proposal:
            reasons.append("missing_proposal")
        if reasons:
            deferred.append({"group_id": row["group_id"], "name": name,
                "reasons": reasons, "next_task": "P1-A33", "owner_action_required": False})
            continue
        url = row["source_urls"][0]
        pid = "AUTO-" + digest(url)[:16]  # exact listing, not a changing review-cluster ID
        if pid in by_id:
            raise ValueError("overlay product ID collision")
        draft = deepcopy(proposal["row"])
        draft.update(policy["automatic_statuses"])
        draft.update(product_id=pid, verified_by_owner="false", source_url=url,
            volume_ml=volumes[0][0] + "ml",
            ingredient_version_id=pid + "-" + evidence["exact_ordered_token_sha256"][:16],
            ingredient_version_observed_at=evidence["observed_at"])
        # Bind the original exact tokens again, even though this is a trusted report.
        from .review_triage import formula_tokens
        if digest(formula_tokens(draft["full_ingredients"])) != evidence["exact_ordered_token_sha256"]:
            raise ValueError("overlay exact formula mismatch")
        compiled = build_product(draft, len(products) + len(new_entries) + 1, context)
        if not compiled:
            raise ValueError("overlay compilation failed")
        compiled["product"].update(verified_by_automation=True, automation_evidence={
            **deepcopy(evidence), "input_sha256": input_hash, "overlay_policy_sha256": digest(policy),
            "identity_scope": "single_official_listing_and_explicit_volume",
            "option_evidence": {"source_url": url, "product_name": name, "volume_ml": float(volumes[0][0]),
                "volume_evidence_text": volume_text, "volume_evidence_field": "volume_or_weight" if declared_volume else "product_name"},
        })
        new_entries.append(compiled)
    enrich_regulatory_strength(new_entries, context)
    if any(issue.level == "error" for issue in context.issues):
        raise ValueError("overlay has compiler errors")
    for link in report["source_links"]:
        target = by_id.get(link["catalog_product_id"])
        if target:
            extra = {**deepcopy(link), "recommendation_eligibility_granted": False,
                "identity_scope": "formula_only_not_bundle_or_volume"}
            target["product"].setdefault("additional_automation_evidence", []).append(extra)
            links.append(extra)
    products.extend(new_entries)
    return {"products": products, "new_entries": new_entries, "deferred": deferred,
        "source_links": links, "summary": {"master_products": len(base["products"]),
            "additional_listings": len(new_entries), "formula_only_source_links": len(links),
            "ai_identity_option_rechecks": len(deferred), "master_writes": 0,
            "manual_attestations_performed": 0}}


def _input_paths():
    policy_path = ROOT / "skin_engine/config/catalog_overlay.json"
    policy = json.loads(policy_path.read_text())
    automation = json.loads((ROOT / "skin_engine/config/catalog_automation.json").read_text())
    paths = {ROOT / policy["source_ledger"], ROOT / policy["master_path"],
        ROOT / automation["authorization_ref"], ROOT / automation["dictionary_path"]}
    # Bind compiler dependencies, not unrelated R&D/deployment settings: independent
    # research work must not disable the MVP catalog. Missing inputs fail closed.
    paths.update(ROOT / "skin_engine/config" / (name + ".json") for name in policy["compiler_configs"])
    paths.update(ROOT / "skin_engine" / name for name in policy["compiler_modules"])
    return sorted(paths)


@lru_cache(maxsize=1)
def _snapshot(signature: tuple) -> dict:
    # Signature invalidation also invalidates config_loader's cached objects.
    config_loader.load.cache_clear()
    policy = deepcopy(config_loader.load("catalog_overlay"))
    blobs = {path: path.read_bytes() for path, *_ in signature}
    ledger_bytes = blobs[ROOT / policy["source_ledger"]]
    if hashlib.sha256(ledger_bytes).hexdigest() != policy["source_ledger_sha256"]:
        raise ValueError("canonical source ledger hash mismatch; no build fallback")
    ledger = json.loads(ledger_bytes)
    context = create_build_context()
    products, seen = [], set()
    for n, row in enumerate(read_rows(ROOT / policy["master_path"]), 2):
        pid = row.get("product_id", "")
        if pid in seen:
            raise ValueError("duplicate master product ID")
        seen.add(pid)
        entry = build_product(row, n, context)
        if not entry:
            raise ValueError("master compilation failed")
        products.append(entry)
    enrich_regulatory_strength(products, context)
    base = {"products": products}
    automation = config_loader.load("catalog_automation")
    verification_policy = config_loader.load("ingredient_source_policy")["branching_policy"]["verification_policy"]
    if (automation["policy"]["automatic_source_verification_allowed"] is not True
            or "automated_official_fact_check" not in verification_policy["accepted_methods"]
            or automation["authorization_ref"] != verification_policy["authorization_ref"]):
        raise ValueError("automatic verification is not authorized by current policy")
    dictionary = json.loads(blobs[ROOT / automation["dictionary_path"]])
    # Re-evaluate raw observations: saved booleans and previews confer no authority.
    report = build_automation_report(ledger["source_candidates"], base,
        dictionary_terms=set(dictionary["terms"]))
    fingerprint = digest({str(path.relative_to(ROOT)): hashlib.sha256(blob).hexdigest()
        for path, blob in blobs.items()})
    overlay = compose_overlay(base, report, policy, fingerprint)
    if _signature([p for p, *_ in signature]) != signature:
        raise ValueError("catalog inputs changed during verification; retry a clean rebuild")
    return {**overlay, "base_hash": digest(base["products"]), "policy": policy,
        "input_sha256": fingerprint,
        "entry_hashes": {e["product"]["product_id"]: digest(e) for e in overlay["new_entries"]}}


def _signature(paths) -> tuple:
    items = []
    for path in paths:
        stat = path.stat()
        items.append((path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))
    return tuple(items)


def trusted_snapshot() -> dict:
    # stat cache avoids re-auditing 90 source observations for every search result;
    # ctime detects same-size writes even when mtime is restored.
    return _snapshot(_signature(_input_paths()))


def apply_catalog_overlay(products: list[dict]) -> tuple[list[dict], dict]:
    snapshot = trusted_snapshot()
    if digest(products) != snapshot["base_hash"]:
        raise ValueError("overlay/master mismatch; rebuild from the configured master")
    # Expired records may remain searchable, but every eligibility check rechecks
    # time and does not grant recommendation eligibility after the configured age.
    summary = dict(snapshot["summary"])
    summary["current_automatic_listings"] = sum(observation_current(
        e["product"]["automation_evidence"]["observed_at"], snapshot["policy"])
        for e in snapshot["new_entries"])
    return deepcopy(snapshot["products"]), {"summary": summary,
        "input_sha256": snapshot["input_sha256"], "deferred": snapshot["deferred"],
        "source_links": snapshot["source_links"]}
