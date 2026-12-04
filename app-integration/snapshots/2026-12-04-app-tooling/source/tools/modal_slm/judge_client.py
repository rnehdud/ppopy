"""Invoke the deployed private judge with budget reservation and local evidence."""
import argparse
import json
from pathlib import Path
import modal
from .judge import CONFIG,ENGINE_PIN
from .judge_core import digest,validate_payload
from .judge_budget import reserve,finish

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--job',required=True)
    parser.add_argument('--diagnostic',action='store_true')
    parser.add_argument('--budget-policy',type=Path,help='Separately authorized evaluation phase; preserves construction history')
    args=parser.parse_args()
    if args.output.exists():raise ValueError('Output already exists')
    rows=[json.loads(line) for line in args.input.open()]
    payload=[{k:r[k] for k in ('case_id','payload','input_sha256')} for r in rows]
    for r in payload:
        validate_payload(r['payload'])
        if digest(r['payload'])!=r['input_sha256']:raise ValueError('Input fingerprint mismatch')
    cached=modal.Function.from_name(CONFIG['app_name'],'read_completed')
    result=cached.remote(args.job,ENGINE_PIN,[(r['case_id'],r['input_sha256']) for r in payload],args.diagnostic)
    if result is None:
        call=reserve(args.job,digest(payload),policy_path=args.budget_policy)
        try:
            fn=modal.Function.from_name(CONFIG['app_name'],'grade_batch')
            result=fn.remote(payload,args.job,ENGINE_PIN,args.diagnostic)
        except BaseException:
            finish(call,'failed_or_interrupted_reservation_retained',policy_path=args.budget_policy);raise
        finish(call,'completed_bounded_cost_retained',result,policy_path=args.budget_policy)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'cases':len(result['results']),'complete':result['complete'],'engine_pin':ENGINE_PIN}))

if __name__=='__main__':main()
