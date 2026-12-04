"""Closed archive on an explicitly pinned server source; no deployment executor."""
from copy import copy
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
FILES = ("skin_engine/kb_preview/member_afa.py", "skin_engine/kb_preview/member_afa_v5.py",
         "skin_engine/kb_preview/member_afa_public.py", "skin_engine/kb_preview/member_rounds.py", "skin_engine/kb_preview/member_completion.py", "skin_engine/kb_preview/member_http.py",
         *("skin_engine/dev_afa/" + name + ".py" for name in ("v5_policy", "v5_plan", "v5_adapter", "v5_research", "v5_removal", "v5_state_plans")),
         "skin_engine/dev_afa/whole.py", "skin_engine/config/afa_v5_state_plans.json", "skin_engine/config/routine_schedule_role_labels.json",
         "skin_engine/config/afa_v5.json", "skin_engine/config/afa_research_contract.json",
         "skin_engine/config/afa_v5_removal_relations.json")
GATE = "skin_engine/config/app_public_runtime_review.json"
MANIFEST = "public-source-manifest.json"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def prepare(base, expected_hash, output, *, files=None):
    if sha(base.read_bytes()) != expected_hash:
        raise ValueError("Pinned source archive mismatch")
    changed = {name: (ROOT / name).read_bytes() for name in (FILES if files is None else files)}
    with ZipFile(base) as old:
        manifest = json.loads(old.read(MANIFEST))
        if set(old.namelist()) != set(manifest["files"]) | {MANIFEST, GATE}:
            raise ValueError("Unexpected archive inventory")
        if any(sha(old.read(name)) != digest for name, digest in manifest["files"].items()):
            raise ValueError("Source manifest mismatch")
        release = json.loads(old.read("skin_engine/config/app_data_use_release_policy.json"))
        if release["research_runtime_enabled"] or release["research_export_enabled"]:
            raise ValueError("This candidate expects the existing research-OFF baseline")
        gate = json.loads(old.read(GATE))
        gate.update(selected=False, public_enabled=False, deployment=None, internal_worker=None, owner_go_receipt_sha256=None)
        changed[GATE] = encode(gate)
        manifest["files"].update({name: sha(data) for name, data in changed.items() if name != GATE})
        output.mkdir(parents=True, exist_ok=False)
        with ZipFile(output / "closed-candidate.zip", "w") as new:
            for info in old.infolist():
                name = info.filename
                new.writestr(copy(info), encode(manifest) if name == MANIFEST else changed.get(name, old.read(name)))
            for name in sorted(set(changed) - set(old.namelist())):
                info = ZipInfo(name, (2026, 11, 28, 0, 0, 0)); info.compress_type = ZIP_DEFLATED
                new.writestr(info, changed[name])
    result = {"base_sha256": expected_hash, "candidate_sha256": sha((output / "closed-candidate.zip").read_bytes()),
              "changed_files": {name: sha(data) for name, data in changed.items()}, "public_enabled": False,
              "member_default_enabled": json.loads(changed["skin_engine/config/afa_v5.json"])["member_default_enabled"],
              "research_enabled": False, "AWS_calls": 0, "deployed": False}
    (output / "manifest.json").write_bytes(encode(result) + b"\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--expected-base-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.base, args.expected_base_sha256, args.output)
