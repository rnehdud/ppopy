"""GPU 없이 보관 파일·raw 해시·동일 검증 입력을 확인해요. 의미 품질 검수는 아니에요."""
from pathlib import Path
import ast
import hashlib
import json
import re

HERE = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    manifest = json.loads((HERE / 'artifact_manifest.json').read_text(encoding='utf-8'))
    actual = {p.relative_to(HERE).as_posix() for p in HERE.rglob('*') if p.is_file()
              and '__pycache__' not in p.parts and p.name != 'artifact_manifest.json'}
    assert set(manifest) == actual, (set(manifest) - actual, actual - set(manifest))
    for name, expected in manifest.items():
        p = HERE / name
        assert digest(p.read_bytes()) == expected, name
        assert p.suffix.lower() not in {'.pt', '.pth', '.bin', '.safetensors', '.ckpt', '.pdf', '.zip'}, name
        if p.suffix == '.json':
            json.loads(p.read_text(encoding='utf-8'))
        elif p.suffix == '.jsonl':
            for line in p.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    json.loads(line)
        elif p.suffix == '.py':
            ast.parse(p.read_text(encoding='utf-8'), filename=name)
        elif p.suffix == '.ipynb':
            notebook = json.loads(p.read_text(encoding='utf-8'))
            assert notebook['nbformat'] == 4
            for cell in notebook['cells']:
                if cell['cell_type'] != 'code':
                    continue
                code = ''.join(cell['source'])
                if code.startswith('%%writefile'):
                    code = code.partition('\n')[2]
                if not code.lstrip().startswith(('!', '%')):
                    ast.parse(code, filename=name)
        if p.suffix in {'.md', '.py', '.json', '.ipynb', '.txt', '.log', '.jsonl'}:
            text = p.read_text(encoding='utf-8')
            assert not re.search(r'hf_[A-Za-z0-9]{24,}|sk-[A-Za-z0-9]{24,}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY', text), name
    copies = json.loads((HERE/'source_files.json').read_text(encoding='utf-8'))['files']
    for receipt in copies:
        p = HERE/receipt['path']
        assert digest(p.read_bytes()) == receipt['sha256'], receipt['path']
        assert p.stat().st_size == receipt['bytes']

    first = HERE/'nlu_980/initial_epochs1_2/results/raw_outputs'
    resumed = HERE/'nlu_980/continuation_epochs3_5/results/raw_outputs'
    epochs = []
    checked_raw = 0
    for raw in (HERE/'nlu_980').glob('*/results/raw_outputs/*/raw_answers.jsonl'):
        for row in map(json.loads, raw.read_text(encoding='utf-8').splitlines()):
            assert digest(row['text'].encode('utf-8')) == row['content_sha256'], (str(raw), row['row_id'])
            assert row['human_approved'] is False
            checked_raw += 1
    for epoch in range(1, 6):
        base = first if epoch <= 2 else resumed
        rows = [json.loads(line) for line in (base/f'epoch-{epoch:02d}'/'raw_answers.jsonl').read_text(encoding='utf-8').splitlines()]
        assert len(rows) == 98
        epochs.append({r['row_id']:(r['input_messages'], r['reference_teacher_answer']) for r in rows})
    assert all(e == epochs[0] for e in epochs)
    rag = HERE/'solution_pr39_pr40'
    records = [json.loads(s) for s in (rag/'vllm_raw_outputs.jsonl').read_text(encoding='utf-8').splitlines()]
    review = [json.loads(s) for s in (rag/'semantic_review.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(records) == 52 and len(review) == 26
    print(json.dumps({'passed':True, 'files_checked':len(manifest), 'exact_source_copies':len(copies),
                      'nlu_raw_hashes_checked':checked_raw, 'same_98_val_inputs_and_teacher_across_5_epochs':True,
                      'rag_before_after_records':len(records), 'rag_paired_reviews':len(review),
                      'new_training_or_semantic_approval':False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
