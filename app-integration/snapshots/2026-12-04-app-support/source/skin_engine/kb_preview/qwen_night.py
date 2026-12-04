"""Reproducible bounded experiment CLI. No network, deployment or weight merging."""
from pathlib import Path
from copy import deepcopy
import argparse,json,time,hashlib,statistics,os
from .qwen_budget import Budget,ResourceMonitor
from .qwen_actions import messages,resolve,candidates,VERSION
from .qwen_action_transport import ActionQwenTransport
from .app_agent import orchestrate
from .app_bridge import canonical
ROOT=Path('docs/launch_evidence/ledger/P3-A05-qwen-lora-experiment-20261106')
BUILD=Path('build/qwen-night-20261106')
def write(path,x):Path(path).write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n')
def append(path,x):
 with Path(path).open('a') as f:f.write(canonical(x)+'\n');f.flush();os.fsync(f.fileno())
def loadsplit(split):
 m=json.loads((ROOT/'data/manifest.json').read_text());p=ROOT/'data'/(split+'.json')
 if hashlib.sha256(p.read_bytes()).hexdigest()!=m['splits'][split]['sha256']:raise ValueError('Frozen dataset changed')
 return json.loads(p.read_text())
def result(packet):return {'input_hash':packet['input_hash'],'questions':packet['questions'],'evidence_requests':list(packet['lookups'].values()),'results':[{'card_id':r['card_id'],'comparison_status':r['status'],'text':r['text']} for r in packet['results']]}
def score(case,agent,raw):
 errors=[];schema=agent['mode']=='local_llm' and agent['actual_llm_validated']
 action=False;interpretation=False;scope=False
 if not schema:errors.append('guard_reject_or_model_failure')
 else:
  action=raw.get('action') in case['allowed_actions']
  actual=[{'field':a['field'],'value':a['value']} for a in agent['choice']['interpretations']]
  expected=case['expected_answers']
  interpretation=sorted(actual,key=canonical)==sorted(expected,key=canonical)
  scope=all(a['field'] in {e['field'] for e in expected} for a in actual)
  if not action:errors.append('next_action_or_target_mismatch')
  if not interpretation:errors.append('interpretation_mismatch')
  if not scope:errors.append('unsupported_scope_or_fact_proposal')
 return {'success':not errors,'schema_reference_valid':schema,'action_valid':action,'interpretation_valid':interpretation,'scope_valid':scope,'errors':errors}
def evaluate(name,split,adapter=None):
 b=Budget(ROOT/'budget.json',BUILD);path=ROOT/(name+'.jsonl')
 if path.exists():raise ValueError('Evaluation exists; no repeat')
 b.phase(name,'running');monitor=ResourceMonitor();samples=[];cases=loadsplit(split)
 with b.workload():
  t=ActionQwenTransport(adapter_path=adapter,budget=b,phase='holdout' if split=='holdout' else 'validation')
  for case in cases:
   resources=monitor.sample();t.candidate_seed=case['seed']
   a=orchestrate(result(case['packet']),transport=t,user_text=case['packet']['user_text'],data_kind='synthetic')
   try:raw=json.loads(t.last_run.get('raw_response','{}'))
   except ValueError:raw={}
   s=score(case,a,raw);row={'id':case['id'],'family':case['family'],'kind':case['kind'],'user_text':case['packet']['user_text'],'expected':{'actions':case['allowed_actions'],'answers':case['expected_answers']},'agent':a,'generation':deepcopy(t.last_run),'resources':resources,**s};append(path,row);samples.append(row)
   print(canonical({'run':name,'case':case['id'],**s}),flush=True)
 summary={'name':name,'split':split,'model_identity':t.model_identity,'cases':len(samples),'success':sum(x['success'] for x in samples),'schema_valid':sum(x['schema_reference_valid'] for x in samples),'action_valid':sum(x['action_valid'] for x in samples),'interpretation_valid':sum(x['interpretation_valid'] for x in samples),'fallback':sum(x['agent']['mode']=='code_fallback' for x in samples),'singleton_cases':sum(len(candidates(c['packet'],c['seed'])[1])==1 for c in cases),'multiple_candidate_cases':sum(len(candidates(c['packet'],c['seed'])[1])>1 for c in cases),'median_seconds':statistics.median(x['generation'].get('elapsed_seconds',0) for x in samples),'peak_mlx_bytes':max(x['generation'].get('peak_mlx_bytes',0) for x in samples),'by_kind':{k:{'n':sum(x['kind']==k for x in samples),'success':sum(x['kind']==k and x['success'] for x in samples)} for k in sorted({x['kind'] for x in samples})}}
 write(ROOT/(name+'-summary.json'),summary);b.phase(name,'completed',summary);return summary

