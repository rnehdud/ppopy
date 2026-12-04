"""Prepare blinded judge inputs from pinned serving messages and saved outputs."""
import argparse
import json
from pathlib import Path
import random
from .judge_core import make_payload,digest,validate_payload,overall,AXES


def keyed(path):
    rows=[json.loads(line) for line in path.open()]
    found={r['case_id']:r for r in rows}
    if len(found)!=len(rows):raise ValueError('Duplicate case IDs: '+str(path))
    return found


def prepare(inputs,outputs,criteria=None):
    records=[];mapping=[]
    for group,predictions in enumerate(outputs):
        for case_id,prediction in predictions.items():
            source=inputs[case_id]
            if prediction['input_sha256']!=source['input_sha256']:raise ValueError('Output/input fingerprint mismatch')
            messages=source['messages']
            if len(messages)!=2 or messages[1]['role']!='user':raise ValueError('Expected exact serving system/user pair')
            brief=json.loads(messages[1]['content'])
            rule=(criteria or inputs)[case_id]['rubric']
            answer=prediction.get('content') or prediction.get('raw')
            if not answer:raise ValueError('Missing answer')
            payload=make_payload(brief,rule,answer);validate_payload(payload)
            opaque=digest([case_id,group,source['input_sha256']])[:24]
            records.append({'case_id':opaque,'payload':payload,'input_sha256':digest(payload)})
            mapping.append({'case_id':opaque,'original_case_id':case_id,'group':group,
                            'generation_input_sha256':source['input_sha256'],
                            'delivery_passed':prediction.get('passed'),
                            'family_id':source.get('family_id'),'topic':source.get('topic'),
                            'evaluated_text':'content' if prediction.get('content') else 'raw_blocked_or_unrendered'})
    random.Random(42819).shuffle(records)
    return records,mapping


def merge(mapping, graded, *, qualified):
    by_id={r['case_id']:r for r in graded}
    if len(by_id)!=len(graded):raise ValueError('Duplicate grade IDs')
    if set(by_id)-{m['case_id'] for m in mapping}:raise ValueError('Unmapped grader results')
    combined=[]
    for m in mapping:
        row=by_id.get(m['case_id']);verdict=row['verdict'] if row else dict.fromkeys(AXES,'review')
        semantic=overall(verdict) if qualified else 'review'
        joint='fail' if m['delivery_passed'] is False or semantic=='fail' else 'pass' if m['delivery_passed'] is True and semantic=='pass' else 'review'
        combined.append({**m,'semantic':semantic,'joint':joint,'verdict':verdict,'judge_qualified':qualified})
    return combined


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs',type=Path,required=True)
    parser.add_argument('--outputs',type=Path,action='append',required=True)
    parser.add_argument('--criteria',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();mapping_path=args.out.with_suffix('.mapping.json')
    if args.out.exists() or mapping_path.exists():raise ValueError('Preserve previous prepared inputs')
    rows,mapping=prepare(keyed(args.inputs),[keyed(p) for p in args.outputs],keyed(args.criteria) if args.criteria else None)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
    mapping_path.write_text(json.dumps({'groups':[str(p) for p in args.outputs],'rows':mapping},ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'cases':len(rows),'input_sha256':digest(rows)}))

if __name__=='__main__':main()
