"""Export the original cream/lotion distinction for exact app catalog versions."""

import argparse
import hashlib
import json
from pathlib import Path

from skin_engine.sheet_catalog_projection import _load_source, _rows


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "skin_engine" / "config"
OUTPUT = CONFIG / "routine_display_product_types.json"


def project():
    policy = json.loads((CONFIG / "sheet_catalog_projection.json").read_bytes())
    source = policy["sources"]["skincare"]
    snapshot = _load_source("skincare", source)
    current_bytes = (CONFIG / "member_sheet_catalog.json").read_bytes()
    catalog = json.loads(current_bytes)
    basics = {}
    for row in _rows(snapshot, "사람_기본"):
        data = row["data"]
        product_id = data.get("제품ID")
        if not product_id:
            continue
        if product_id in basics:
            raise ValueError(f"Duplicate skincare product: {product_id}")
        basics[product_id] = data

    types = {}
    for versioned_id, product in catalog.items():
        prefix = "SHEET-SKINCARE-"
        if not versioned_id.startswith(prefix) or product["category"] != "moisturizer":
            continue
        base, version = versioned_id.rsplit("-", 1)
        raw = basics[base.removeprefix(prefix)]
        if (version != product["version"][:16]
                or (raw["브랜드"] or "").strip() != product["brand"]
                or raw["제품명"].strip() != product["name"]
                or raw["제품유형"] not in {"크림", "로션"}):
            raise ValueError(f"Unverified cream or lotion identity: {versioned_id}")
        types[versioned_id] = "cream" if raw["제품유형"] == "크림" else "lotion"
    if not types or set(types.values()) != {"cream", "lotion"}:
        raise ValueError("Missing cream or lotion evidence")
    return {
        "source_sha256": source["sha256"],
        "catalog_sha256": hashlib.sha256(current_bytes).hexdigest(),
        "types": types,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = project()
    data = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.check:
        if OUTPUT.read_text() != data:
            raise SystemExit("Routine display product types differ from the verified source")
    else:
        OUTPUT.write_text(data)
    print(f"Verified {len(result['types'])} product types")


if __name__ == "__main__":
    main()
