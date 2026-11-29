"""NLU 980턴 NF4 QLoRA. GPU DDP, 중간 저장·검증·ETA, 최대5 epoch예요."""
import contextlib,datetime,hashlib,json,math,os,random,time,shutil
from pathlib import Path
import numpy as np
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel as DDP
from core import encode,prepare_rows,load_model,choose_dtype,autocast,masked_loss,tensors,memory,write_json,read_jsonl,sha256
from nlu_metrics import score,aggregate

def emit(event,**kw):print(json.dumps({'event':event,**kw},ensure_ascii=False,allow_nan=False),flush=True)
def partition(rows,rank,world):return rows[rank::world]
def verify_input(bundle):
    m=json.loads((bundle/'bundle_manifest.json').read_text(encoding='utf-8'));assert m['format']=='ppopy-nlu-980-3epoch-v1'
    for rel,h in m['files'].items():
        p=(bundle/rel).resolve();assert p.is_relative_to(bundle.resolve()) and sha256(p)==h,rel
    full=read_jsonl(bundle/'data/full_nlu_980.jsonl');train=read_jsonl(bundle/'data/train.jsonl');val=read_jsonl(bundle/'data/val.jsonl')
    assert (len(full),len(train),len(val))==(980,882,98)
    assert train==[r for r in full if r['split']=='train'] and val==[r for r in full if r['split']=='val_internal']
    for k in ['id','scenario_family_id']:assert not {r[k] for r in train}&{r[k] for r in val}
    normalize=lambda r:''.join(json.loads(r['messages'][1]['content'])['source_text'].split())
    assert not {normalize(r) for r in train}&{normalize(r) for r in val}
    final={r['row_id']:r for r in read_jsonl(bundle/'data/final_critic.jsonl')};assert len(final)==980
    for r in full:
        d={k:r[k] for k in ['id','scenario_family_id','split','primary_bucket']}
        d.update(system=r['messages'][0]['content'],request=json.loads(r['messages'][1]['content']),expected=json.loads(r['messages'][2]['content']))
        h=hashlib.sha256(json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        assert final[r['id']]['content_sha256']==h and final[r['id']]['verdict']=='PASS'
        assert r['provenance']['source_origin']=='new_synthetic' and r['provenance']['human_review']=='approved'
        assert d['expected']['confirmed_by_user'] is False
    return train,val,m

class AssistantLoss(torch.nn.Module):
    def __init__(self,model,device):super().__init__();self.model=model;self.device=device
    def forward(self,item):return masked_loss(self.model,item,self.device)

class Progress:
    def __init__(self,out,train,val,epochs,world):
        self.out=out;self.world=world;self.start=time.time();self.phase='모델 준비';self.epoch=0;self.attempts=0
        self.train_goal=len(train)//world*epochs;self.train_done=0;self.train_seconds=0.
        self.loss_goal=epochs*(len(val)*2+len(train));self.loss_done=0;self.loss_seconds=0.
        self.raw_goal=epochs*(len(val)+14);self.raw_done=0;self.raw_seconds=0.
    def update(self,**extra):
        train_rate=self.train_done/self.train_seconds if self.train_seconds else None
        loss_rate=self.loss_done/self.loss_seconds if self.loss_seconds else self.world*2.
        inflight=min(extra.get('raw_batch_completed_local',0)*self.world,extra.get('raw_batch_total_global',0))
        raw_seconds=self.raw_seconds+extra.get('raw_batch_elapsed_s',0)
        raw_rate=(self.raw_done+inflight)/raw_seconds if raw_seconds else self.world/18.
        remaining=None if not train_rate else max(0,self.train_goal-self.train_done)/train_rate+max(0,self.loss_goal-self.loss_done)/loss_rate+max(0,self.raw_goal-self.raw_done-inflight)/max(raw_rate,1e-6)
        finish=None if remaining is None else datetime.datetime.fromtimestamp(time.time()+remaining,datetime.timezone(datetime.timedelta(hours=9))).isoformat()
        info=dict(phase=self.phase,epoch=self.epoch,max_epochs=5,optimizer_attempts=self.attempts,
          elapsed_s=time.time()-self.start,remaining_s_estimate=remaining,estimated_finish_kst=finish,
          eta_is_estimate=True,eta_raw_rate_provisional=self.raw_done==0,may_finish_earlier_with_early_stopping=False,
          timestamp_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),**extra)
        write_json(self.out/'live_progress.json',info);emit('PROGRESS',**info)

