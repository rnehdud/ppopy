"""Bounded synthetic-only SLM experiments; no member records or network API."""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import importlib.metadata
import json
from pathlib import Path
import resource
import statistics
import subprocess
import time

from skin_engine.kb_preview.app_bridge import canonical, digest
from skin_engine.kb_preview import recommendation_explanations as v1, recommendation_slots as v2
from skin_engine.kb_preview.recommendation_plan import render_core

ROOT = Path('docs/launch_evidence/ledger/P3-A05-slm-first-20261130')
FORMAT_ONLY = v1.SYSTEM[:v1.SYSTEM.index('JSON만 반환:')] + '''JSON만 반환: {"items":[{"slot":"U1","text":"설명"}]}
각 항목은 slot과 text만 출력하세요. 설명할 근거가 부족하면 text는 JSON null입니다.'''
EXAMPLES = '''
대비 예시:
- 자료가 입력에 없음: "이번 자료만으로는 확인할 수 없어요." ("근거가 존재하지 않아요"로 바꾸지 않음)
- 현재 불편에서 추가 자극을 줄이려는 제한: "불편이 있는 동안의 예방적 조정이에요. 원인 제품을 확정한 것은 아니에요."
- 실행 연기: "판단은 정해졌지만 제공된 시작 조건을 기다리는 계획이에요." (판단 보류와 구분)
- 보완 관계: "두 단계가 함께 필요한 계획이에요." (둘 중 하나만 선택한다고 바꾸지 않음)
'''
PROMPTS = {'format_only':FORMAT_ONLY,'short':v2.SYSTEM,'examples':v2.SYSTEM+EXAMPLES}
PROMPTS['grounded'] = v2.SYSTEM + '''
core는 이미 화면에 표시되는 안내입니다. core 문장을 다시 쓰는 대신 allowed_claims의 이유·한계를 facts에 연결해 설명하세요.
allowed_claims가 비었으면 core나 known_unknowns를 설명문으로 복사하지 말고 null을 반환하세요.
자료에 없는 새 이유를 보태지 마세요. 용어를 그대로 되풀이하기보다 제공된 관계가 뜻하는 바를 짧게 풀어주세요.
개발 예시 1: core="표시상 보습용이나 개인 효과는 미확인", allowed_claims=["표시 용도와 실제 사용·편안함은 다른 정보"]
답: {"items":[{"slot":"U1","text":"보습용이라는 표시는 제품의 용도를 알려 주지만, 실제로 썼는지나 편안했는지를 알려 주지는 않아요."}]}
개발 예시 2: core="조건 확인 뒤 실행, 오늘 시작 아님", allowed_claims=["판단 완료, 실행 시점만 조건 확인 뒤"]
답: {"items":[{"slot":"U1","text":"안내 자체가 미정인 것은 아니에요. 실행을 시작하는 시점만 조건 확인 뒤로 정해진 계획이에요."}]}
'''


def single_units(rows):
    """Same original sessions/criteria, one model unit per call; no new cases."""
    result=[]
    for case in rows:
        for item in case['packet']['items']:
            original_slot=item['slot'];c=deepcopy(case)
            c['source_case_id']=case['id'];c['id']=case['id']+'@'+original_slot
            c['packet']['items']=[dict(deepcopy(item),slot='U1')]
            c['slots']={'U1':deepcopy(case['slots'][original_slot])}
            c['criteria']=[dict(deepcopy(next(x for x in case['criteria'] if x['slot']==original_slot)),slot='U1')]
            result.append(c)
    return result


def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')


def packet_for(case, stage):
    if stage=='E1':
        original=case['with_plan'];items=[];bindings={}
        for i,u in enumerate(original['units'],1):
            slot='U'+str(i)
            items.append({**{k:deepcopy(v) for k,v in u.items() if k!='unit_id'},'slot':slot})
            bindings[slot]={'unit_id':u['unit_id'],'fact_ids':list(u['facts']),
                            'evidence_ids':[e['id'] for e in u['evidence']]}
        return {'contract':v2.CONTRACT,'items':items},bindings
    if 'packet' in case:
        return deepcopy(case['packet']),deepcopy(case['slots'])
    requests,_=v2.envelopes(case['plan'],context_sha256=digest(case['plan']))
    if not requests:return {'contract':v2.CONTRACT,'items':[]},{}
    return requests[0].packet,requests[0].slots


