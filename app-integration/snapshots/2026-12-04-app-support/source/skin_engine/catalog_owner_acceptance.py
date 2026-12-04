"""Apply a dated owner attestation to exact, previously existing records only."""
from copy import deepcopy
import hashlib
import json

from .catalog_verification import ROOT, digest
from .config_loader import load


def apply_owner_catalog_acceptance(products):
    policy = load("catalog_owner_acceptance")
    raw = (ROOT / policy["ledger_path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != policy["ledger_sha256"]:
        raise ValueError("owner catalog acceptance ledger integrity failure")
    ledger = json.loads(raw)
    entries = ledger["entries"]
    by_id = {row["product_id"]: row for row in entries}
    if len(by_id) != len(entries) or len(entries) != ledger["scope_count"]:
        raise ValueError("owner catalog acceptance scope mismatch")
    result = deepcopy(products)
    for entry in result:
        product = entry["product"]
        accepted = by_id.get(product["product_id"])
        if accepted is None or digest(entry) not in accepted.get(
            "accepted_entry_sha256", [accepted["entry_sha256"]]
        ):
            continue
        # Preserve original dates, provenance, legal status and source gaps.
        product["owner_acceptance"] = {
            "ledger_ref": policy["ledger_path"],
            "attestation_recorded_date": ledger["attestation_recorded_date"],
            "original_entry_sha256": accepted["entry_sha256"],
            "previous_verified_by_owner": product["verified_by_owner"],
            "previous_ingredient_status": product["ingredient_status"],
        }
        product["verified_by_owner"] = True
        product["ingredient_status"] = "verified"
    return result