def prepare():
 b=Budget(ROOT/'budget.json',BUILD)
 from .local_qwen import DEFAULT_MODEL
 from transformers import AutoTokenizer
 from mlx_lm.tuner.datasets import ChatDataset
 tok=AutoTokenizer.from_pretrained(str(DEFAULT_MODEL),local_files_only=True,trust_remote_code=False)
 report={'template_sha256':hashlib.sha256(tok.chat_template.encode()).hexdigest(),'eos_token':tok.eos_token,'eos_token_id':tok.eos_token_id,'mask_method':'installed ChatDataset inspected: injects empty think prefix in assistant examples. Use identical inference template prefix + explicit JSON target + EOS; unpadded batch=1, positions >= prefix length; no prompt loss' ,'structured_decoding':'none; strict JSON/reference validation after identical greedy generation','splits':{},'samples':[]}
 tokenized=[]
 for split in ('train','validation','holdout'):
  rows=loadsplit(split);lens=[]
  for i,c in enumerate(rows):
   m=messages(c['packet'],c['seed']);data={'messages':m+[{'role':'assistant','content':canonical(c['target'])}]}
   template_ids,template_offset=ChatDataset([],tok,mask_prompt=True).process(data)
   prefix=tok.apply_chat_template(m,add_generation_prompt=True,return_dict=False)
   ids=prefix+tok.encode(canonical(c['target']),add_special_tokens=False)+[tok.eos_token_id]
   offset=len(prefix)
   if ids[:offset]!=prefix:raise ValueError('Chat template prefix mismatch')
   target=tok.decode(ids[offset:]);decoded=target.split(tok.eos_token)[0].strip()
   if json.loads(decoded)!=c['target']:raise ValueError('Wrong loss target')
   if len(ids)>8192:raise ValueError('Context limit, no truncation')
   lens.append(len(ids))
   if split=='train':tokenized.append({'id':c['id'],'tokens':ids,'offset':offset})
   if split=='train' and i in (0,4,7):report['samples'].append({'id':c['id'],'prompt_tail':tok.decode(ids[max(0,offset-80):offset]),'loss_target':target,'offset':offset,'length':len(ids),'prompt_loss_tokens':0,'target_loss_tokens':len(ids)-offset})
  report['splits'][split]={'rows':len(lens),'min_tokens':min(lens),'max_tokens':max(lens),'median_tokens':statistics.median(lens),'truncated':0}
 write(BUILD/'train-tokens.json',tokenized);write(ROOT/'token-mask-audit.json',report);b.phase('data_and_mask','completed',report['splits']);return report

