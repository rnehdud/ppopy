"""Offline artifact-integrity checks, NOT semantic review or GPU inference."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import zipfile

BASE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def main():
    expected = read(BASE / 'files_sha256.json')
    actual_names = {p.relative_to(BASE).as_posix() for p in BASE.rglob('*')
                    if p.is_file() and p.name != 'files_sha256.json' and '__pycache__' not in p.parts}
    assert actual_names == set(expected), 'Missing or unexpected evidence files'
    for name, sha in expected.items():
        assert digest((BASE / name).read_bytes()) == sha, name

    archives = {}
    for filename in ['PPO-49_context_v4_actual_runs_20261201.zip', 'source_supplement.zip']:
        with zipfile.ZipFile(BASE / filename) as z:
            entries = json.loads(z.read('files_sha256.json'))
            assert set(z.namelist()) == set(entries) | {'files_sha256.json'}
            for name, sha in entries.items():
                assert not Path(name).is_absolute() and '..' not in Path(name).parts, name
                assert not name.lower().endswith(('.safetensors', '.bin', '.pt', '.pem', '.key')), name
                assert digest(z.read(name)) == sha, (filename, name)
            archives[filename] = len(entries)

    receipt = read(BASE / 'publication_receipt.json')
    original = receipt['historical_archive']
    assert digest((BASE / original['file']).read_bytes()) == original['sha256']
    metrics = read(BASE / 'comparison_metrics.json')
    observed = {}
    for group in metrics['sweep'] + metrics['paired']:
        folder = BASE / 'prompt_runs' / group['version']
        rows = [read(p) for p in sorted(folder.glob('synthetic-context-*.json'))]
        assert len(rows) == group['outputs'] == 10
        guards = 0
        for row in rows:
            result, mode = row['result'], row['input']['mode']
            content = result['raw_response']['content']
            headers = ['### 개별 권고 보류 안내', '### 필요한 다음 단계'] if mode == 'hold' else [
                '### 핵심 안내', '### 근거 및 이유', '### 확인이 필요한 한계']
            assert re.findall(r'^### .+$', content, re.MULTILINE) == headers
            assert result['finish_reason'] == 'stop'
            assert (folder / (row['case_id'] + '.txt')).read_text(encoding='utf-8') == content
            assert (folder / (row['case_id'] + '.system.txt')).read_text(encoding='utf-8') == result['serialized_model_system']
            guards += result['guardrail_passed']
        assert guards == group['guardrail_pass']
        observed[group['version']] = len(rows)

    reviews = read(BASE / 'manual_review_paired_20.json')
    assert len(reviews) == 20
    decisions = {}
    for review in reviews:
        path = BASE / review['raw_file'].replace('\\', '/')
        assert digest(path.read_bytes()) == review['raw_file_sha256']
        assert review['quoted_raw_output'] in read(path)['result']['raw_response']['content']
        assert review['human_review'] == 'unreviewed'
        decisions.setdefault(review['version'], Counter())[review['decision']] += 1
    assert {k: dict(v) for k, v in decisions.items()} == metrics['manual_review_counts']
    for path in sorted((BASE / 'frozen_inputs').glob('*.json')):
        left = read(BASE / 'prompt_runs/paired_literature_only' / path.name)['result']['serialized_model_user']
        right = read(BASE / 'prompt_runs/paired_draft_kb_comparison' / path.name)['result']['serialized_model_user']
        assert left == right, path.name

    print(json.dumps({'passed': True, 'files_checked': len(expected), 'archives': archives,
                      'saved_model_outputs_checked': sum(observed.values()), 'review_links_checked': len(reviews),
                      'paired_user_json_identical': True, 'model_or_api_calls': 0,
                      'semantic_correctness_certified': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
