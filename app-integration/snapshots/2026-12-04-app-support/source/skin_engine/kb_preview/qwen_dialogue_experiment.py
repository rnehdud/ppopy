"""One bounded follow-up experiment. Old ledgers/weights remain immutable."""
import argparse,json,time,hashlib,statistics
from copy import deepcopy
from pathlib import Path
from .qwen_dialogue_data import ROOT,BUILD,LIMITS
from .qwen_budget import Budget as PersistentBudget,ResourceMonitor
from .qwen_dialogue_transport import DialogueQwenTransport
from .dialogue import messages,validate_selection,validate_interpretation
from .app_bridge import canonical,digest
from .qwen_night import write,append
class Budget(PersistentBudget):
 def __init__(self,path=ROOT/'budget.json',root=BUILD):super().__init__(path,root,LIMITS)
def harness():
 from . import qwen_night as old
 old.ROOT=ROOT;old.BUILD=BUILD;old.Budget=Budget;old.messages=messages
 return old

def prepare():
 h=harness();r=h.prepare()
 # Fixed before base model evaluation; no tuning selection on final evaluation.
 write(ROOT/'experiment-plan.json',{'base':'cached Qwen3-4B-Instruct-2507 MLX4bit','new_adapter':'lora-c','initial_adapter':None,'steps':96,'lr':0.0001,'seed':2306,'split_unit':'12 source situations, all variants/turns within split','holdout_inspection':'schema/token-mask only before locked training configuration','selection':'one candidate, no retry/config search','production_adoption':'not authorized','generation_limits':LIMITS,'prompt_sha256':hashlib.sha256(Path('skin_engine/kb_preview/dialogue.py').read_bytes()).hexdigest()})
 return r

def evaluate(name,split,adapter=None,permutation=False):
 h=harness();cases=h.loadsplit(split);path=ROOT/(name+'.jsonl')
 if path.exists():raise ValueError('Evaluation exists; no replay')
 if permutation:cases=cases[:6]
 b=Budget();rows=[];monitor=ResourceMonitor()
 with b.workload():
  t=DialogueQwenTransport(adapter_path=adapter,budget=b,phase='permutation' if permutation else 'holdout' if split=='holdout' else 'validation')
  for c in cases:
   t.candidate_seed=c['seed']+(881 if permutation else 0);resource=monitor.sample();raw=None;error=None;schema=False;guard=False
   try:
    raw=t.generate_choice(c['packet']);schema=isinstance(raw,dict) and set(raw)==set(c['target'])
    (validate_interpretation if c['packet']['phase']=='interpret' else validate_selection)(c['packet'],raw);guard=True
   except (ValueError,KeyError,TypeError,TimeoutError) as e:error=type(e).__name__
   exact=raw in c['allowed'];row={'id':c['id'],'group':c['group'],'kind':c['kind'],'phase':c['packet']['phase'],'schema':schema,'guard_valid':guard,'model_success':bool(exact and guard),'raw_semantic_match':exact,'code_fallback_required':not guard,'raw':raw,'expected':c['allowed'],'error':error,'generation':deepcopy(t.last_run),'resources':resource,'candidate_count':len(c['packet'].get('actions',[]))};append(path,row);rows.append(row)
   print(canonical({'id':c['id'],'success':row['model_success'],'guard':guard}),flush=True)
 summary={'n':len(rows),'model_success':sum(r['model_success'] for r in rows),'schema':sum(r['schema'] for r in rows),'guard_valid':sum(r['guard_valid'] for r in rows),'fallback':sum(r['code_fallback_required'] for r in rows),'by_phase':{p:{'n':sum(r['phase']==p for r in rows),'success':sum(r['phase']==p and r['model_success'] for r in rows)} for p in ('interpret','select')},'multiple_candidate_selection':sum(r['candidate_count']>1 for r in rows),'singleton_selection':sum(r['candidate_count']==1 for r in rows),'model_identity':t.model_identity,'median_seconds':statistics.median(r['generation'].get('elapsed_seconds',0) for r in rows)}
 write(ROOT/(name+'-summary.json'),summary);b.phase(name,'completed',summary);return summary

def train():
 b=Budget();plan=json.loads((ROOT/'experiment-plan.json').read_text())
 if not (ROOT/'base-validation-summary.json').exists():raise ValueError('Run actual corrected baseline first')
 import mlx.core as mx
 mx.random.seed(plan['seed'])
 h=harness();r=h.train('lora-c',plan['steps'],plan['lr'],None)
 rows=[json.loads(l) for l in (ROOT/'lora-c-training.jsonl').read_text().splitlines()];counts={}
 for row in rows:counts[row['id']]=counts.get(row['id'],0)+1
 write(ROOT/'training-exposure.json',{'seed':plan['seed'],'unique_rows':len(counts),'updates':len(rows),'counts':counts,'all_training_rows_exposed':len(counts)==48,'initial_adapter':None,'no_previous_B_initialization':True})
 return r

def main():
 p=argparse.ArgumentParser();p.add_argument('command',choices=['prepare','eval','train']);p.add_argument('--name');p.add_argument('--split',default='validation',choices=['validation','holdout']);p.add_argument('--adapter');p.add_argument('--permutation',action='store_true');a=p.parse_args()
 r=prepare() if a.command=='prepare' else train() if a.command=='train' else evaluate(a.name,a.split,a.adapter,a.permutation);print(canonical(r))
if __name__=='__main__':main()
