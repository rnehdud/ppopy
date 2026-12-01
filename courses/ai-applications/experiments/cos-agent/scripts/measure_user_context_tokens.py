"""CPU-only native Qwen tokenizer/actual label-mask inspection, no model load."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics


def measure(path,tokenizer,out):
    rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    details=[];examples=[]
    for row in rows:
        prompt_text=tokenizer.apply_chat_template(row['messages'][:2],tokenize=False,add_generation_prompt=True,enable_thinking=False)
        full_text=tokenizer.apply_chat_template(row['messages'],tokenize=False,add_generation_prompt=False,enable_thinking=False)
        prompt=tokenizer(prompt_text,add_special_tokens=False)['input_ids']
        full=tokenizer(full_text,add_special_tokens=False)['input_ids']
        assert full[:len(prompt)]==prompt, 'Native generation prefix mismatch: '+row['id']
        labels=[-100]*len(prompt)+full[len(prompt):]
        assert all(v==-100 for v in labels[:len(prompt)]) and all(v!=-100 for v in labels[len(prompt):])
        assert tokenizer.decode(full[len(prompt):],skip_special_tokens=True).strip()==row['messages'][2]['content'].strip()
        user=json.loads(row['messages'][1]['content']);ctx=user['user_context']
        details.append(dict(id=row['id'],split=row['split'],prompt_tokens=len(prompt),assistant_tokens=len(full)-len(prompt),
            total_tokens=len(full),history_events=len(ctx['relevant_history']),
            input_utf8_bytes=len(row['messages'][1]['content'].encode()),content_sha256=hashlib.sha256(
                json.dumps(row['messages'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()))
        examples.append(dict(id=row['id'],labels=labels,input_ids=full,prompt_tokens=len(prompt),
            assistant_target_text=tokenizer.decode(full[len(prompt):],skip_special_tokens=False)))
    def stats(key):
        a=sorted(r[key] for r in details)
        return dict(min=min(a),median=statistics.median(a),p95_nearest_rank=a[math.ceil(.95*len(a))-1],max=max(a))
    report=dict(passed=True,scope='CPU tokenizer/actual labels only; no forward/backward/VRAM/quality test',
        model='Qwen/Qwen3.5-9B',revision='c202236235762e1c871ad0ccb60c8ee5ba337b9a',
        rows=len(rows),input_file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),thinking_enabled=False,
        truncation_performed=False,assistant_only_mask_rows=len(rows),prompt_tokens=stats('prompt_tokens'),
        total_tokens=stats('total_tokens'),history_events=stats('history_events'),
        over_sequence_lengths={str(n):sum(r['total_tokens']>n for r in details) for n in [2048,2560,3072,4096,6144,8192]},
        over_8192_with_1024_output_reserve=sum(r['prompt_tokens']+1024>8192 for r in details),rows_detail=details)
    out.mkdir(parents=True,exist_ok=True)
    (out/'token_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    largest=max(examples,key=lambda r:len(r['input_ids']))
    (out/'mask_example.json').write_text(json.dumps(largest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    print(json.dumps({k:v for k,v in report.items() if k!='rows_detail'},ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--tokenizer-path',required=True);args=p.parse_args()
    from transformers import AutoTokenizer
    tokenizer=AutoTokenizer.from_pretrained(args.tokenizer_path,local_files_only=True)
    measure(args.input,tokenizer,args.output)
