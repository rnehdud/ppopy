"""Check public snapshot bytes and syntax without private files or imports."""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
manifest = json.loads((ROOT / "source-manifest.json").read_text())
assert manifest["production_enabled"] is False
assert manifest["standalone_application"] is False
expected = set(manifest["files"])
actual = {str(p.relative_to(ROOT)) for directory in ("source", "native-patches")
          for p in (ROOT / directory).rglob("*") if p.is_file()}
if expected != actual:
    raise SystemExit("Snapshot inventory differs from reviewed manifest")
counts = {"files": 0, "python_syntax": 0, "json": 0, "jsonl_rows": 0, "example_substitutions_or_patches": 0}
for name, item in manifest["files"].items():
    path = ROOT / name
    if path.is_symlink() or ROOT not in path.resolve().parents:
        raise SystemExit("Unsafe snapshot path")
    raw = path.read_bytes()
    if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise SystemExit("Changed reviewed file: " + name)
    if not item["transformations"] and item["source_sha256"] != item["sha256"]:
        raise SystemExit("Unrecorded source transformation: " + name)
    if path.suffix == ".py":
        ast.parse(raw.decode(), filename=name)
        counts["python_syntax"] += 1
    if path.suffix == ".json":
        json.loads(raw)
        counts["json"] += 1
    if path.suffix == ".jsonl":
        for line in raw.decode().splitlines():
            if line.strip():
                json.loads(line)
                counts["jsonl_rows"] += 1
    counts["files"] += 1
    counts["example_substitutions_or_patches"] += bool(item["transformations"])
print(json.dumps(counts, sort_keys=True))
