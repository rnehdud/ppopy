"""Project positive leave-on label evidence from the catalog used by routine registration."""
import argparse
import json
from pathlib import Path
import re

from skin_engine.catalog_build import split_ingredients

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "skin_engine/config"
OUTPUT = CONFIG / "routine_schedule_role_labels.json"
EXCLUDED = re.compile(r"워시\s*오프|워시오프|클렌징|클렌저|마스크|아이크림|아이세럼|넥\s*샷|바디")


def project(rows, sheets, policy):
    versions = {key.rsplit("-", 1)[0]: (key, row) for key, row in sheets.items()}
    roles = {}
    for row in rows:
        p = row["product"]
        base, name = p["product_id"], p["name"]
        if p["category"] not in ("toner", "serum", "moisturizer") or EXCLUDED.search(name):
            continue
        pid, sheet = versions[base] if base.startswith("SHEET-") else (base, None)
        if sheet is not None and (sheet["name"] != name or not sheet["text"]
                                  or sheet["status"] not in ("usable", "unconfirmed")
                                  or sheet["text"] != p["sheet_source"]["raw_formula_as_reported"]):
            continue
        if sheet is None and p["ingredient_status"] != "verified":
            continue
        tokens = {i["name_normalized"] for i in row["ingredients_raw"]}
        if sheet:
            # Only use a literal INCI token in this observation, never an
            # association with a derivative or another product in a bundle.
            literal = {re.split(r"[（(]", token, maxsplit=1)[0].strip() for token in split_ingredients(sheet["text"])}
            tokens &= literal
        checked = policy["leave_on_labels"].get(pid)
        if checked:
            if sheet is None and (checked["catalog_name"] != name
                                  or checked["ingredient_sha256"] != p["normalized_ingredient_hash"]):
                continue
            role, ingredient, source = checked["role"], checked["ingredient"], checked["source"]
            if ingredient not in tokens or ingredient not in policy["ingredients"][role]:
                continue
        else:
            # A name plus a verified exact ingredient identifies a retinol skincare
            # product. An acid also needs an explicit exfoliant claim in the name.
            if not sheet or sheet["status"] != "usable":
                continue
            label_rows = p["sheet_source"]["observations_by_tab"].get("사람_추가정보", [])
            if len(label_rows) != 1:
                continue
            label = label_rows[0]["data"]
            directions = label.get("표시사용법") or ""
            if not re.search(r"발라|바릅|바른|펴바|흡수", directions) or re.search(r"헹구|헹궈|씻어내|씻어냅", directions):
                continue
            source = label.get("추가정보근거URL")
            if not source:
                continue
            if "레티놀" in name and "레티놀" in tokens:
                role, ingredient = "레티놀", "레티놀"
            else:
                if not re.search(r"엑스폴리|각질제거|각질관리", name):
                    continue
                matches = [(r, t) for r, marker in (("AHA", r"아하|AHA"), ("BHA", r"바하|BHA"))
                           if re.search(marker, name, re.I) for t in policy["ingredients"][r] if t in tokens]
                if not matches:
                    continue
                role, ingredient = matches[0]
        roles[pid] = dict(name=name, role=role, ingredient=ingredient, source=source,
                          version=sheet["version"] if sheet else p["normalized_ingredient_hash"])
    return {"roles": roles}


def sync(rows, sheets, *, check):
    policy = json.loads((CONFIG / "routine_schedule_evidence.json").read_bytes())
    result = project(rows, sheets, policy)
    data = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if check:
        if OUTPUT.read_text() != data:
            raise SystemExit("Schedule role index differs from catalog evidence")
    else:
        OUTPUT.write_text(data)
    print(f"{len(result['roles'])} schedule labels")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    catalog = json.loads((ROOT / "build/catalog.json").read_bytes())
    sheets = json.loads((CONFIG / "member_sheet_catalog.json").read_bytes())
    sync(catalog["products"], sheets, check=args.check)


if __name__ == "__main__":
    main()
