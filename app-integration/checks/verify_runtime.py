"""Verify the selected course runtime without importing optional dependencies."""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
manifest = json.loads((ROOT / 'app-integration/ios-runtime-source-manifest.json').read_text())
for name, item in manifest['files'].items():
    path = ROOT / name
    if path.is_symlink() or ROOT not in path.resolve().parents:
        raise SystemExit('Unsafe runtime source path')
    raw = path.read_bytes()
    if len(raw) != item['bytes'] or hashlib.sha256(raw).hexdigest() != item['sha256']:
        raise SystemExit('Changed runtime source: ' + name)
    if path.suffix == '.py':
        ast.parse(raw.decode(), filename=name)
print(f"Verified {len(manifest['files'])} current runtime files")
