"""Build an isolated, secret-free source distribution; does not deploy anything.

Install the pinned Python dependencies in vendor for the target OS/architecture.
This archive contains source only and is not a complete Lambda deployment ZIP.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
AGENT = 'courses/ai-applications/experiments/cos-agent/'
EXPLICIT = {
    'tools/ios_lambda_runtime.py', 'tools/afa_preview.py',
    'tools/control_plane_review.py', 'tools/control_plane_acquisition.py',
    'tools/control_plane_care.py', 'tools/preview_routine_approval.py',
    'app-integration/ios-runtime-requirements.txt',
    AGENT + 'beauty_agent/weather_policy.json',
}


def build(destination):
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    selected = set(EXPLICIT)
    for name in tracked:
        if ((name.startswith('skin_engine/') and Path(name).suffix in {'.py', '.json'})
                or (name.startswith('KB/') and name.endswith('.json'))
                or (name.startswith(AGENT + 'beauty_agent/') and name.endswith('.py'))
                or name.startswith(AGENT + 'data/rag/corpus/')
                or name.startswith(AGENT + 'data/rag/layer2/corpus/')
                or name in {AGENT + 'data/rag/layer2/' + n for n in ('CORPUS_MANIFEST.md', 'METADATA.md', 'SOURCES.md')}
                or name == 'examples/afa/routine.json'):
            selected.add(name)
    data = {name: (ROOT / name).read_bytes() for name in sorted(selected)}
    manifest = {'schema': 'ppopy-ios-runtime-source-v1',
        'base_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip(),
        'dependencies_included': False,
        'files': {name: sha256(value).hexdigest() for name, value in data.items()}}
    data['runtime-source-manifest.json'] = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()
    with ZipFile(destination, 'x', compression=ZIP_DEFLATED) as archive:
        for name, value in data.items():
            info = ZipInfo(name, (2026, 12, 3, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, value)
    return {'files': len(selected), 'sha256': sha256(Path(destination).read_bytes()).hexdigest(),
            'dependencies_included': False, 'deployed': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    print(json.dumps(build(parser.parse_args().output)))
