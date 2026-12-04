"""Convert a verified read-only Sheets XLSX export to the project's snapshot format."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / 'data/product_import_20261112_v2'
OLD = ROOT / 'data/product_import_20261112'
EXPORT = Path('/tmp/skinanalysis-import-20261112-latest/skincare.xlsx')


def main():
    DEST.mkdir(exist_ok=True)
    for name in ('cleanser', 'sunscreen'):
        shutil.copy2(OLD / (name + '.json'), DEST / (name + '.json'))
    snap = json.loads((OLD / 'skincare.json').read_text())
    wb = load_workbook(EXPORT, read_only=True, data_only=True)
    for tab, table in snap['tabs'].items():
        rows = []
        for row in wb[tab].iter_rows(min_row=1, max_row=1000, max_col=26, values_only=True):
            values = [v.isoformat() if isinstance(v, (date, datetime)) else v for v in row]
            while values and values[-1] in (None, ''):
                values.pop()
            rows.append(values)
        while rows and not rows[-1]:
            rows.pop()
        table['values'] = rows
        table['range'] = f"'{tab}'!A1:Z{len(rows)}"
    snap['captured_at'] = datetime.now(timezone.utc).isoformat()
    snap['read_window'] = {'method': 'Google Drive native XLSX export; cached values',
        'modified_time_before': '2026-11-12T08:46:22.418Z',
        'modified_time_after': '2026-11-12T08:46:22.418Z', 'modified_time_unchanged': True,
        'export_sha256': sha256(EXPORT.read_bytes()).hexdigest()}
    (DEST / 'skincare.json').write_text(json.dumps(snap, ensure_ascii=False, indent=2) + '\n')
    print({tab: len(table['values']) - 1 for tab, table in snap['tabs'].items()})


if __name__ == '__main__':
    main()
