"""Join reference or candidate answers to only their matching session for slm_grade."""
import argparse
import json
from pathlib import Path

def index(path):
    rows={}
    for line in path.read_text().splitlines():
        row=json.loads(line)
        key=row['case_id']
        if key in rows:
            raise ValueError(f'Duplicate case: {key}')
        rows[key]=row
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',type=Path,required=True)
    parser.add_argument('--predictions',type=Path,required=True,help='JSONL with case_id and final {content,cited_evidence_refs}')
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    src=index(args.dataset/'sources.jsonl')
    rubrics=index(args.dataset/'criteria.jsonl')
    requests={k:v['request'] for split in ('train','dev','test') for k,v in index(args.dataset/(split+'.jsonl')).items()}
    with args.out.open('w') as output:
        for case,pred in index(args.predictions).items():
            original=src[case]
            answers={'context.concern':original['concern'],'context.discomfort':original['context']['discomfort']}
            answers.update({q['id']:q['answer'] for q in original['questions']})
            record=dict(data_kind='synthetic_only',case_id=case,request=requests[case],final=pred['final'],
                        source=dict(answers=answers,catalog_versions=original['product_versions']),rubric=rubrics[case]['rubric'])
            for field in ('raw','fallback','latency_ms','runtime_flags'):
                if field in pred: record[field]=pred[field]
            output.write(json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n')

if __name__=='__main__':
    main()
