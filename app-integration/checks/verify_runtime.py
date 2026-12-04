"""Verify the selected course runtime without importing optional dependencies."""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
manifest = json.loads((ROOT / 'app-integration/ios-runtime-source-manifest.json').read_text())
followup = json.loads((ROOT / 'app-integration/ios-runtime-weather-20261204.json').read_text())
expected = dict(manifest['files'])
for name, item in followup['files'].items():
    if name not in expected or item['previous_sha256'] != expected[name]['sha256']:
        raise SystemExit('Invalid runtime follow-up provenance: ' + name)
    expected[name] = item
for name, item in expected.items():
    path = ROOT / name
    if path.is_symlink() or ROOT not in path.resolve().parents:
        raise SystemExit('Unsafe runtime source path')
    raw = path.read_bytes()
    if len(raw) != item['bytes'] or hashlib.sha256(raw).hexdigest() != item['sha256']:
        raise SystemExit('Changed runtime source: ' + name)
    if path.suffix == '.py':
        ast.parse(raw.decode(), filename=name)
print(f"Verified {len(expected)} current runtime files ({len(followup['files'])} explicit weather follow-ups)")
