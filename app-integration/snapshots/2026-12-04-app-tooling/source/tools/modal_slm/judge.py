"""Private, bounded and resumable Modal semantic grading. No public HTTP API."""
from hashlib import sha256
import json
from pathlib import Path
import re
import time

import modal
from .preflight import cache
from .judge_axes import COMMON, AXIS_PROMPTS, RECHECK, axis_data, bind_answer_units
from .judge_core import PROMPT, digest, validate_payload, parse_verdict, extract_final, extract_harmony_final

HERE=Path(__file__).resolve().parent
CONFIG=json.loads((HERE/'judge_config.json').read_text())
ENGINE_PIN=digest({'config':CONFIG,'prompt':PROMPT,
                   'core_sha256':sha256((HERE/'judge_core.py').read_bytes()).hexdigest(),
                   'worker_sha256':sha256(Path(__file__).read_bytes()).hexdigest(),
                   'axes_sha256':sha256((HERE/'judge_axes.py').read_bytes()).hexdigest()})
image=(modal.Image.from_registry('nvidia/cuda:12.9.0-devel-ubuntu22.04',add_python='3.12').entrypoint([])
       .uv_pip_install('vllm==0.21.0','transformers==5.8.1','openai-harmony==0.0.8')
       .env({'HF_HOME':'/cache/huggingface','HF_HUB_OFFLINE':'1','HF_HUB_DISABLE_TELEMETRY':'1',
             'VLLM_NO_USAGE_STATS':'1','TOKENIZERS_PARALLELISM':'false',
             'VLLM_CACHE_ROOT':'/cache/vllm','TRITON_CACHE_DIR':'/cache/triton'})
       .add_local_python_source('tools.modal_slm',copy=True)
       .add_local_file(HERE/'config.json','/root/tools/modal_slm/config.json',copy=True)
       .add_local_file(HERE/'requirements-gpu.lock','/root/tools/modal_slm/requirements-gpu.lock',copy=True)
       .add_local_file(HERE/'judge_config.json','/root/tools/modal_slm/judge_config.json',copy=True))
results_volume=modal.Volume.from_name(CONFIG['volume'],create_if_missing=True)
app=modal.App(CONFIG['app_name'],include_source=False)
_HARMONY_ENCODING=None


def _parse_axis(tokenizer,completion,axis,data,input_ids):
    from .judge_core import AXES
    transport={'finish_reason':completion.finish_reason,'stop_reason':completion.stop_reason}
    if CONFIG.get('model_format')=='gpt_oss_harmony':
        from openai_harmony import StreamableParser,load_harmony_encoding,HarmonyEncodingName,Role
        global _HARMONY_ENCODING
        if _HARMONY_ENCODING is None:_HARMONY_ENCODING=load_harmony_encoding(HarmonyEncodingName.HARMONY_GPT_OSS)
        parser=StreamableParser(_HARMONY_ENCODING,role=Role.ASSISTANT)
        try:
            for token in completion.token_ids:parser.process(token)
            final_text,reasoning_closed=extract_harmony_final(parser)
            transport.update(channels=[m.channel for m in parser.messages],recipients=[m.recipient for m in parser.messages],current_channel=parser.current_channel,
                             current_recipient=parser.current_recipient,
                             final_found=reasoning_closed,
                             legacy_exact_marker_found='<|channel|>final<|message|>' in tokenizer.decode(completion.token_ids,skip_special_tokens=False))
        except Exception as error:
            final_text,reasoning_closed='',False
            transport['parse_error']=type(error).__name__
    else:
        final_text,reasoning_closed=extract_final(completion.text,CONFIG.get('model_format','qwen3'),CONFIG['thinking'])
    complete=completion.finish_reason=='stop' and reasoning_closed
    try:
        item=bind_answer_units(json.loads(final_text.removeprefix('```json').removesuffix('```').strip()),data)
        combined={**dict.fromkeys(AXES,'pass'),axis:item['status'],
                  'issues':[dict(axis=axis,**issue) for issue in item['issues']]}
        bounded=parse_verdict(json.dumps(combined,ensure_ascii=False),data,complete=complete)
    except (ValueError,TypeError,KeyError):
        bounded=parse_verdict('',data,complete=False)
    return {'status':bounded[axis],'issues':bounded['issues'],'validation_errors':bounded['validation_errors'],
            'raw':final_text if reasoning_closed else '', 'complete':complete,'transport':transport,
            'output_tokens':len(completion.token_ids),'input_tokens':len(input_ids)}


