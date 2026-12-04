import json
from pathlib import Path
from tools.slm_grade import calibrate, digest
from tools.slm_grade_judge import semantic_input
from slm_choice_judge import LocalJudge, PROMPTS, EXAMPLES

root=Path('build/slm-training-20261202')
judge=LocalJudge()
controls,enabled=calibrate(judge)
results=[]
ids={'cleanser-26-1','moisturizer-21-1','recent_change-22-3','cleanser-21-2','sun_removal-104-3','sun_removal-153-1'}
for row in map(json.loads,(root/'data/reference_grade_input.jsonl').open()):
    if row['case_id'] not in ids:continue
    data=semantic_input(row['request'],row['final']['content'],row['rubric'])
    result=judge.predict(json.dumps(data,ensure_ascii=False,sort_keys=True))
    results.append(dict(case_id=row['case_id'],results=result))
    print(row['case_id'],{k:v['status'] for k,v in result.items()},flush=True)
(root/'judge-choice-pilot.json').write_text(json.dumps(dict(controls=controls,enabled=enabled,results=results,
    prompt_sha256=digest([PROMPTS,EXAMPLES])),ensure_ascii=False,indent=2)+'\n')
print('controls',enabled,flush=True)
