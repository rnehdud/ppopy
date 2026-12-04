"""Frozen synthetic source-event splits. Gold interpretation is authored, not model output.
Successor selection allows partial guidance and same-use relevant questions, not re-asking.
"""
from copy import deepcopy
from pathlib import Path
import json,hashlib
from .app_bridge import AppBridge,canonical,digest
from .app_audit import IDS
from . import dialogue as D
ROOT=Path('docs/launch_evidence/ledger/P3-A05-qwen-dialogue-correction-20261106')
BUILD=Path('build/qwen-dialogue-correction-20261106')
LIMITS=dict(window_seconds=28800,training_seconds=3600,generations=200,updates=128,configurations=1,checkpoints=2,output_bytes=2*1024**3,min_free_bytes=15*1024**3,mlx_bytes=14*1024**3,final_reserve=60)

def source_event(bridge,kind,variant):
 d=bridge.confirm(bridge.draft([{'product_id':i} for i in IDS]));d=bridge.edit(d,{'context.discomfort':'none','context.concern':'dryness','context.goal':'comfort'})
 session='morning' if variant%2==0 else 'evening';uid='r2~'+session;field='skin.dryness';previous=None
 # Distinct synthetic source events. Phrasing/KB templates are shared, not unseen-domain evaluation.
 scenarios=[
 ('dryness',['계속 건조해요.','당김이 남아요.','좀 건조함이 남아요.'],{'operation':'answer','value':'persistent'}),
 ('no_discomfort',['없어요.','괜찮아요.','안 건조해요.'],{'operation':'answer','value':'none'}),
 ('unknown',['모르겠어요.','잘 몰라요.','기억이 안 나요.'],{'operation':'answer','value':'unknown'}),
 ('refusal',['그건 답하지 않을게요.','건너뛸게요.','말하고 싶지 않아요.'],{'operation':'answer','value':'skipped'}),
 ('correct_value',['아니, 괜찮아요.','아까 잘못 말했어요. 없어요.','정정할게요. 안 건조해요.'],{'operation':'answer','value':'none'}),
 ('correct_session',['아침 말고 저녁 이야기였어요.']*3,{'operation':'move_previous','value':'evening'}),
 ('body',['얼굴이 아니라 팔에만 써요.']*3,{'operation':'site','value':'body'}),
 ('alone',['이것만 써요.','이거만요.','이것만요.'],{'operation':'answer','value':'single'}),
 ('alternating',['둘을 번갈아 써요.','두 개를 번갈아 사용해요.','번갈아 써요.'],{'operation':'alternating','value':'unspecified'}),
 ('rinse',['거품 내고 바로 씻어요.','곧바로 헹궈요.','바로 씻어내요.'],{'operation':'qualitative','value':'immediate_rinse'}),
 ('unknown_seconds',['정확히 몇 초인지는 모르겠어요.','몇 초인지는 몰라요.','시간은 기억이 안 나요.'],{'operation':'answer','value':'unknown'}),
 ('hot_water',['뜨거운 물로요.','뜨겁게 해요.','물이 뜨거워요.'],{'operation':'answer','value':'hot'})]
 name,phrases,gold=scenarios[kind];text=phrases[variant]
 if name in ('alone','alternating'):
  path='uses.'+uid+'.mode';q={'path':path,'text':'이 제품을 다른 제품과 어떻게 쓰나요?','options':['single','sequential','palm_mix','container_mix','unknown','skipped'],'card_ids':['B-G04']}
 elif name in ('rinse','unknown_seconds','hot_water'):
  uid='r1~'+session;field='method.water_temperature';path='observations.'+uid+'.'+field
  label,opts=bridge.app_policy['fields'][field];q={'path':path,'text':label,'options':list(opts)+['unknown','skipped'],'labels':opts,'card_ids':['B-C01']}
  if name in ('rinse','unknown_seconds'):
   # Explicit optional detail conversation; no numerical duration is inferred or inserted.
   path='uses.'+uid+'.action';q={'path':path,'text':'세안제를 사용한 뒤 어떻게 마무리하나요?','options':['spread','wipe','rinse','unknown','skipped'],'card_ids':['B-C06']}
 else:
  if name=='correct_session':session='morning';uid='r2~morning'
  path='observations.'+uid+'.'+field;label,opts=bridge.app_policy['fields'][field];q={'path':path,'text':label,'options':list(opts)+['unknown','skipped'],'labels':opts,'card_ids':['B-M02']}
 q['scope']={'product_id':next(r['product_id'] for r in d['rows'] if r['id']==uid.split('~')[0]),'session':session,'site':'face'}
 if name in ('correct_value','correct_session'):
  d=bridge.edit(d,{path:'persistent'});previous={'target':path,'applied_value':'persistent','question':deepcopy(q)}
 assert set(q['card_ids']) <= (set(bridge.engine.legacy.cards)|set(bridge.engine.rulemap)), 'Dangling question KB reference'
 packet=D.interpret_packet(q,text,previous)
 # Test lexical proof against independent authored target; never replace target with parser output.
 assert D.supported(packet)==gold,(name,text,D.supported(packet),gold)
 changed,turn=D.apply(bridge,d,q,text,gold,previous);r=D.prepare_result(bridge,changed);selection=D.select_packet(r,turn)
 same_use=[a['id'] for a in selection['actions'] if a['kind']=='ask' and uid in a['target'] and a['target']!=path]
 allowed=['present']+same_use
 if name in ('unknown','refusal','unknown_seconds'):allowed=['present']
 if name=='correct_session':allowed=['present']+[a['id'] for a in selection['actions'] if a['kind']=='ask' and 'r2~evening' in a['target'] and a['target']!=turn['target']]
 target={'action':allowed[1] if len(allowed)>1 else allowed[0]}
 group=f'source-{kind:02d}';case=f'{group}-variant-{variant}'
 evidence={'spec':'followup sections 2-6; explicit reply scoped to displayed question; partial guidance allowed','kb_ids':q['card_ids'],'unconfirmed':'seconds, period, other uses, undisclosed formulation remain unknown','synthetic':True}
 return {'group':group,'kind':name,'input':d,'question':q,'previous':previous,'text':text,'after':changed,'turn':turn,'after_kb':[{'card':x['card_id'],'status':x['comparison_status'],'scope':x['scope']} for x in r['results']],'basis':evidence,'rows':[{'id':case+'-interpret','group':group,'kind':name,'seed':variant+41,'packet':packet,'target':gold,'allowed':[gold],'basis':evidence},{'id':case+'-select','group':group,'kind':name,'seed':variant+41,'packet':selection,'target':target,'allowed':[{'action':a} for a in allowed],'basis':evidence}]}