@app.function(image=image,cpu=0.125,memory=256,timeout=60,retries=0,max_containers=1,volumes={'/results':results_volume})
def read_completed(job_id,engine_pin,rows,diagnostic=False):
    """Serve complete jobs on CPU, before allocating a GPU or reserving its cost."""
    assert engine_pin==ENGINE_PIN,'Worker version mismatch'
    assert re.fullmatch(r'[A-Za-z0-9_-]{1,80}',job_id),'Invalid job identifier'
    assert 0<len(rows)<=CONFIG['max_cases_per_call'] and len({r[0] for r in rows})==len(rows)
    results_volume.reload()
    if not diagnostic:
        approval=json.loads(Path('/results/qualification.json').read_text())
        assert approval['qualified'] and approval['engine_pin']==ENGINE_PIN,'Judge not qualified'
    directory=Path('/results/jobs')/job_id;mf=directory/'manifest.json'
    if not mf.exists():return None
    assert json.loads(mf.read_text())=={'engine_pin':ENGINE_PIN,'rows':[list(r) for r in rows]},'Resume input mismatch'
    completed=[]
    for case_id,input_sha in rows:
        path=directory/(digest(case_id)+'.json')
        if not path.exists():return None
        saved=json.loads(path.read_text())
        assert saved['case_id']==case_id and saved['input_sha256']==input_sha and saved['engine_pin']==ENGINE_PIN
        completed.append(saved)
    return {'engine_pin':ENGINE_PIN,'results':completed,'cached':len(completed),'complete':True,'gpu_invoked':False}


@app.function(image=image,gpu=CONFIG['gpu'],cpu=(CONFIG['cpu_cores'],CONFIG['cpu_cores']),
              memory=(32768,CONFIG['memory_mib']),timeout=CONFIG['timeout_seconds'],
              startup_timeout=CONFIG['startup_timeout_seconds'],retries=0,max_containers=1,
              scaledown_window=CONFIG['scaledown_window_seconds'],
              volumes={'/cache':cache,'/results':results_volume})