def run(args):
    from skin_engine.kb_preview.recommendation_local import LocalExplanationProvider
    rows=json.loads(args.cases.read_text())
    if args.split:
        rows=[r for r in rows if r.get('split')==args.split]
    if args.split=='locked' and not (ROOT/'candidate-freeze.json').exists():
        raise ValueError('Freeze candidate before reading locked evaluation')
    if any(r.get('data_kind') not in ('fixed_synthetic_development','synthetic_explanation') for r in rows):
        raise ValueError('Synthetic pool only')
    if args.limit:rows=rows[:args.limit]
    original_cases=len(rows)
    if args.single:rows=single_units(rows)
    if not rows or len(rows)>100:raise ValueError('Explicit bounded case list required')
    existing=sum(sum(1 for _ in f.open()) for f in ROOT.glob('runs/*/outputs.jsonl'))
    if existing+len(rows)+12>json.loads((ROOT/'manifest.json').read_text())['budgets']['new_actual_generations_limit']:
        raise ValueError('Round generation cap exhausted')
    dest=ROOT/'runs'/args.name;dest.mkdir(parents=True,exist_ok=False)
    adapter_sha=hashlib.sha256((args.adapter/'adapters.safetensors').read_bytes()).hexdigest() if args.adapter else None
    constructor_start=time.monotonic()
    provider_class=LocalExplanationProvider;extra={}
    if args.alternative:
        from tools.slm_explanation_alternative import AlternativeProvider
        provider_class=AlternativeProvider;extra={'manifest':args.alternative}
    provider=provider_class(**extra,adapter_path=args.adapter,adapter_sha256=adapter_sha,
        system=PROMPTS[args.prompt],max_calls=len(rows),max_output_tokens=args.tokens,timeout_seconds=60,
        contract=v2.CONTRACT,temperature=args.temperature,top_p=0.8 if args.temperature else 1,
        top_k=20 if args.temperature else 0,seed=args.seed)
    constructor_seconds=time.monotonic()-constructor_start
    messages=[{'role':'system','content':provider.system},{'role':'user','content':'{"items":[]}'}]
    text=provider.tokenizer.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
    tok=provider.tokenizer.apply_chat_template(messages,tokenize=True,add_generation_prompt=True,return_dict=False)
    assert tok==provider.tokenizer.encode(text,add_special_tokens=False)
    manifest={'stage':args.stage,'name':args.name,'cases_sha256':digest(rows),'identity':provider.identity,
        'base':provider.model_identity,'load_seconds':provider.load_seconds,'constructor_with_hash_seconds':constructor_seconds,'adapter':provider.adapter_audit,
        'batch_mode':'single' if args.single else 'up_to_two','original_session_cases':original_cases,
        'prompt':args.prompt,'system':provider.system,'max_tokens':args.tokens,'temperature':args.temperature,
        'top_p':provider.top_p,'top_k':provider.top_k,'seed':args.seed,
        'tokenizer_audit':{'template_sha256':hashlib.sha256(provider.tokenizer.chat_template.encode()).hexdigest(),
                           'official_template_tokenization_equal':True,'eos_id':provider.tokenizer.eos_token_id,
                           'effective_eos_ids':sorted(provider.tokenizer.eos_token_ids),
                           'eos_token':provider.tokenizer.eos_token,'decoded_prefix':text,'thinking_enabled':False},
        'packages':{n:importlib.metadata.version(n) for n in ('mlx','mlx-lm','transformers','tokenizers')},
        'swap_before':subprocess.check_output(['sysctl','vm.swapusage'],text=True).strip(),
        'memory_pressure_before':subprocess.check_output(['memory_pressure','-Q'],text=True).strip(),
        'human_review':'pending','personal_records_read':0,'paid_api_calls':0}
    write(dest/'manifest.json',manifest)
    outputs=[]
    for case in rows:
        packet,bindings=packet_for(case,args.stage)
        if not packet['items']:
            record={'id':case['id'],'server_skip':'CONTENT_GAP','requested_units':0,'actual_calls':0,'core_equal':True}
        else:
            context=digest(case['plan'])
            envelope=v2.Envelope('local:'+args.name+':'+case['id'],case['plan']['plan_id'],case['plan']['plan_revision'],
                                 context,canonical(packet),canonical(bindings),time.monotonic()+60)
            raw=None;error=None;good={};bad={}
            try:
                reply=provider(envelope);raw=reply.raw
                good,bad=v2.validate_response(reply,envelope,plan=case['plan'],context_sha256=context)
            except (v1.ProviderFailure,TimeoutError,v1.ExplanationContractError) as e:
                error=type(e).__name__;raw=(provider.last_run or {}).get('raw_response')
            core=render_core(case['plan']);view=v1.assemble(case['plan'],good,identity=provider.identity,rejected=bad)
            assert core==view['core']
            record={'id':case['id'],'source_case_id':case.get('source_case_id',case['id']),'source_kind':case.get('source_kind',case.get('fixture_kind','actual_evaluator')),
                'family_id':case.get('family_id'),'requested_units':len(bindings),'actual_calls':1,
                'input':packet,'bindings':bindings,'raw':raw,'error':error,'accepted':good,'rejected':bad,
                'transport':provider.last_run,'core_equal':True,'core_sha256':digest(core),
                'within_15s_deadline':provider.last_run['elapsed_seconds']<=15,
                'semantic_review':'pending','displayed_generated':0}
        outputs.append(record)
        with (dest/'outputs.jsonl').open('a') as f:f.write(canonical(record)+'\n')
        print(args.name,case['id'],len(record.get('accepted',{})),'/',record['requested_units'],
              record.get('transport',{}).get('elapsed_seconds'),flush=True)
    timed=[r['transport']['elapsed_seconds'] for r in outputs if 'transport' in r]
    structure=sum(len(r.get('accepted',{}))+sum(v=='MODEL_ABSTAIN' for v in r.get('rejected',{}).values()) for r in outputs)
    write(dest/'summary.json',{'cases':len(rows),'actual_calls':sum(r['actual_calls'] for r in outputs),
        'requested_units':sum(r['requested_units'] for r in outputs),'structural_valid_including_null':structure,
        'nonnull_valid':sum(len(r.get('accepted',{})) for r in outputs),
        'model_abstain':sum(sum(v=='MODEL_ABSTAIN' for v in r.get('rejected',{}).values()) for r in outputs),
        'server_skips':sum('server_skip' in r for r in outputs),'errors':dict(Counter(r['error'] for r in outputs if r.get('error'))),
        'warm_p50_seconds':statistics.median(timed) if timed else None,
        'warm_p95_nearest_rank_seconds':sorted(timed)[min(len(timed)-1,int(len(timed)*.95))] if timed else None,
        'warm_sample_n':len(timed),'first_after_load_seconds':timed[0] if timed else None,
        'load_seconds':provider.load_seconds,'core_equal':sum(r['core_equal'] for r in outputs),
        'peak_mlx_bytes':max((r.get('transport',{}).get('peak_mlx_bytes',0) for r in outputs),default=0),
        'process_peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        'swap_after':subprocess.check_output(['sysctl','vm.swapusage'],text=True).strip(),
        'memory_pressure_after':subprocess.check_output(['memory_pressure','-Q'],text=True).strip(),
        'prompt_tokens':sum(r.get('transport',{}).get('prompt_tokens',0) for r in outputs),
        'output_tokens':sum(r.get('transport',{}).get('generation_tokens',0) for r in outputs),
        'human_review':'pending','semantic_success':'not inferred from structure'})
    if args.validation_loss:
        if args.split!='selection':raise ValueError('Loss diagnostic only on selection split')
        import mlx.core as mx
        import mlx.nn as nn
        losses=[]
        for case in rows:
            packet,_=packet_for(case,args.stage)
            messages=[{'role':'system','content':provider.system},{'role':'user','content':canonical(packet)}]
            prefix=provider.tokenizer.apply_chat_template(messages,tokenize=True,add_generation_prompt=True,return_dict=False)
            target={'items':[{'slot':c['slot'],'text':c['reference_template'] if c['extra_explanation']=='USEFUL' else None} for c in case['criteria']]}
            completion=provider.tokenizer.encode(canonical(target),add_special_tokens=False)+[provider.tokenizer.eos_token_id]
            x=mx.array([prefix+completion]);mask=mx.arange(1,x.shape[1])>=len(prefix)
            value=(nn.losses.cross_entropy(provider.model(x[:,:-1]),x[:,1:]).astype(mx.float32)*mask).sum()/mask.sum()
            losses.append({'id':case['id'],'completion_loss':float(value.item()),'prompt_loss_tokens':0});mx.clear_cache()
        write(dest/'validation-loss.json',{'rows':losses,'mean':statistics.mean(r['completion_loss'] for r in losses),
            'selection_by_loss_only':False,'targets':'same-content reference template; not independent clinical ground truth'})


def main():
    p=argparse.ArgumentParser();p.add_argument('--name',required=True);p.add_argument('--stage',default='E2')
    p.add_argument('--cases',type=Path,default=ROOT/'regression-v1.json');p.add_argument('--split');p.add_argument('--limit',type=int)
    p.add_argument('--adapter',type=Path);p.add_argument('--prompt',choices=PROMPTS,default='short')
    p.add_argument('--alternative',type=Path)
    p.add_argument('--tokens',type=int,default=256);p.add_argument('--temperature',type=float,default=0);p.add_argument('--seed',type=int,default=20261130)
    p.add_argument('--validation-loss',action='store_true')
    p.add_argument('--single',action='store_true')
    run(p.parse_args())


if __name__=='__main__':main()
