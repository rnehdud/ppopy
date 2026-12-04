"""Small completion-only MLX QLoRA experiment on authored synthetic cases."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import time

from skin_engine.kb_preview.app_bridge import canonical, digest
from tools.slm_explanation_experiment import ROOT, PROMPTS, write


def prepare(prompt):
    from skin_engine.kb_preview.local_qwen import DEFAULT_MODEL
    from transformers import AutoTokenizer
    tokenizer=AutoTokenizer.from_pretrained(str(DEFAULT_MODEL),local_files_only=True,trust_remote_code=False)
    rows=json.loads((ROOT/'data/train-v2.json').read_text())
    other=[]
    for split in ('development','selection','locked'):
        # Inspect family identifiers only. Never use locked targets for training.
        other.extend(c['family_id'] for c in json.loads((ROOT/'data'/f'{split}.json').read_text()))
    assert not set(other)&{c['family_id'] for c in rows}
    output=[];audit=[]
    for c in rows:
        target={'items':[{'slot':u['slot'],'text':u['reference_template'] if u['extra_explanation']=='USEFUL' else None} for u in c['criteria']]}
        msgs=[{'role':'system','content':PROMPTS[prompt]},{'role':'user','content':canonical(c['packet'])}]
        prefix=tokenizer.apply_chat_template(msgs,tokenize=True,add_generation_prompt=True,return_dict=False)
        completion=tokenizer.encode(canonical(target),add_special_tokens=False)+[tokenizer.eos_token_id]
        tokens=prefix+completion
        assert len(tokens)<=4096 and len(completion)>1
        assert tokenizer.decode(tokens[len(prefix):-1])==canonical(target)
        full_template=tokenizer.apply_chat_template(msgs+[{'role':'assistant','content':canonical(target)}],tokenize=True,return_dict=False)
        output.append({'id':c['id'],'family_id':c['family_id'],'tokens':tokens,'offset':len(prefix),'target':target})
        audit.append({'id':c['id'],'tokens':len(tokens),'prompt_tokens_masked':len(prefix)-1,
            'target_tokens_with_loss':len(completion),'prompt_loss_tokens':0,'final_assistant_only':True,
            'official_full_template_equals_explicit_inference_prefix':full_template==tokens,
            'prefix_tail':tokenizer.decode(prefix[-12:]),'completion_text':canonical(target),
            'review_status':'AI_SCOPE_REVIEWED_DEVELOPMENT','human_review':'pending'})
    dest=ROOT/'training-data';dest.mkdir(exist_ok=False)
    write(dest/'tokens.json',output)
    write(dest/'mask-audit.json',{'prompt':prompt,'system_sha256':hashlib.sha256(PROMPTS[prompt].encode()).hexdigest(),
        'template_sha256':hashlib.sha256(tokenizer.chat_template.encode()).hexdigest(),
        'method':'Exact inference chat prefix + canonical final JSON + EOS; target positions >= prefix length. No input-copy loss.',
        'case_count':len(rows),'family_count':len({c['family_id'] for c in rows}),
        'source_sha256':digest(rows),'rows':audit,'split_disjoint':True,'truncated':0})
    print('Prepared',len(output),'examples, prompt loss tokens=0')


def train(args):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from mlx_lm.tuner.utils import linear_to_lora_layers
    from skin_engine.kb_preview.local_qwen import LocalQwenTransport
    from skin_engine.kb_preview.qwen_budget import ResourceMonitor
    if args.name not in ('smoke','full-1','full-2'):
        raise ValueError('One smoke and at most two full runs in this round')
    if args.name=='full-2' and not (ROOT/'training/full-2-decision.json').exists():
        raise ValueError('Record validation-based correction before second run')
    data=json.loads((ROOT/'training-data/tokens.json').read_text())
    if args.name=='smoke':data=data[:8]
    if args.steps>len(data)*4 or args.steps<=0:raise ValueError('Bounded small run only')
    dest=Path('build/slm-first-training-20261130')/args.name;dest.mkdir(parents=True,exist_ok=False)
    evidence=ROOT/'training'/args.name;evidence.mkdir(parents=True,exist_ok=False)
    monitor=ResourceMonitor();resources=monitor.sample()
    base=LocalQwenTransport(max_calls=1);model=base.model
    mx.random.seed(20261130)
    model.freeze();cfg={'rank':8,'scale':16.0,'dropout':0.0,'keys':['self_attn.q_proj','self_attn.v_proj']}
    linear_to_lora_layers(model,4,cfg)
    if args.initial:
        weights=mx.load(str(args.initial/'adapters.safetensors'))
        expected=dict(tree_flatten(model.trainable_parameters()))
        if set(expected)!=set(weights) or any(expected[k].shape!=w.shape for k,w in weights.items()):
            raise ValueError('Cannot resume incompatible adapter')
        model.load_weights(list(weights.items()),strict=False)
    initial={k:mx.array(w) for k,w in tree_flatten(model.trainable_parameters())};mx.eval(initial)
    assert initial and all(k.endswith(('lora_a','lora_b')) for k in initial)
    model.train();mx.random.seed(20261130);rng=random.Random(20261130);rng.shuffle(data)
    def loss(m,tokens,offset):
        logits=m(tokens[:,:-1]);target=tokens[:,1:];positions=mx.arange(1,tokens.shape[1])
        mask=positions>=offset
        return (nn.losses.cross_entropy(logits,target).astype(mx.float32)*mask).sum()/mask.sum()
    grad=nn.value_and_grad(model,loss);optimizer=optim.Adam(learning_rate=args.lr)
    write(evidence/'manifest.json',{'name':args.name,'steps':args.steps,'lr':args.lr,'batch':1,'gradient_accumulation':1,
        'layers':4,'lora':cfg,'base':base.model_identity,'initial_adapter':str(args.initial) if args.initial else None,
        'optimizer':'fresh Adam','data_sha256':digest(data),'seed':20261130,'base_frozen':True,'merge':False,
        'max_seconds':7200,'resource_before':resources,'checkpoint_selection':'generation quality on selection split, not training loss',
        'loss_scope':'final assistant completion only','training_review':'AI provisional; not human labels'})
    start=time.monotonic();mx.reset_peak_memory();losses=[];checkpoints=[]
    # A short run has at most one intermediate checkpoint plus final.
    save_steps={args.steps} if args.name=='smoke' else {max(1,args.steps//2),args.steps}
    for step in range(1,args.steps+1):
        if time.monotonic()-start>7200:raise TimeoutError('Training budget exhausted; checkpoints retained')
        rs=monitor.sample();r=data[(step-1)%len(data)];x=mx.array([r['tokens']])
        value,grads=grad(model,x,r['offset']);mx.eval(value,grads)
        norm=mx.sqrt(sum(mx.sum(g.astype(mx.float32)**2) for _,g in tree_flatten(grads)));mx.eval(norm)
        if not bool(mx.isfinite(value).item()) or not bool(mx.isfinite(norm).item()):raise RuntimeError('Non-finite training update')
        optimizer.update(model,grads);mx.eval(model.parameters(),optimizer.state)
        record={'step':step,'id':r['id'],'loss':float(value.item()),'gradient_norm':float(norm.item()),
                'elapsed_seconds':time.monotonic()-start,'peak_mlx_bytes':mx.get_peak_memory(),'resources':rs}
        losses.append(record['loss'])
        with (evidence/'loss.jsonl').open('a') as f:f.write(canonical(record)+'\n')
        if step%4==0 or step==args.steps:print(args.name,step,'loss',round(record['loss'],4),'seconds',round(record['elapsed_seconds'],1),flush=True)
        if step in save_steps:
            cp=dest/str(step);cp.mkdir()
            weights=dict(tree_flatten(model.trainable_parameters()))
            mx.save_safetensors(str(cp/'adapters.safetensors'),weights)
            write(cp/'adapter_config.json',{'fine_tune_type':'lora','num_layers':4,'lora_parameters':cfg})
            checkpoints.append({'step':step,'path':str(cp),'sha256':hashlib.sha256((cp/'adapters.safetensors').read_bytes()).hexdigest()})
        mx.clear_cache()
    weights=dict(tree_flatten(model.trainable_parameters()))
    delta=float(sum(mx.sum(mx.abs(weights[k]-v)) for k,v in initial.items()).item())
    assert delta>0
    write(evidence/'summary.json',{'steps':args.steps,'seconds':time.monotonic()-start,'first_loss':losses[0],'last_loss':losses[-1],
        'adapter_l1_delta':delta,'trainable_parameters':sum(w.size for w in weights.values()),
        'peak_mlx_bytes':mx.get_peak_memory(),'checkpoints':checkpoints,'data_exposures':{r['id']:sum(data[(i-1)%len(data)]['id']==r['id'] for i in range(1,args.steps+1)) for r in data},
        'generalization_claim':False,'reload_status':'pending'})


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['prepare','train']);p.add_argument('--prompt',choices=PROMPTS,default='examples')
    p.add_argument('--name');p.add_argument('--steps',type=int,default=8);p.add_argument('--lr',type=float,default=1e-4);p.add_argument('--initial',type=Path)
    a=p.parse_args()
    if a.command=='prepare':prepare(a.prompt)
    else:train(a)


if __name__=='__main__':main()