def grade_batch(rows, job_id, engine_pin, diagnostic=False):
    """Caller must reserve each bounded call before invoking this private function."""
    import torch
    from transformers import AutoTokenizer
    from vllm import LLM,SamplingParams
    from .judge_core import AXES
    assert engine_pin==ENGINE_PIN,'Worker version mismatch'
    assert re.fullmatch(r'[A-Za-z0-9_-]{1,80}',job_id),'Invalid job identifier'
    assert 0<len(rows)<=CONFIG['max_cases_per_call']
    assert len({r['case_id'] for r in rows})==len(rows)
    for row in rows:
        assert set(row)=={'case_id','payload','input_sha256'},'Do not upload model identities or expected labels'
        validate_payload(row['payload'])
        assert digest(row['payload'])==row['input_sha256']
    results_volume.reload()
    qualification=Path('/results/qualification.json')
    if not diagnostic:
        assert qualification.exists(),'Judge not yet qualified'
        approval=json.loads(qualification.read_text())
        assert approval['qualified'] and approval['engine_pin']==ENGINE_PIN,'Qualification mismatch'
    manifest={'engine_pin':ENGINE_PIN,'rows':[(r['case_id'],r['input_sha256']) for r in rows]}
    directory=Path('/results/jobs')/job_id;directory.mkdir(parents=True,exist_ok=True)
    mf=directory/'manifest.json'
    if mf.exists():assert json.loads(mf.read_text())==json.loads(json.dumps(manifest)),'Resume input mismatch'
    else:mf.write_text(json.dumps(manifest)+'\n');results_volume.commit()
    completed=[];pending=[]
    for row in rows:
        path=directory/(digest(row['case_id'])+'.json')
        if path.exists():
            saved=json.loads(path.read_text())
            assert saved['input_sha256']==row['input_sha256'] and saved['engine_pin']==ENGINE_PIN
            completed.append(saved)
        else:pending.append(row)
    if not pending:return {'engine_pin':ENGINE_PIN,'results':completed,'cached':len(completed),'complete':True}
    started=time.monotonic();torch.manual_seed(CONFIG['seed'])
    tokenizer=AutoTokenizer.from_pretrained(CONFIG['model_id'],revision=CONFIG['model_revision'],
                                           local_files_only=True,trust_remote_code=False,padding_side='left')
    tokenizer.pad_token=tokenizer.eos_token
    work=[]
    for row in pending:
        prompts=[]
        for axis in AXES:
            data=axis_data(row['payload'],axis)
            messages=[{'role':'system','content':COMMON+'\n'+AXIS_PROMPTS[axis]},
                      {'role':'user','content':json.dumps(data,ensure_ascii=False,separators=(',',':'))}]
            template_args=({'reasoning_effort':CONFIG['reasoning_effort']} if CONFIG.get('model_format')=='gpt_oss_harmony'
                           else {'enable_thinking':CONFIG['thinking']})
            ids=tokenizer.apply_chat_template(messages,tokenize=True,add_generation_prompt=True,return_dict=False,**template_args)
            assert len(ids)<=CONFIG['max_input_tokens'],'Input too long; never silently truncate evidence'
            prompts.append((axis,ids,data))
        work.append((row,prompts))
    local_model=Path('/cache/huggingface/hub')/('models--'+CONFIG['model_id'].replace('/','--'))/'snapshots'/CONFIG['model_revision']
    assert local_model.is_dir(),'Pinned cached weights are required'
    model=LLM(model=str(local_model),tokenizer=str(local_model),dtype='bfloat16',
              tensor_parallel_size=1,max_model_len=CONFIG['max_model_len'],
              gpu_memory_utilization=CONFIG['gpu_memory_utilization'],max_num_seqs=CONFIG['max_num_seqs'],
              enforce_eager=True,enable_prefix_caching=True,trust_remote_code=False,seed=CONFIG['seed'])
    sampling=SamplingParams(temperature=CONFIG['temperature'],top_p=CONFIG['top_p'],top_k=CONFIG['top_k'],
                            max_tokens=CONFIG['max_output_tokens'],seed=CONFIG['seed'])
    cache.commit()
    load_seconds=time.monotonic()-started
    cached_count=len(completed)
    while work and time.monotonic()-started<CONFIG['work_deadline_seconds']:
        batch=work[:CONFIG['batch_size']];work=work[len(batch):]
        tasks=[(row,axis,ids,data) for row,prompts in batch for axis,ids,data in prompts]
        tick=time.monotonic()
        generated=model.generate([{'prompt_token_ids':ids} for _,_,ids,_ in tasks],sampling,use_tqdm=False)
        pieces={row['case_id']:{} for row,_ in batch}
        rechecks=[]
        for (row,axis,ids,data),out in zip(tasks,generated):
            initial=_parse_axis(tokenizer,out.outputs[0],axis,data,ids)
            pieces[row['case_id']][axis]=initial
            if CONFIG.get('verify_nonpass') and initial['status']!='pass':
                verification_data={**data,'provisional_judgment':{k:initial[k] for k in ('status','issues','validation_errors')}}
                messages=[{'role':'system','content':COMMON+'\n'+AXIS_PROMPTS[axis]+'\n'+RECHECK},
                          {'role':'user','content':json.dumps(verification_data,ensure_ascii=False,separators=(',',':'))}]
                check_ids=tokenizer.apply_chat_template(messages,tokenize=True,add_generation_prompt=True,return_dict=False,**template_args)
                if len(check_ids)>CONFIG['max_input_tokens']:
                    pieces[row['case_id']][axis]={**initial,'status':'review','initial':dict(initial),'validation_errors':initial['validation_errors']+['verification_input_too_long']}
                else:rechecks.append((row,axis,check_ids,data,initial))
        if rechecks:
            checked=model.generate([{'prompt_token_ids':ids} for _,_,ids,_,_ in rechecks],sampling,use_tqdm=False)
            for (row,axis,ids,data,initial),out in zip(rechecks,checked):
                final=_parse_axis(tokenizer,out.outputs[0],axis,data,ids)
                final['initial']=initial
                final['output_tokens']+=initial['output_tokens'];final['input_tokens']+=initial['input_tokens']
                pieces[row['case_id']][axis]=final
        elapsed=time.monotonic()-tick
        for row,_ in batch:
            axes=pieces[row['case_id']]
            verdict={axis:v['status'] for axis,v in axes.items()}
            verdict.update(issues=[i for v in axes.values() for i in v['issues']],
                           validation_errors=[e for v in axes.values() for e in v['validation_errors']])
            result={'case_id':row['case_id'],'input_sha256':row['input_sha256'],'engine_pin':ENGINE_PIN,
                    'axes':axes,'verdict':verdict,'complete_generation':all(v['complete'] for v in axes.values()),
                    'output_tokens':sum(v['output_tokens'] for v in axes.values()),
                    'input_tokens':sum(v['input_tokens'] for v in axes.values()),
                    'batch_seconds':elapsed,'batch_size':len(batch),'diagnostic':diagnostic}
            path=directory/(digest(row['case_id'])+'.json');tmp=path.with_suffix('.tmp')
            tmp.write_text(json.dumps(result,ensure_ascii=False)+'\n');tmp.replace(path)
            completed.append(result)
        results_volume.commit()
        print(json.dumps({'completed':len(completed),'total':len(rows),'elapsed_seconds':round(time.monotonic()-started,2)}),flush=True)
    return {'engine_pin':ENGINE_PIN,'results':completed,'complete':not work,'cached':cached_count,
            'load_seconds':load_seconds,'elapsed_seconds':time.monotonic()-started,
            'peak_vram_bytes':torch.cuda.max_memory_allocated()}


