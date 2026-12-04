"""Development KB entry for a single post-wash episode with versioned catalog evidence."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path

from ..catalog_build import separate_ingredient_marker, split_ingredients
from ..config_loader import load
from .evidence_pipeline import identity_part, registry, validate_registry
from .products import normalize


POLICY = load("cleanser_formulation_review")
BASE = Path(__file__).resolve().parents[2] / "KB/Poppy_KB_v0.6.2"


@lru_cache(maxsize=1)
def _base_review():
    manifest_bytes = (BASE / "MANIFEST.json").read_bytes()
    if sha256(manifest_bytes).hexdigest() != POLICY["base_manifest_sha256"]:
        raise ValueError("Post-wash KB manifest differs from the reviewed version")
    manifest = json.loads(manifest_bytes)
    if manifest["version"] != POLICY["base_kb"]:
        raise ValueError("Post-wash KB version mismatch")
    for name in ("Poppy_KB_seed_v0.6.2.json", "postwash_reference.py"):
        if sha256((BASE / name).read_bytes()).hexdigest() != manifest["files"][name]:
            raise ValueError(f"Post-wash KB content changed: {name}")
    return (json.loads((BASE / "Poppy_KB_seed_v0.6.2.json").read_bytes()),
            run_path(str(BASE / "postwash_reference.py"))["evaluate_episode"])


@lru_cache(maxsize=1)
def _markers():
    # Only exact INCI aliases and chemical families. Draft pH and irritation scores
    # from the older catalog vocabulary do not describe a finished product.
    markers = {}
    for alias, entry in validate_registry(registry()).items():
        taxonomy = entry.get("taxonomy") or {}
        if taxonomy.get("charge_class") == "anionic" and taxonomy["chemical_family"] == "amino_acid_derived":
            markers[alias] = "amino_acid"
    for inci, aliases in POLICY["additional_amino_acid_labels"].items():
        for name in (inci, *aliases):
            markers[normalize(name)] = "amino_acid"
    soap = load("surfactant_classes")["soap_base_determination"]
    for item in soap["fatty_acids"]:
        for name in (item["name"], item["en"]):
            markers[normalize(name)] = "fatty_acid"
    for item in soap["alkali"]:
        if item["name"] in POLICY["accepted_hydroxides"]:
            for name in [item["name"], *item["en"].split("/")]:
                markers[normalize(name)] = "hydroxide"
    for name in soap["explicit_soap_salts"]["items"]:
        markers[normalize(name)] = "soap_salt"
        markers[normalize(POLICY["soap_salt_english"][name])] = "soap_salt"
    return markers


@lru_cache(maxsize=512)
def _label_matches(text):
    markers = _markers()
    matches = []
    for rank, token in enumerate(split_ingredients(text), start=1):
        name, _ = separate_ingredient_marker(token)
        marker = markers.get(normalize(identity_part(name)))
        if marker:
            matches.append((rank, token, marker))
    return tuple(matches)


def classify_catalog_cleanser(product, product_ref):
    """Read a trusted catalog row for the requested revision. Only matched markers count."""
    profile = {"version": POLICY["version"], "kind": "unavailable", "matches": []}
    if not product or not product_ref or not all(
        product_ref.get(k) and product.get(k) == product_ref[k] for k in ("id", "version")
    ):
        return {**profile, "reason": "product_version_unconfirmed"}
    if product.get("category") != "cleanser" or product.get("kind") != "public_catalog_record":
        return {**profile, "reason": "outside_cleanser_catalog"}
    status = product.get("formula_status")
    if status is None:
        eligible = product.get("evidence_status") in ("owner_verified", "automation_verified")
    else:
        eligible = status == "usable"
    disclosure = product.get("ingredient_disclosure") or {}
    raw = disclosure.get("text")
    if not eligible or not isinstance(raw, str) or not raw.strip():
        return {**profile, "reason": "formula_not_eligible"}
    # Some displayable offer labels still contain several separately headed formulas.
    headings = re.findall(r"[\[［【]([^\]］】\n]+)[\]］】]", raw)
    component = re.search(r"[;；\n|]\s*(?:본품|리필|[12]제|클렌저|클렌징폼|크림|앰플)\s*[:：]", raw)
    if len(headings) > 1 or component or re.search(r"…|\.\.\.|(?:일부|이하)\s*생략", raw):
        return {**profile, "reason": "single_complete_formula_unconfirmed"}

    matches = _label_matches(raw)
    groups = {marker for _, _, marker in matches}
    amino = "amino_acid" in groups
    if "soap_salt" in groups:
        kind = "mixed_declared" if amino else "declared_soap"
    elif {"fatty_acid", "hydroxide"} <= groups:
        kind = "mixed_possible" if amino else "possible_soap"
    else:
        kind = "amino_acid" if amino else "no_target_marker"
    return {**profile, "kind": kind, "product_ref": {k: product[k] for k in ("id", "version")},
            "matches": [{"rank": rank, "raw": token, "marker": marker} for rank, token, marker in matches]}


def evaluate_catalog_episode(episode, *, products=None):
    """Reuse the v0.6.2 action and safety decision, then explain an eligible comparison."""
    seed, evaluate = _base_review()
    contract = seed["dryness_concern_contract"]
    scope = episode["scope"]
    ref = episode.get("product_ref") or {}
    product = None
    record = {}
    if ref.get("id") and ref.get("version") and all(
        scope.get(key) == value for key, value in contract["preconditions"].items()
    ):
        if products is None:
            from ..member_catalog import current
            products = current().products
        product = products.get(ref["id"])
        if product and product.get("id") == ref["id"] and product.get("version") == ref["version"]:
            reviewed = contract["product_context"]["reviewed_formulations"].get(ref["id"], {})
            if reviewed.get("version") == ref["version"]:
                record = reviewed
    result = evaluate(seed, episode, record)
    result["formulation_review_version"] = POLICY["version"]
    if POLICY["comparison_action"] not in result["actions"]:
        return result

    profile = classify_catalog_cleanser(product, ref)
    result["formulation_evidence"] = profile
    text = POLICY["comparison_text"].get(profile["kind"])
    if text:
        result["comparison_explanation"] = text
    return result


if __name__ == "__main__":
    import sys

    print(json.dumps(evaluate_catalog_episode(json.load(sys.stdin)), ensure_ascii=False, indent=2))
