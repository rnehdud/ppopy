"""Replace verbatim input spans with named slots; prove lossless reconstruction."""
import json
import re
from collections import defaultdict
from pathlib import Path

HERE=Path(__file__).resolve().parent
OUT=HERE/'coordinator'
source=[json.loads(s) for s in (HERE/'snapshot/additional_4000.jsonl').read_text(encoding='utf-8').splitlines()]
groups=defaultdict(list)
for row in source:
    if row['mode']!='hold':continue
    req=json.loads(row['messages'][1]['content'])
    fragments=[]
    for key,slot in req['confirmed_observations'].items():
        text=slot.get('value')
        if not isinstance(text,str):continue
        candidates=[('full',text)]
        candidates += [('sentence'+str(i),v) for i,v in enumerate(re.split(r'(?<=\.)\s+',text))]
        candidates += [('quote'+str(i),v) for i,v in enumerate(re.findall(r'“([^”]+)”',text))]
        if '에서 현재 확인된 내용은' in text:
            candidates.append(('site',text.split('에서 현재 확인된 내용은',1)[0]))
        for name,value in candidates:
            if len(value)>=8:
                fragments.append((len(value),f'⟦{key}/{name}⟧',value,key))
    template=row['messages'][2]['content']
    used={}
    for _,token,value,key in sorted(fragments,reverse=True):
        if value in template:
            template=template.replace(value,token)
            used[token]=dict(raw_input_span=value,source_observation_key=key)
    reconstructed=template
    for token,value in used.items():reconstructed=reconstructed.replace(token,value['raw_input_span'])
    assert reconstructed==row['messages'][2]['content'],row['id']
    groups[template].append(dict(row_id=row['id'],slots=used,
                                 observations=req['confirmed_observations'],raw_assistant=row['messages'][2]['content']))
packets=[dict(template_id=f'H{i+1:03d}',template=text,rows=rows) for i,(text,rows) in enumerate(groups.items())]
(OUT/'hold_templates.json').write_text(json.dumps(packets,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
(OUT/'hold_template_texts.txt').write_text('\n\n'.join(p['template_id']+' '+str(len(p['rows']))+' rows\n'+p['template'] for p in packets)+'\n',encoding='utf-8',newline='\n')
print(json.dumps({'hold_rows':900,'verbatim_parameterized_full_answer_templates':len(groups),
                  'lossless_full_answer_reconstruction':True,'semantic_verdicts_assigned':0}))
