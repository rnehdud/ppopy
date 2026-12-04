"""Freeze the final paired inputs and independent rubric before model comparison."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from generate_slm_evaluation import scenario_signature
from package_routine_sessions import build_messages, SLMRequest, digest, check_source
from slm_research_rubric import rubric

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT/'build/slm-training-20261202'


def main():
    protected = set(json.loads((WORK/'data/protected-signatures.json').read_text()))
    prepared = {r['case_id']:r['request'] for p in (WORK/'eval-final-retrieval').glob('*.jsonl') for r in map(json.loads,p.open())}
    rows = [json.loads(line) for p in sorted((WORK/'eval-final').glob('*.jsonl')) for line in p.open()]
    assert len(rows) == len(prepared) == 1000
    signatures = {}
    output, criteria = [], []
    for row in rows:
        req = prepared[row['case_id']]
        source_check = SLMRequest.model_validate(req)
        check_source(row, source_check)
        signature = scenario_signature(req)
        assert signature not in protected
        assert signature not in signatures or signatures[signature] == row['family']
        signatures[signature] = row['family']
        messages = build_messages(source_check, profile='qwen35-routine-v4')
        output.append(dict(case_id=row['case_id'],family_id=row['family'],topic=row['topic'],
                           pair_kind=row['pair_kind'],request=req,messages=messages,input_sha256=digest(messages)))
        criteria.append(dict(case_id=row['case_id'],family_id=row['family'],topic=row['topic'],
                             pair_kind=row['pair_kind'],rubric=rubric(req),
                             source=dict(answers={key:f['raw_value'] for key,f in req['context']['scoped_answers'].items()},
                                         catalog_versions={p['product_id']:p['version'] for p in req['product_evidence']})))
    target=WORK/'data'
    for name,values in [('evaluation1000.jsonl',output),('evaluation1000_criteria.jsonl',criteria)]:
        p=target/name
        assert not p.exists(), 'Frozen test must not be overwritten'
        p.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in values))
    manifest=dict(examples=len(output),families=len({r['family_id'] for r in output}),
                  topic_counts=dict(Counter(r['topic'] for r in output)),
                  pairs=dict(Counter(r['pair_kind'] for r in output if r['case_id'].endswith('-b'))),
                  modes=dict(Counter(r['request']['mode'] for r in output)),
                  normalized_signatures=len(signatures), protected_signatures=len(protected),
                  cross_family_or_partition_overlap=0,
                  input_sha256=sha256((target/'evaluation1000.jsonl').read_bytes()).hexdigest(),
                  criteria_sha256=sha256((target/'evaluation1000_criteria.jsonl').read_bytes()).hexdigest(),
                  generator_sha256=sha256((ROOT/'tools/generate_slm_evaluation.py').read_bytes()).hexdigest(),
                  rubric_sha256=sha256((ROOT/'tools/slm_research_rubric.py').read_bytes()).hexdigest(),
                  corpus_sha256=json.loads((ROOT/'build/foam-removal-20261202/index/manifest.json').read_text())['corpus_sha256'],
                  no_candidate_outputs_used=True,weather_included=False,synthetic_only=True)
    (ROOT/'docs/launch_evidence/ledger/P3-A05-slm-training-20261202/evaluation-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(manifest,ensure_ascii=False))


if __name__=='__main__':
    main()
