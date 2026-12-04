"""Assemble a closed server candidate on the receipted auth29 base. No AWS calls."""
from copy import copy
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'build/weekly-afa-repair-20261118'
OUT = ROOT / 'build/member-catalog-20261118'
FILES = ('skin_engine/app_product_discovery_entry.py','skin_engine/app_product_discovery_route.py',
         'skin_engine/app_product_discovery_composition.py','skin_engine/app_public_catalog_search.py',
         'skin_engine/member_sheet_catalog.py','skin_engine/member_catalog.py','skin_engine/canonical_catalog.py',
         'skin_engine/config/product_catalog.json','skin_engine/kb_preview/release_catalog.py',
         'skin_engine/dev_afa/breakout.py','skin_engine/dev_afa/whole.py','skin_engine/kb_preview/member_afa.py',
         'skin_engine/kb_preview/member_result.py','skin_engine/config/sunscreen_removal_labels.json',
         'skin_engine/dev_afa/sun_removal.py','skin_engine/config/sunscreen_removal_review.json')
FILES += ('skin_engine/kb_preview/member_context.py','skin_engine/config/member_context_reuse.json',
          'skin_engine/kb_preview/member_rounds.py','skin_engine/kb_preview/member_completion.py',
          'skin_engine/kb_preview/member_http.py','skin_engine/kb_preview/member_summary.py',
          'skin_engine/miray_closed_loop_envelope_store_test.py')
GATE = 'skin_engine/config/app_public_runtime_review.json'
MANIFEST = 'public-source-manifest.json'


def encoded(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def prepare():
    receipt = json.loads((BASE / 'server-receipt.json').read_bytes())
    base = BASE / 'sealed-auth29.zip'
    if receipt['source_sha256'] != sha(base.read_bytes()) or not receipt['API_switched'] or receipt['research_enabled']:
        raise ValueError('Expected completed auth29 deployment receipt')
    OUT.mkdir(parents=True, exist_ok=True)
    changed = {n:(ROOT/n).read_bytes() for n in FILES}
    with ZipFile(base) as old, ZipFile(OUT/'closed-candidate.zip','w') as new, ZipFile(OUT/'delta.zip','w') as delta:
        manifest = json.loads(old.read(MANIFEST))
        if any(sha(old.read(n)) != v for n,v in manifest['files'].items()):
            raise ValueError('Previous package manifest mismatch')
        gate = json.loads(old.read(GATE))
        gate.update(selected=False, public_enabled=False, deployment=None)
        manifest['files'].update({n:sha(data) for n,data in changed.items()})
        changed[GATE] = encoded(gate)
        for info in old.infolist():
            n = info.filename
            new.writestr(copy(info), encoded(manifest) if n==MANIFEST else changed.get(n, old.read(n)))
            if n in changed:
                delta.writestr(copy(info),changed[n])
        for n in sorted(set(changed)-set(old.namelist())):
            info = ZipInfo(n,(2026,11,18,0,0,0))
            info.compress_type = ZIP_DEFLATED
            for target in (new,delta):
                target.writestr(copy(info),changed[n])
    print(OUT/'closed-candidate.zip', sha((OUT/'closed-candidate.zip').read_bytes()))


if __name__ == '__main__':
    prepare()
