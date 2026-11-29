"""로컬 WSL vLLM. 양쪽 PR 조건은 같은 모델·엔진·샘플링으로 다시 생성해요."""
import hashlib,json,os,time
from pathlib import Path
os.environ.update(HF_HUB_OFFLINE='1',TOKENIZERS_PARALLELISM='false',OMP_NUM_THREADS='4',VLLM_WORKER_MULTIPROC_METHOD='spawn',VLLM_USE_V2_MODEL_RUNNER='0',VLLM_USE_FLASHINFER_SAMPLER='0')
O=Path(__file__).resolve().parent
def winpath(s):return Path('/mnt/'+s[0].lower()+s[2:].replace('\\','/'))
def read(p):return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()]
def dump(n,obj):(O/n).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def emit(**kw):print(json.dumps(kw,ensure_ascii=False),flush=True)

def main():
    from vllm import LLM,SamplingParams
    from vllm.lora.request import LoRARequest
    import vllm,torch
    cfg=json.loads((O/'config.json').read_text(encoding='utf-8'))
    adapter=winpath(cfg['adapter'])
    assert hashlib.sha256((adapter/'adapter_model.safetensors').read_bytes()).hexdigest()==cfg['adapter_sha256']
    base=Path('/mnt/c/Users/ling/.cache/huggingface/hub/models--Qwen--Qwen3-4B-Instruct-2507/snapshots')/cfg['revision']
    kwargs=dict(model=str(base),tokenizer=str(base),quantization='bitsandbytes',load_format='bitsandbytes',dtype='bfloat16',
        gpu_memory_utilization=0.50,kv_cache_memory_bytes=671088640,max_model_len=4096,max_num_seqs=1,max_num_batched_tokens=512,
        enable_lora=True,max_lora_rank=16,max_loras=1,enforce_eager=True,enable_prefix_caching=False,seed=cfg['seed'],disable_log_stats=True,
        safetensors_load_strategy='eager')
    dump('vllm_config.json',dict(kwargs=kwargs,vllm=vllm.__version__,torch=torch.__version__,gpu=torch.cuda.get_device_name(0),adapter_sha256=cfg['adapter_sha256']))
    engine=LLM(**kwargs);tokenizer=engine.get_tokenizer()
    lora=LoRARequest('solution-epoch2',1,str(adapter))
    params=SamplingParams(temperature=0,top_p=1,max_tokens=cfg['max_new_tokens'],seed=cfg['seed'])
    emit(event='VLLM_LOADED')
    contexts={a:{r['case_id']:r for r in read(O/(a+'_contexts.jsonl'))} for a in ['before','after']}
    cases=json.loads((O/'cases.json').read_text(encoding='utf-8'))
    path=O/'vllm_raw_outputs.jsonl';done={(r['case_id'],r['arm']) for r in read(path)} if path.exists() else set()
    for i,c in enumerate(cases):
        for arm in (['before','after'] if i%2==0 else ['after','before']):
            if (c['id'],arm) in done:continue
            ctx=contexts[arm][c['id']]
            record=dict(case_id=c['id'],kind=c['kind'],arm=arm,question=c['question'],input_status=ctx['status'],
                model_messages=ctx.get('model_messages'),retrieval=ctx.get('retrieval'),requested_scope=ctx.get('requested_scope'),semantic_review='unreviewed',human_approved=False)
            if not ctx.get('model_messages'):record.update(slm_called=False,text=None,skipped_reason=ctx['status'])
            else:
                messages=ctx['model_messages'];prompt=tokenizer.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
                length=len(tokenizer.encode(prompt));assert length+cfg['max_new_tokens']<=4096,(c['id'],length)
                t=time.perf_counter();res=engine.generate([prompt],params,lora_request=lora,use_tqdm=False)[0];elapsed=time.perf_counter()-t
                text=res.outputs[0].text;ids=res.outputs[0].token_ids
                import re
                cited=list(dict.fromkeys(re.findall(r'\[((?:ref|catalog|alternative|kb):[^\]\r\n]+)\]',text)))
                allowed=set(json.loads(messages[1]['content'])['allowed_evidence_refs'])
                record.update(slm_called=True,prompt_tokens=len(res.prompt_token_ids),generated_tokens=len(ids),text=text,latency_s=elapsed,
                    finish_reason=res.outputs[0].finish_reason,content_sha256=hashlib.sha256(text.encode()).hexdigest(),cited_refs=cited,
                    disallowed_citations=sorted(set(cited)-allowed),empty_answer=not text.strip(),completion_exceeds_default_15s=elapsed>15)
            with path.open('a',encoding='utf-8') as f:f.write(json.dumps(record,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
            emit(event='RAW_SAVED',case=c['id'],arm=arm,called=record['slm_called'],seconds=record.get('latency_s'),tokens=record.get('generated_tokens'))
    dump('VLLM_RUN_COMPLETE.json',dict(rows=len(read(path)),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),semantic_review_complete=False,production_enabled=False))
    engine.llm_engine.engine_core.shutdown()

if __name__=='__main__':main()