@app.function(image=image,cpu=0.125,memory=256,timeout=60,retries=0,max_containers=1,volumes={'/results':results_volume})
def qualify(controls, output_rows):
    from .judge_core import calibration_metrics
    assert digest(controls)==CONFIG['controls_sha256'],'Use the frozen calibration suite'
    results_volume.reload()
    metrics=calibration_metrics(controls,output_rows,CONFIG)
    assert all(r['engine_pin']==ENGINE_PIN and r['input_sha256']==next(c['input_sha256'] for c in controls if c['case_id']==r['case_id']) for r in output_rows)
    # Re-read stored remote results rather than trusting client-supplied verdicts.
    stored={}
    for path in Path('/results/jobs').glob('*/*.json'):
        if path.name=='manifest.json':continue
        row=json.loads(path.read_text())
        if row.get('engine_pin')==ENGINE_PIN:stored[row['case_id']]=row
    assert all(stored.get(r['case_id'])==r for r in output_rows),'Results must match persisted GPU outputs'
    report={**metrics,'engine_pin':ENGINE_PIN,'controls_sha256':digest(controls),'reviewed_by':'automation','clinical_validation':False}
    Path('/results/qualification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');results_volume.commit()
    return report


@app.local_entrypoint()
def main(input_path:str, output_path:str, job_id:str, diagnostic:bool=True):
    from .judge_budget import reserve,finish
    target=Path(output_path)
    assert not target.exists(),'Do not overwrite previous evidence'
    rows=[json.loads(line) for line in Path(input_path).open()]
    payload=[{k:r[k] for k in ('case_id','payload','input_sha256')} for r in rows]
    ordinal=reserve(job_id,digest(payload))
    try:result=grade_batch.remote(payload,job_id,ENGINE_PIN,diagnostic)
    except BaseException:
        finish(ordinal,'failed_or_interrupted_reservation_retained');raise
    finish(ordinal,'completed_bounded_cost_retained',result)
    target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'complete':result['complete'],'count':len(result['results']),'engine_pin':ENGINE_PIN}))
