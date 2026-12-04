"""Local full-session diagnostic; synthetic only, no live service claims."""
from copy import deepcopy
import argparse,json,resource,statistics,subprocess,time
from tools.slm_explanation_experiment import ROOT,PROMPTS,write
from skin_engine.kb_preview import recommendation_slots as v2, recommendation_explanations as v1
from skin_engine.kb_preview.app_bridge import canonical,digest
from skin_engine.kb_preview.recommendation_plan import render_core

def run(prompt):
    from skin_engine.kb_preview.recommendation_local import LocalExplanationProvider
    dest=ROOT/'resources';dest.mkdir(exist_ok=False)
    base=json.loads((ROOT/'regression-v1.json').read_text())[0]['plan']
    small=deepcopy(base);small['units']=small['units'][:1]
    large=deepcopy(base);large['units']=[]
    for i in range(6):
        for unit in base['units']:
            u=deepcopy(unit);u['unit_id']+=':load'+str(i);large['units'].append(u)
    # Load-test copies are not extra actual recommendations or independent cases.
    long=deepcopy(small)
    for i in range(30):
        long['units'][0]['facts']['synthetic-context-'+str(i)]={'field':'synthetic-context-'+str(i),'value':'unknown','state':'unknown','scope':'synthetic-load-only'}
    workloads=[('short-one',small,1,3),('whole-four-batch2',base,2,3),('whole-four-single',base,1,3),('logical-load24',large,2,1),('long-context',long,1,1)]
    existing=sum(sum(1 for _ in f.open()) for f in ROOT.glob('runs/*/outputs.jsonl'))+18
    if existing+34>700:raise ValueError('Combined generation cap')
    begin=time.monotonic()
    provider=LocalExplanationProvider(contract=v2.CONTRACT,system=PROMPTS[prompt],max_calls=34,max_output_tokens=256,timeout_seconds=60)
    init=time.monotonic()-begin
    write(dest/'manifest.json',{'prompt':prompt,'identity':provider.identity,'constructor_seconds':init,'load_seconds':provider.load_seconds,
      'whole_four':'unchanged actual evaluator regression plan','load24':'six copies of actual four units; logical load only',
      'repeats':3,'deadline_seconds':15,'cold_definition':'new process, filesystem cache not flushed','warm_definition':'model stays resident',
      'swap_before':subprocess.check_output(['sysctl','vm.swapusage'],text=True),'memory_before':subprocess.check_output(['memory_pressure','-Q'],text=True)})
    rows=[]
    for label,plan,size,repeats in workloads:
        for repeat in range(repeats):
            t=time.monotonic();requests,skips=v2.envelopes(plan,context_sha256=digest(plan),batch_size=size)
            prep=(time.monotonic()-t)*1000;candidates={};bad=dict(skips);calls=[]
            for req in requests:
                if time.monotonic()>=req.deadline:
                    bad.update({s['unit_id']:'SESSION_DEADLINE' for s in req.slots.values()});continue
                error=None;raw=None
                try:
                    response=provider(req);raw=response.raw
                    good,rejected=v2.validate_response(response,req,plan=plan,context_sha256=digest(plan))
                    candidates.update(good);bad.update(rejected)
                except (TimeoutError,v1.ProviderFailure,v1.ExplanationContractError) as ex:
                    error=type(ex).__name__;raw=provider.last_run['raw_response']
                    bad.update({s['unit_id']:'PROVIDER_OR_CONTRACT_FAILURE' for s in req.slots.values()})
                calls.append({'raw':raw,'input':req.packet,'slots':req.slots,'error':error,'transport':provider.last_run})
            view=v1.assemble(plan,candidates,identity=provider.identity,rejected=bad)
            assert view['core']==render_core(plan)
            rows.append({'workload':label,'repeat':repeat,'core_units':len(plan['units']),'batch_size':size,'requests_planned':len(requests),
                'actual_calls':len(calls),'preparation_ms':prep,'session_seconds':time.monotonic()-t,'candidates':len(candidates),'rejected':bad,
                'all_core_equal':True,'generated_displayed':0,'calls':calls})
            with (dest/'outputs.jsonl').open('a') as f:f.write(canonical(rows[-1])+'\n')
            print(label,repeat,rows[-1]['session_seconds'],len(calls),flush=True)
    summaries={}
    for label,_,_,_ in workloads:
        group=[r for r in rows if r['workload']==label];times=[r['session_seconds'] for r in group]
        summaries[label]={'sessions':len(group),'actual_calls':sum(r['actual_calls'] for r in group),'p50_seconds':statistics.median(times),
            'p95_nearest_rank_seconds':max(times),'range_seconds':[min(times),max(times)],'small_n_no_population_tail_claim':True,
            'all_core_equal':all(r['all_core_equal'] for r in group),'max_preparation_ms':max(r['preparation_ms'] for r in group)}
    write(dest/'summary.json',{'workloads':summaries,'actual_calls':provider.calls,'peak_mlx_bytes':max(c['transport']['peak_mlx_bytes'] for r in rows for c in r['calls']),
      'process_peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,'swap_after':subprocess.check_output(['sysctl','vm.swapusage'],text=True),
      'memory_after':subprocess.check_output(['memory_pressure','-Q'],text=True),'quality':'unscored resource diagnostics; raw retained','lambda_or_iphone_measured':False})
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--prompt',choices=PROMPTS,required=True);run(p.parse_args().prompt)