def evaluate(model,rows,encoded,device,dtype,out,tag,rank,world,progress):
    model.eval();out.mkdir(parents=True,exist_ok=True);total=0.;tokens=0;start=time.perf_counter()
    with (out/f'{tag}_rank-{rank}.jsonl').open('w',encoding='utf-8',newline='\n') as f,torch.no_grad(),autocast(device,dtype):
        for r in partition(rows,rank,world):
            loss,n=masked_loss(model,encoded[r['id']],device);assert torch.isfinite(loss)
            total+=float(loss)*n;tokens+=n
            f.write(json.dumps(dict(row_id=r['id'],assistant_token_loss=float(loss),assistant_tokens=n))+'\n')
    pair=torch.tensor([total,tokens],dtype=torch.float64,device=device);dist.all_reduce(pair);dist.barrier()
    if rank==0:
        records=[r for k in range(world) for r in read_jsonl(out/f'{tag}_rank-{k}.jsonl')]
        by={r['row_id']:r for r in records};assert len(by)==len(records)==len(rows)
        (out/f'{tag}.jsonl').write_text(''.join(json.dumps(by[r['id']])+'\n' for r in rows),encoding='utf-8',newline='\n')
        progress.loss_done+=len(rows);progress.loss_seconds+=time.perf_counter()-start
    return float(pair[0]/pair[1])

