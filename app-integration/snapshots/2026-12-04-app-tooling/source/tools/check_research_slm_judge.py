import json
from pathlib import Path

from tools.slm_grade import calibrate, grade, digest
from research_slm_judge import LocalJudge, PROMPT

out = Path('build/slm-training-20261202/judge-facts-pilot.jsonl')
assert not out.exists()
judge = LocalJudge()
controls, enabled = calibrate(judge)
out.with_suffix('.meta.json').write_text(json.dumps(dict(controls=controls, enabled=enabled, prompt=digest(PROMPT)), ensure_ascii=False, indent=2))
print('calibration', enabled, flush=True)
rows = [json.loads(x) for x in Path('build/slm-training-20261202/data/reference_grade_input.jsonl').open()]
with out.open('x') as handle:
    for row in rows:
        if row['case_id'] not in {'cleanser-26-1','moisturizer-21-1','recent_change-22-3','cleanser-21-2','sun_removal-104-3','sun_removal-153-1'}:
            continue
        result = grade(row, 'reference', {}, judge, enabled)
        handle.write(json.dumps(result, ensure_ascii=False) + '\n')
        handle.flush()
        print(row['case_id'], result['final']['status'], flush=True)
