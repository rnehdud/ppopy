"""Check the published catalog's identity and preservation of source observations.

Uses only public files in an isolated, temporary source composition. This is
data-integrity verification, not a rebuild from private deployment inputs.
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]


def check(directory):
    spec = importlib.util.spec_from_file_location(
        "shared_canonical_catalog", directory / "skin_engine/canonical_catalog.py"
    )
    catalog = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catalog)
    document = catalog.load()
    config = directory / "skin_engine/config"
    active = json.loads((config / "member_sheet_catalog.json").read_bytes())
    history = json.loads((config / "member_sheet_catalog_history.json").read_bytes())
    if active.keys() & history.keys():
        raise ValueError("Current and historical observation identities overlap")
    for pid, observation in (active | history).items():
        row = document["records"][pid]
        if (row["history"]["sheet_observation"] != observation
                or row["product"]["version"] != observation["version"]
                or row["original_names"] != [observation["name"]]
                or (pid in history and row["active"])):
            raise ValueError("Observation/version/history changed: " + pid)
    rejected = {row["product_id"] for row in document["name_link_rejections"]}
    if not {"한율-204014", "브링그린-248626", "AHC-223207"} <= rejected:
        raise ValueError("Known raw-token name-link rejections were lost")
    return {
        "canonical_records": len(document["records"]),
        "current_sheet_observations_preserved": len(active),
        "historical_sheet_observations_preserved": len(history),
        "known_name_link_rejections_preserved": 3,
        "scope": "identity_and_history_not_eligibility_or_efficacy",
    }


if __name__ == "__main__":
    with TemporaryDirectory(prefix="ppopy-shared-catalog-") as temporary:
        directory = Path(temporary) / "source"
        subprocess.run(
            [sys.executable, str(ROOT / "tools/materialize_final_app.py"),
             "--output", str(directory)], check=True, capture_output=True,
        )
        print(json.dumps(check(directory), sort_keys=True))
