"""Incremental, resumable review using the existing independent local grader."""
import argparse
import json
from pathlib import Path
import time

from tools.slm_grade import LocalJudge, calibrate, grade, digest, MODEL, REVISION, PROMPT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.input.open()]
    run = {'input_hash': digest(rows), 'model': MODEL, 'revision': REVISION, 'prompt_hash': digest(PROMPT)}
    meta = args.out.with_suffix('.meta.json')
    if meta.exists():
        old = json.loads(meta.read_text())
        assert all(old[k] == v for k, v in run.items()), 'Resume input or judge changed'
    judge = LocalJudge()
    controls, enabled = calibrate(judge)
    run.update(calibration=controls, enabled_axes=enabled)
    meta.write_text(json.dumps(run, ensure_ascii=False, indent=2) + '\n')
    print('enabled_axes', enabled, flush=True)
    done = {json.loads(line)['case_id'] for line in args.out.open()} if args.out.exists() else set()
    with args.out.open('a') as out:
        for row in rows:
            if row['case_id'] in done:
                continue
            started = time.monotonic()
            result = grade(row, 'reference', {}, judge, enabled)
            result['review_seconds'] = time.monotonic() - started
            out.write(json.dumps(result, ensure_ascii=False) + '\n')
            out.flush()
            print(row['case_id'], round(result['review_seconds'], 2), flush=True)


if __name__ == '__main__':
    main()
