"""Measure the 24 frozen examples with native Qwen3.5-9B template on CPU."""
import os
os.environ.update(USE_TF='0',USE_FLAX='0',TOKENIZERS_PARALLELISM='false')
import hashlib
import json
import math
from pathlib import Path
import statistics
from transformers import AutoTokenizer

COS=Path(__file__).resolve().parents[1]
OUT=COS/'data/qlora/v3/user_context_pilot_24_20261201'
path=OUT/'pilot_24.jsonl'
rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
tokenizer=AutoTokenizer.from_pretrained('Qwen/Qwen3.5-9B',revision='c202236235762e1c871ad0ccb60c8ee5ba337b9a',local_files_only=True)
measured=[];mask_example=None
for row in rows:
    messages=row['messages']
    prompt_text=tokenizer.apply_chat_template(messages[:-1],tokenize=False,add_generation_prompt=True,enable_thinking=False)
    full_text=tokenizer.apply_chat_template(messages,tokenize=False,add_generation_prompt=False,enable_thinking=False)
    prompt=tokenizer(prompt_text,add_special_tokens=False)['input_ids']
    full=tokenizer(full_text,add_special_tokens=False)['input_ids']
    assert full_text.startswith(prompt_text) and full[:len(prompt)]==prompt
    labels=[-100]*len(prompt)+full[len(prompt):]
    assert all(v==-100 for v in labels[:len(prompt)])
    assert tokenizer.decode(full[len(prompt):],skip_special_tokens=True).strip()==messages[-1]['content'].strip()
    measured.append(dict(id=row['id'],split=row['split'],prompt_tokens=len(prompt),assistant_tokens=len(full)-len(prompt),total_tokens=len(full)))
    if mask_example is None or len(full)>mask_example['total_tokens']:
        mask_example={'id':row['id'],'total_tokens':len(full),'prompt_tokens':len(prompt),
            'input_ids':full,'labels':labels,'decoded_loss_target':tokenizer.decode(full[len(prompt):],skip_special_tokens=False)}
lengths=sorted(r['total_tokens'] for r in measured)
report={'passed':True,'scope':'native tokenizer/masking check only; no forward/backward/training',
    'rows':24,'model':'Qwen/Qwen3.5-9B','revision':'c202236235762e1c871ad0ccb60c8ee5ba337b9a',
    'thinking_enabled':False,'assistant_only_mask_rows':24,'truncation_performed':False,
    'total_tokens':{'min':min(lengths),'median':statistics.median(lengths),'p95_nearest_rank':lengths[math.ceil(.95*len(lengths))-1],'max':max(lengths)},
    'over_2048':sum(x>2048 for x in lengths),'over_4096':sum(x>4096 for x in lengths),'over_8192':sum(x>8192 for x in lengths),
    'rows_detail':measured,'pilot_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
    'chat_template_sha256':hashlib.sha256(tokenizer.chat_template.encode()).hexdigest(),
    'human_review':'unreviewed','critic_status':'unreviewed'}
(OUT/'validation/token_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
(OUT/'validation/mask_example.json').write_text(json.dumps(mask_example,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
print(json.dumps({k:v for k,v in report.items() if k!='rows_detail'},ensure_ascii=False,indent=2))