def generate_raw(model,tokenizer,rows,encoded,out,tag,cfg,device,dtype,rank,world,progress):
    folder=out/'raw_outputs'/tag;folder.mkdir(parents=True,exist_ok=True)
    model.eval();model.gradient_checkpointing_disable();model.config.use_cache=True;start=time.perf_counter()
    eos=tokenizer.eos_token_id
    try:
        with (folder/f'rank-{rank}.jsonl').open('w',encoding='utf-8',newline='\n') as f,torch.inference_mode(),autocast(device,dtype):
            for i,row in enumerate(partition(rows,rank,world),1):
                item=encoded[row['id']];ids=item['input_ids'][:item['prefix_length']]
                x=torch.tensor([ids],device=device);torch.cuda.synchronize();t=time.perf_counter()
                y=model.generate(input_ids=x,attention_mask=torch.ones_like(x),do_sample=False,num_beams=1,
                  max_new_tokens=cfg['generation_max_new_tokens'],pad_token_id=eos,eos_token_id=eos,use_cache=True)
                torch.cuda.synchronize();tail=y[0,len(ids):].tolist();text=tokenizer.decode(tail,skip_special_tokens=True)
                record=dict(row_id=row['id'],checkpoint=tag,epoch=progress.epoch,split='val_internal',mode='nlu',
                  input_messages=row['messages'][:-1],reference_teacher_answer=row['messages'][2]['content'],text=text,
                  content_sha256=hashlib.sha256(text.encode()).hexdigest(),prompt_tokens=len(ids),generated_tokens=len(tail),
                  finish_reason='length' if len(tail)>=cfg['generation_max_new_tokens'] and tail[-1]!=eos else 'stop',
                  latency_s=time.perf_counter()-t,nlu_metrics=score(text,row),semantic_review='unreviewed',human_approved=False)
                f.write(json.dumps(record,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
                if rank==0 and (i==1 or i%5==0):progress.update(raw_batch_completed_local=i,raw_batch_total_local=len(partition(rows,rank,world)),raw_batch_total_global=len(rows),raw_batch_elapsed_s=time.perf_counter()-start)
    finally:
        model.config.use_cache=False;model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
    dist.barrier()
    if rank==0:
        records=[r for k in range(world) for r in read_jsonl(folder/f'rank-{k}.jsonl')]
        by={r['row_id']:r for r in records};assert len(by)==len(records)==len(rows)
        (folder/'raw_answers.jsonl').write_text(''.join(json.dumps(by[r['id']],ensure_ascii=False)+'\n' for r in rows),encoding='utf-8',newline='\n')
        write_json(folder/'metrics.json',aggregate(records))
        write_json(folder/'COMPLETE.json',dict(rows=len(rows),sha256=sha256(folder/'raw_answers.jsonl'),semantic_review_complete=False,human_approved=False))
        progress.raw_done+=len(rows);progress.raw_seconds+=time.perf_counter()-start
        emit('RAW_SAVED',checkpoint=tag,rows=len(rows),metrics=aggregate(records))
    dist.barrier()

def checkpoint(model,tokenizer,optimizer,scheduler,scaler,out,tag,state,rank,world):
    target=out/'checkpoints'/tag;tmp=target.with_name(tag+'.incomplete')
    if rank==0:assert not target.exists();tmp.mkdir(parents=True,exist_ok=False)
    dist.barrier()
    resume=dict(**state,optimizer=optimizer.state_dict(),scheduler=scheduler.state_dict(),scaler=scaler.state_dict(),
      python_rng=random.getstate(),numpy_rng=np.random.get_state(),torch_rng=torch.get_rng_state(),cuda_rng=torch.cuda.get_rng_state(rank))
    torch.save(resume,tmp/f'resume_rank-{rank}.pt')
    if rank==0:model.save_pretrained(tmp,safe_serialization=True);tokenizer.save_pretrained(tmp);write_json(tmp/'state.json',state)
    dist.barrier()
    if rank==0:
        write_json(tmp/'COMPLETE.json',dict(checkpoint=tag,files={p.relative_to(tmp).as_posix():sha256(p) for p in tmp.rglob('*') if p.is_file()},full_backbone_included=False))
        tmp.rename(target);emit('CHECKPOINT_SAVED',checkpoint=tag)
    dist.barrier()

def main():
    bundle=Path(os.environ['PPOPY_BUNDLE']);out=Path('/kaggle/working/ppopy_nlu_980_epoch3_5');out.mkdir(parents=True,exist_ok=True)
    rank=int(os.environ.get('LOCAL_RANK','0'));world=int(os.environ.get('WORLD_SIZE','1'))
    assert torch.cuda.is_available();torch.cuda.set_device(rank);torch.set_num_threads(2)
    device=torch.device('cuda',rank);dist.init_process_group('nccl',timeout=datetime.timedelta(hours=2))
    train,val,manifest=verify_input(bundle);cfg=json.loads((bundle/'config.json').read_text());assert cfg['epochs']==5 and cfg['resume_epoch']==2 and cfg['learning_rate']==5e-5 and not cfg['early_stopping']
    assert len(train)%world==0 and len(val)%world==0 and 8%world==0
    cfg.update(world_size=world,gradient_accumulation_steps=8//world,effective_batch_size=8)
    cfg['last_effective_batch_size']=len(train)%8 or 8
    from transformers import AutoTokenizer,get_cosine_schedule_with_warmup
    random.seed(cfg['seed']+rank);np.random.seed(cfg['seed']+rank);torch.manual_seed(cfg['seed']+rank)
    tokenizer=AutoTokenizer.from_pretrained(cfg['model_id'],revision=cfg['model_revision'],cache_dir='/tmp/ppopy_hf_cache');tokenizer.pad_token=tokenizer.eos_token
    encoded=prepare_rows(train,val,tokenizer,cfg,out) if rank==0 else {r['id']:encode(r,tokenizer,cfg['max_seq_length']) for r in train+val}
    assert max(e['prefix_length'] for e in encoded.values())+cfg['generation_max_new_tokens']<=cfg['inference_context_limit']
    dist.barrier();dtype=choose_dtype(cfg['compute_dtype']);progress=Progress(out,train,val,cfg['epochs']-cfg['resume_epoch'],world)
    if rank==0:
        write_json(out/'config.json',cfg);write_json(out/'source_receipt.json',json.loads((bundle/'source_receipt.json').read_text()))
        for name in ['train_nlu.py','core.py','nlu_metrics.py']:shutil.copyfile(bundle/name,out/('executed_'+name))
        progress.update()
    resume_dir=Path(os.environ['PPOPY_RESUME_DIR']);source_out=resume_dir.parent.parent
    source_state=json.loads((resume_dir/'state.json').read_text(encoding='utf-8'))
    assert source_state['epoch']==2 and source_state['optimizer_updates']==222
    assert source_state['config']['world_size']==world==2, '원본 2GPU 상태를 그대로 복원해야 해요.'
    assert source_state['dataset_sha256']==manifest['files']['data/full_nlu_980.jsonl']
    assert source_state['config']['seed']==cfg['seed']
    for k in ['model_id','model_revision','lora_r','lora_alpha','lora_dropout','target_modules','max_seq_length','optimizer','weight_decay']:
        assert source_state['config'][k]==cfg[k],k
    completion=json.loads((resume_dir/'COMPLETE.json').read_text(encoding='utf-8'))
    for rel,h in completion['files'].items():
        p=(resume_dir/rel).resolve();assert p.is_relative_to(resume_dir.resolve()) and sha256(p)==h,rel
    model=load_model(cfg['model_id'],cfg,dtype,cache_dir='/tmp/ppopy_hf_cache',adapter=resume_dir)
    assert all(p.device==device for p in model.parameters())
    emit('GPU_MODEL_CONFIRMED',rank=rank,world_size=world,gpu=torch.cuda.get_device_name(rank),dtype=str(dtype),allocated_mib=torch.cuda.memory_allocated()/2**20)
    for r in partition(train+val,rank,world):encoded[r['id']]['_cuda_inputs']=tensors(encoded[r['id']],device)
    wrapped=DDP(AssistantLoss(model,device),device_ids=[rank],broadcast_buffers=False,find_unused_parameters=False)
    parameters=[p for p in model.parameters() if p.requires_grad]
    from bitsandbytes.optim import AdamW8bit
    optimizer=AdamW8bit(parameters,lr=cfg['learning_rate'],weight_decay=cfg['weight_decay'])
    local_rows=len(train)//world;accum=cfg['gradient_accumulation_steps'];per_epoch=math.ceil(local_rows/accum)
    scheduler=get_cosine_schedule_with_warmup(optimizer,math.ceil(per_epoch*3*cfg['warmup_ratio']),per_epoch*3)
    scaler=torch.amp.GradScaler('cuda',enabled=dtype==torch.float16,init_scale=cfg['fp16_initial_scale'])
    # 본인 계정의 완료 출력을 해시로 검증한 뒤 optimizer/RNG pickle을 복원해요.
    restored=torch.load(resume_dir/f'resume_rank-{rank}.pt',map_location=device,weights_only=False)
    assert restored['epoch']==2 and restored['microbatches_completed']==local_rows
    optimizer.load_state_dict(restored['optimizer']);scheduler.load_state_dict(restored['scheduler']);scaler.load_state_dict(restored['scaler'])
    assert scheduler.last_epoch==source_state['optimizer_updates']
    saved_lrs=[group['lr'] for group in optimizer.param_groups]
    assert saved_lrs==restored['scheduler']['_last_lr']
    origin_step=scheduler.last_epoch;remaining_steps=per_epoch*(cfg['epochs']-cfg['resume_epoch'])
    ratios=[lr/base for lr,base in zip(saved_lrs,scheduler.base_lrs)]
    scheduler.lr_lambdas=[lambda step,ratio=ratio: ratio*0.5*(1+math.cos(math.pi*min(1.,max(0.,(step-origin_step)/remaining_steps)))) for ratio in ratios]
    # 마지막 LR을 갑자기 5e-5로 되돌리지 않고 현재 LR에서 연속적으로 감쇠해요.
    assert [g['lr'] for g in optimizer.param_groups]==saved_lrs
    random.setstate(restored['python_rng']);np.random.set_state(restored['numpy_rng'])
    torch.set_rng_state(restored['torch_rng'].cpu());torch.cuda.set_rng_state(restored['cuda_rng'].cpu(),device)
    receipt=dict(resumed_from_epoch=2,start_epoch=3,optimizer_updates_restored=source_state['optimizer_updates'],
      optimizer_state_entries=len(optimizer.state),scheduler_last_epoch_restored=origin_step,starting_learning_rates=saved_lrs,
      remaining_optimizer_steps=remaining_steps,scaler_restored=True,random_states_restored=True,
      source_checkpoint_sha256=sha256(resume_dir/'COMPLETE.json'),maximum_epochs=5,early_stopping_enabled=False)
    if rank==0:write_json(out/'RESUME_VERIFIED.json',receipt);emit('RESUME_VERIFIED',**receipt)
    probe=next(p for n,p in model.named_parameters() if p.requires_grad and 'lora_B' in n);before=probe.detach().flatten()[:4096].clone()
    # 기존 같은 NF4 backbone의 Base 원문/지표는 다시 생성하지 않고 그대로 보존해요.
    base_loss=json.loads((source_out/'RUN_COMPLETE.json').read_text(encoding='utf-8'))['base_val_loss']
    if rank==0:
        shutil.copytree(source_out/'baseline',out/'baseline',dirs_exist_ok=True)
        shutil.copytree(source_out/'raw_outputs/base',out/'raw_outputs/base',dirs_exist_ok=True)
        write_json(out/'BASE_REUSED.json',dict(source=cfg['resume_source'],new_generation=False,rows=98))
    # 중간 raw14행은 val의 주 버킷별2행이며 학습에는 쓰지 않아요.
    buckets=sorted({r['primary_bucket'] for r in val});probes=[r for b in buckets for r in [x for x in val if x['primary_bucket']==b][:2]];assert len(probes)==14
    checks=source_state['validation_checks'].copy();history=[c for c in checks if not c['checkpoint'].endswith('-mid')];updates=source_state['optimizer_updates'];attempts=source_state['optimizer_attempts'];best=source_state['best_val_loss'];best_tag=source_state['best_checkpoint'];bad=source_state['nonimproving_checks'];confirmed=False;stop=False
    for epoch in range(cfg['resume_epoch']+1,cfg['epochs']+1):
        progress.epoch=epoch;order=train.copy();random.Random(cfg['seed']+epoch).shuffle(order);order=partition(order,rank,world)
        assert len(order)==local_rows
        optimizer.zero_grad(set_to_none=True);wrapped.train();total=0.;tokens=0;epoch_attempts=0
        folder=out/'history'/f'epoch-{epoch:02d}';folder.mkdir(parents=True,exist_ok=True)
        with (folder/f'train_steps_rank-{rank}.jsonl').open('w',encoding='utf-8',newline='\n') as log:
            for i,row in enumerate(order):
                t=time.perf_counter();group=i//accum*accum;divisor=min(accum,len(order)-group);sync=(i+1)%accum==0 or i+1==len(order)
                with (contextlib.nullcontext() if sync else wrapped.no_sync()):
                    with autocast(device,dtype):loss,n=wrapped(encoded[row['id']])
                    assert torch.isfinite(loss),row['id'];scaler.scale(loss/divisor).backward()
                total+=float(loss.detach())*n;tokens+=n
                if sync:
                    scaler.unscale_(optimizer);norm=torch.nn.utils.clip_grad_norm_(parameters,cfg['gradient_clip_norm'],error_if_nonfinite=not scaler.is_enabled())
                    old_scale=scaler.get_scale();scaler.step(optimizer);scaler.update();attempts+=1;epoch_attempts+=1
                    skipped=scaler.is_enabled() and scaler.get_scale()<old_scale
                    if not skipped:updates+=1;scheduler.step()
                    optimizer.zero_grad(set_to_none=True)
                if rank==0:progress.train_done+=1;progress.train_seconds+=time.perf_counter()-t
                if not sync:continue
                progress.attempts=attempts;progress.phase='학습'
                record=dict(epoch=epoch,microbatches=i+1,optimizer_attempts=attempts,optimizer_updates=updates,fp16_update_skipped=skipped,
                  grad_scale=scaler.get_scale(),grad_norm=float(norm) if torch.isfinite(norm) else None,running_train_token_loss=total/tokens,
                  learning_rate=scheduler.get_last_lr()[0],samples_in_update=divisor*world)
                log.write(json.dumps(record,allow_nan=False)+'\n');log.flush()
                if rank==0:emit('TRAIN_STEP',**record);progress.update()
                if not confirmed and not skipped and not torch.equal(probe.detach().flatten()[:4096],before):
                    confirmed=True
                    if rank==0:
                        receipt=dict(epoch=epoch,optimizer_updates=updates,gpu_training=True,nonzero_parameter_change=True,world_size=world,
                          train_rows=len(train),val_rows=len(val),initial_learning_rate=cfg['learning_rate'],maximum_epochs=5,resumed_from_epoch=2,resume_learning_rate=saved_lrs[0])
                        write_json(out/'TRAINING_CONFIRMED.json',receipt);emit('TRAINING_CONFIRMED',**receipt)
                mid=epoch_attempts==math.ceil(per_epoch/2);end=i+1==len(order)
                if not (mid or end):continue
                tag=f'epoch-{epoch:02d}'+('-mid' if mid and not end else '')
                progress.phase='중간 검증' if mid and not end else 'epoch 종료 검증'
                if rank==0:progress.update()
                val_loss=evaluate(model,val,encoded,device,dtype,out/'validation'/tag,'val_losses',rank,world,progress)
                train_loss=evaluate(model,train,encoded,device,dtype,out/'validation'/tag,'train_losses',rank,world,progress) if end else None
                improved=best is None or val_loss<best-cfg['early_stopping_min_delta']
                if improved:best=val_loss;best_tag=tag;bad=0
                else:bad+=1
                check=dict(epoch=epoch,checkpoint=tag,optimizer_updates=updates,val_token_loss=val_loss,train_eval_token_loss=train_loss,
                  online_train_token_loss=total/tokens,improved=improved,consecutive_nonimproving_checks=bad,
                  early_stopping_patience=cfg['early_stopping_patience'],selection_scope='development validation CE; semantic quality not approved')
                checks.append(check)
                state=dict(epoch=epoch,microbatches_completed=i+1,optimizer_updates=updates,optimizer_attempts=attempts,config=cfg,
                  best_checkpoint=best_tag,best_val_loss=best,nonimproving_checks=bad,validation_checks=checks,
                  dataset_sha256=manifest['files']['data/full_nlu_980.jsonl'])
                checkpoint(model,tokenizer,optimizer,scheduler,scaler,out,tag,state,rank,world)
                progress.phase='중간 raw 출력 저장' if not end else 'epoch raw 출력 저장'
                generate_raw(model,tokenizer,val if end else probes,encoded,out,tag,cfg,device,dtype,rank,world,progress)
                if rank==0:
                    write_json(out/'validation_history.json',checks);write_json(out/'best_by_val_loss.json',dict(checkpoint=best_tag,val_token_loss=best,human_approved=False,source_kernel=cfg['resume_source'] if best_tag in {c['checkpoint'] for c in source_state['validation_checks']} else 'current_run'))
                    import csv
                    with (out/'validation_metrics.csv').open('w',encoding='utf-8',newline='') as f:
                        writer=csv.DictWriter(f,fieldnames=list(checks[0]),lineterminator='\n');writer.writeheader();writer.writerows(checks)
                    import matplotlib;matplotlib.use('Agg')
                    import matplotlib.pyplot as plt
                    fig,ax=plt.subplots(figsize=(8,4));ax.plot([c['optimizer_updates'] for c in checks],[c['val_token_loss'] for c in checks],'o-',label='Full val98 CE')
                    train_points=[c for c in checks if c['train_eval_token_loss'] is not None]
                    ax.plot([c['optimizer_updates'] for c in train_points],[c['train_eval_token_loss'] for c in train_points],'o-',label='Full train882 CE')
                    ax.axhline(base_loss,linestyle='--',label='Base val98 CE');ax.set(xlabel='Optimizer updates',ylabel='Assistant-token CE');ax.legend();fig.tight_layout();fig.savefig(out/'loss_curves.png',dpi=150);plt.close(fig)
                    write_json(out/'early_stopping.json',dict(enabled=cfg['early_stopping'],monitor='full val98 loss at half-epoch and epoch end',patience=cfg['early_stopping_patience'],
                      bad_checks=bad,stopped=cfg['early_stopping'] and bad>=cfg['early_stopping_patience'],would_have_stopped=bad>=cfg['early_stopping_patience'],best_checkpoint=best_tag))
                    emit('VALIDATION_COMPLETE',**check)
                    if end:history.append(check);write_json(out/'epoch_history.json',history)
                if cfg['early_stopping'] and bad>=cfg['early_stopping_patience']:
                    stop=True
                    if rank==0:emit('EARLY_STOPPING',checkpoint=tag,bad_checks=bad)
                    break
                wrapped.train()
        if stop:break
    if rank==0:
        write_json(out/'RUN_COMPLETE.json',dict(maximum_epochs=5,resumed_from_epoch=2,additional_completed_epochs=len(history)-2,last_epoch=progress.epoch,completed_epochs=len(history),stopped_early=stop,
          best_checkpoint=best_tag,best_val_loss=best,base_val_loss=base_loss,optimizer_updates=updates,semantic_review_complete=False,human_approved=False,
          training_complete=True,production_enabled=False,full_backbone_included=False))
        progress.phase='완료';progress.loss_goal=progress.loss_done;progress.raw_goal=progress.raw_done;progress.update()
        emit('RUN_COMPLETE',optimizer_updates=updates,best_checkpoint=best_tag,stopped_early=stop)
    dist.barrier();dist.destroy_process_group()
if __name__=='__main__':main()