def create():
 (ROOT/'data').mkdir(parents=True,exist_ok=True);BUILD.mkdir(parents=True,exist_ok=True)
 if (ROOT/'data/manifest.json').exists():raise ValueError('Frozen data exists; do not regenerate')
 b=AppBridge();splits={k:[] for k in ('train','validation','holdout')};events={k:[] for k in splits}
 for kind in range(12):
  for variant in range(3):
   split='holdout' if kind in (5,11) else 'validation' if kind in (4,10) else 'train'
   e=source_event(b,kind,variant);splits[split]+=e['rows'];events[split].append({k:v for k,v in e.items() if k!='rows'})
 manifest={'version':'natural-dialogue-v3-1','old_evaluations_usage':'regression_only_not_new_holdout','split_unit':'source_event; all turns/corrections/permutations stay with event','limitation':'synthetic hand-authored situations; shared task/phrasing/KB templates across events; not independent people or clinical accuracy','splits':{}}
 for split,rows in splits.items():
  raw=json.dumps(rows,ensure_ascii=False,indent=2)+'\n';(ROOT/'data'/f'{split}.json').write_text(raw)
  (ROOT/'data'/f'{split}-events.json').write_text(json.dumps(events[split],ensure_ascii=False,indent=2)+'\n')
  manifest['splits'][split]={'rows':len(rows),'source_events':len({e['group'] for e in events[split]}),'variant_trajectories':len(events[split]),'sha256':hashlib.sha256(raw.encode()).hexdigest(),'groups':sorted({e['group'] for e in events[split]})}
 assert not set(manifest['splits']['train']['groups'])&set(manifest['splits']['holdout']['groups'])
 (ROOT/'data/manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n');return manifest
if __name__=='__main__':print(canonical(create()))