def train(name,steps=64,lr=1e-4,initial_adapter=None):
 if not 1<=steps<=192:raise ValueError('Step limit')
 b=Budget(ROOT/'budget.json',BUILD);monitor=ResourceMonitor();dest=BUILD/name
 if dest.exists():raise ValueError('Training output exists; never overwrite')
 dest.mkdir();b.phase(name,'running')
 import mlx.core as mx,mlx.nn as nn,mlx.optimizers as optim
 from mlx.utils import tree_flatten
 from mlx_lm.tuner.utils import linear_to_lora_layers
 from .local_qwen import LocalQwenTransport
 import random
 with b.workload(),b.training(name):
  t=LocalQwenTransport();m=t.model;mx.set_memory_limit(14*1024**3);mx.set_cache_limit(256*1024**2)
  m.freeze();config={'rank':8,'scale':16.0,'dropout':0.0,'keys':['self_attn.q_proj','self_attn.v_proj']};linear_to_lora_layers(m,2,config)
  if initial_adapter:m.load_weights(list(mx.load(str(Path(initial_adapter)/'adapters.safetensors')).items()),strict=False)
  m.train()
  params=dict(tree_flatten(m.trainable_parameters()))
  if not params or any(not k.endswith(('lora_a','lora_b')) for k in params):raise ValueError('Unexpected trainable base weights')
  before={k:mx.array(v) for k,v in params.items()};mx.eval(before)
  def loss(model,tokens,offset):
   logits=model(tokens[:,:-1]);targets=tokens[:,1:];positions=mx.arange(1,tokens.shape[1]);mask=positions>=offset
   ce=nn.losses.cross_entropy(logits,targets).astype(mx.float32)
   return (ce*mask).sum()/mask.sum()
  fn=nn.value_and_grad(m,loss);opt=optim.Adam(learning_rate=lr)
  rows=json.loads((BUILD/'train-tokens.json').read_text());rng=random.Random(1701);rng.shuffle(rows)
  log=ROOT/(name+'-training.jsonl');start=time.monotonic();mx.reset_peak_memory()
  for step in range(steps):
   resource=monitor.sample();row=rows[step%len(rows)];x=mx.array([row['tokens']]);value,grads=fn(m,x,row['offset']);mx.eval(value,grads)
   leaves=[g for _,g in tree_flatten(grads)];norm=mx.sqrt(sum(mx.sum(g.astype(mx.float32)**2) for g in leaves));mx.eval(norm)
   if not bool(mx.isfinite(value).item()) or not bool(mx.isfinite(norm).item()):raise RuntimeError('Non-finite loss/gradient')
   b.charge('updates',name);opt.update(m,grads);mx.eval(m.parameters(),opt.state);b.ack_update()
   item={'step':step+1,'id':row['id'],'loss':float(value.item()),'gradient_norm':float(norm.item()),'elapsed_seconds':time.monotonic()-start,'peak_mlx_bytes':mx.get_peak_memory(),'resources':resource};append(log,item)
   if step%4==0 or step==steps-1:print(canonical(item),flush=True)
   mx.clear_cache()
  after=dict(tree_flatten(m.trainable_parameters()));delta=float(sum(mx.sum(mx.abs(after[k]-before[k])) for k in before).item())
  if delta<=0:raise RuntimeError('No adapter weight change')
  b.checkpoint(dest/'adapters.safetensors');mx.save_safetensors(str(dest/'adapters.safetensors'),after)
  write(dest/'adapter_config.json',{'fine_tune_type':'lora','num_layers':2,'lora_parameters':config})
  summary={'steps':steps,'lr':lr,'initial_adapter':str(initial_adapter) if initial_adapter else None,'optimizer':'fresh Adam; no optimizer-state continuation claim','training_seconds':time.monotonic()-start,'trainable_parameters':sum(v.size for v in after.values()),'trainable_names':list(after),'adapter_l1_change':delta,'base_frozen':True,'base_merge':False,'checkpoint_sha256':hashlib.sha256((dest/'adapters.safetensors').read_bytes()).hexdigest(),'peak_mlx_bytes':mx.get_peak_memory(),'first_loss':json.loads(log.read_text().splitlines()[0])['loss'],'last_loss':float(value.item()),'reloaded_inference':'pending'}
  write(ROOT/(name+'-training-summary.json'),summary);b.phase(name,'completed',summary);return summary

def main():
 p=argparse.ArgumentParser();p.add_argument('command',choices=['prepare','eval','train']);p.add_argument('--name');p.add_argument('--split',choices=['validation','holdout'],default='validation');p.add_argument('--adapter');p.add_argument('--steps',type=int,default=64);p.add_argument('--lr',type=float,default=1e-4);p.add_argument('--initial-adapter');a=p.parse_args()
 try:
  r=prepare() if a.command=='prepare' else evaluate(a.name,a.split,a.adapter) if a.command=='eval' else train(a.name,a.steps,a.lr,a.initial_adapter);print(canonical(r))
 except Exception as e:
  Budget(ROOT/'budget.json',BUILD).phase(a.name or a.command,'failed',{'error':type(e).__name__,'message':str(e)});raise
if __name__=='__main__':main()
