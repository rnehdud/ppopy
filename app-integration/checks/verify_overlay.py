"""Verify selected public source; optionally stage offline against an exact base."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
manifest = json.loads((ROOT/'source-manifest.json').read_text())
parser = argparse.ArgumentParser()
parser.add_argument('--base', type=Path)
parser.add_argument('--output', type=Path)
a = parser.parse_args()
for name, item in manifest['files'].items():
    p = REPO/name
    if hashlib.sha256(p.read_bytes()).hexdigest() != item['sha256']:
        raise SystemExit('Changed reviewed file: '+name)
    if p.suffix == '.py':
        ast.parse(p.read_text(), filename=name)
print(f"Verified {len(manifest['files'])} selected files")
if bool(a.base) != bool(a.output):
    parser.error('--base and --output are required together')
if a.base:
    if hashlib.sha256(a.base.read_bytes()).hexdigest() != manifest['baseline_zip_sha256']:
        raise SystemExit('Exact Lambda 45 baseline required')
    if a.output.exists():
        raise SystemExit('Output already exists; choose a new path')
    overlay = ROOT/'overlay'
    changes = {str(p.relative_to(overlay)):p.read_bytes() for p in (overlay/'skin_engine').rglob('*') if p.is_file()}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(a.base) as base, ZipFile(a.output, 'x') as result:
        for info in base.infolist():
            data = changes.pop(info.filename, None)
            result.writestr(info, base.read(info.filename) if data is None else data)
        for name, data in changes.items():
            result.writestr(name, data)
    print('Created offline source verification package; not a deployable release')
