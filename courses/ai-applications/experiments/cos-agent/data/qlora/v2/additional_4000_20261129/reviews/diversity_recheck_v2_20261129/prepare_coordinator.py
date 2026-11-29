"""Lossless packets for the coordinator's 100 storage + 900 HOLD rows."""
import hashlib
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE/'coordinator'
OUT.mkdir(exist_ok=True)
all_rows = [json.loads(s) for s in (HERE/'snapshot/additional_4000.jsonl').read_text(encoding='utf-8').splitlines()]
chosen = [r for r in all_rows if r['mode']=='hold' or int(r['id'].rsplit('-',1)[1])>=4781]
assert len(chosen)==1000
dictionary = {}


def bind(kind, value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'))
    key = kind+'-'+hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:12]
    if key in dictionary:
        assert dictionary[key]['value']==value
        dictionary[key]['row_ids'].append(current)
    else:
        dictionary[key] = dict(kind=kind,value=value,row_ids=[current])
    return key


mapped=[]
for row in chosen:
    current=row['id']
    req=json.loads(row['messages'][1]['content'])
    obs={key:bind('observation', value) for key,value in req['confirmed_observations'].items()}
    paragraphs=row['messages'][2]['content'].split('\n\n')
    para_ids=[bind('paragraph', p) for p in paragraphs]
    assert '\n\n'.join(dictionary[p]['value'] for p in para_ids)==row['messages'][2]['content']
    assert {k:dictionary[v]['value'] for k,v in obs.items()}==req['confirmed_observations']
    mapped.append(dict(row_id=current,split=row['split'],family=row['scenario_family_id'],mode=row['mode'],
                       observations=obs,products=req['product_evidence'],paragraphs=para_ids,
                       allowed_refs=req['allowed_evidence_refs'],distractor_refs=req['distractor_refs']))
for name,data in (('dictionary.json',dictionary),('row_mapping.json',mapped)):
    (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
for kind in ('observation','paragraph'):
    texts=[dict(unit_id=k,**v) for k,v in dictionary.items() if v['kind']==kind]
    (OUT/(kind+'_units.jsonl')).write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in texts),encoding='utf-8',newline='\n')
summary=dict(rows=1000,modes=dict(Counter(r['mode'] for r in chosen)),
             unique_units=dict(Counter(v['kind'] for v in dictionary.values())),
             full_row_manual_verdicts=0,lossless_input_and_answer_reconstruction=True)
(OUT/'preparation.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8',newline='\n')
print(json.dumps(summary))
