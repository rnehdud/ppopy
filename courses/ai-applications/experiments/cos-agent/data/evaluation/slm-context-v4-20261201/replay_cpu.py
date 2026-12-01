"""Restore reviewed source overlays into an ignored scratch tree and run CPU checks."""
import io
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / 'docs/source-manifest.json').is_file() and (p / 'tools').is_dir())
REL = Path('courses/ai-applications/experiments/cos-agent')
SHARE = ROOT / REL / 'data/evaluation/slm-context-v4-20261201'
SCRATCH = ROOT / 'outputs/slm_context_v4_review_replay' / ('run_' + str(time.time_ns()))
SCRATCH.mkdir(parents=True)
paths = ['KB', 'skin_engine', 'tools', 'examples/afa', 'app-preview/catalog', 'docs/source-manifest.json']
paths += [(REL / name).as_posix() for name in ['beauty_agent', 'data/rag', 'data/fixtures', 'data/qlora/v2/qlora_solution_hold_v2.jsonl', 'tests', 'pyproject.toml', 'uv.lock']]
imports = json.loads((ROOT / 'docs/source-manifest.json').read_text(encoding='utf-8'))['files']
paths.extend(entry['path'].replace('\\', '/') for entry in imports)
base = subprocess.check_output(['git', 'archive', '--format=zip', 'c09f849ec53f25e03042d7b3bd27a8ba063e8efd', '--', *paths], cwd=ROOT)
with zipfile.ZipFile(io.BytesIO(base)) as z:
    z.extractall(SCRATCH)
# git archive emits normalized blobs, whereas imported snapshot hashes include
# their original newlines. Reconstruct only bytes that match the frozen SHA.
# This operates in scratch, never edits the real KB/manifest or weakens checks.
restored_newlines = []
for entry in imports:
    path = SCRATCH / entry['path']
    raw = path.read_bytes()
    lf = raw.replace(b'\r\n', b'\n')
    candidates = [raw, lf, lf.replace(b'\n', b'\r\n')]
    matched = next((b for b in candidates if len(b) == entry['bytes'] and hashlib.sha256(b).hexdigest() == entry['sha256']), None)
    assert matched is not None, entry['path']
    if raw != matched:
        path.write_bytes(matched)
        restored_newlines.append(entry['path'])
for archive in [SHARE / 'PPO-49_context_v4_actual_runs_20261201.zip', SHARE / 'source_supplement.zip']:
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if info.is_dir() or not info.filename.startswith('source_snapshot/'):
                continue
            relative = info.filename.removeprefix('source_snapshot/')
            dest = SCRATCH / relative
            assert dest.resolve().is_relative_to(SCRATCH.resolve())
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(info))

cos = SCRATCH / REL
python = next((p for p in [ROOT / REL / '.venv/Scripts/python.exe', ROOT / REL / '.venv/bin/python']
               if p.is_file()), Path(sys.executable))
env = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', 'PYTHONPATH': os.pathsep.join([str(SCRATCH), str(cos)])}
commands = [
    [str(python), '-m', 'pytest', '-q', 'tests/test_context_contract.py', 'tests/test_slm_client.py', 'tests/test_demo_pipeline.py', 'tests/test_v3_contracts.py'],
    [str(python), 'scripts/run_context_experiment.py', '--out', str(SCRATCH / 'outputs/cpu_replay')],
]
results = []
for command in commands:
    result = subprocess.run(command, cwd=cos, env=env, capture_output=True)
    record = {'command': command, 'exit_code': result.returncode,
              'stdout': result.stdout.decode('utf-8', 'replace'), 'stderr': result.stderr.decode('utf-8', 'replace')}
    results.append(record)
    print(json.dumps({'exit_code': result.returncode, 'command': command, 'stdout_tail': record['stdout'][-2400:], 'stderr': record['stderr']}, ensure_ascii=False), flush=True)
    if result.returncode:
        break
if all(r['exit_code'] == 0 for r in results):
    actual = json.loads((SCRATCH / 'outputs/cpu_replay/simulation_manifest.json').read_text(encoding='utf-8'))
    expected = json.loads((SHARE / 'simulation_manifest.json').read_text(encoding='utf-8'))
    assert actual == expected
    print(json.dumps({'simulation_manifest_exact_match': True, 'turns': actual['turns'], 'model_calls': actual['model_calls']}))
receipt = {'kind': 'CPU_snapshot_restore_verification_not_model_inference', 'scratch': str(SCRATCH),
           'commands': results, 'passed': all(r['exit_code'] == 0 for r in results),
           'new_model_or_gpu_calls': 0, 'runtime_tree_modified': False,
           'newline_restoration': {'method': 'only LF/CRLF candidates matching original frozen byte count and SHA256', 'files': restored_newlines}}
(SCRATCH / 'replay_verification.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
print(json.dumps({'receipt': str(SCRATCH / 'replay_verification.json'), 'passed': receipt['passed']}))
sys.exit(0 if receipt['passed'] else 1)
