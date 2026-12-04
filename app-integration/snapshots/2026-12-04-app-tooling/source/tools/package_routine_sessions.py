"""Export verified synthetic requests and separately keyed source, rubric and SFT files."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from beauty_agent.slm._citations import extract_citations
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.slm.structured_output import render_structured_output
from beauty_agent.v3_contracts import SLMRequest, SLMResponse
from routine_session_targets import criteria, FORBIDDEN

PROFILE='qwen35-grounded-v4'


def canonical(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def digest(x):
    return sha256(canonical(x).encode()).hexdigest()


def load(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def shape(row):
    req=row['request']
    products={p['product_id']:p for p in req['product_evidence']}
    layout=[(products[r['product_id']]['category'], sorted(products[r['product_id']]['care_roles']),r['period_orders'])
            for r in req['context']['routine_configuration']]
    return digest([row['topic'],layout])


def allocate(rows):
    # Group siblings and all product/frequency-only substitutions before partitioning.
    groups=defaultdict(lambda:defaultdict(set))
    for row in rows:
        groups[row['topic']][shape(row)].add(row['family'])
    splits={}
    for topic,sizes in sorted(groups.items()):
        ntest=4 if topic in ('exfoliant','retinoid','layering','recent_change') else 3 if topic in ('sun_removal','toner') else 2
        states={(0,0):{}}
        for group,ids in sorted(sizes.items(),key=lambda item:digest(item[0])):
            count=len(ids)
            new={}
            for (d,t), assignment in states.items():
                for split,dev,test in [('train',d,t),('dev',d+count,t),('test',d,t+count)]:
                    if dev<=2 and test<=ntest:
                        new.setdefault((dev,test),{**assignment,group:split})
            states=new
        splits.update(states[2,ntest])
    return splits


def check_source(row,req):
    src=row['source']
    facts=req.context.scoped_answers
    expected={'context.concern':src['concern'],'context.discomfort':src['context']['discomfort']}
    for q in src['questions']:
        key,val=q['id'],q['answer']
        assert key not in expected and val in q['choices']
        expected[key]=val
        assert facts[key]['answer_label']==q['choices'][val]
    assert set(facts)==set(expected)
    name_count=Counter(f['variable_id'] for f in facts.values())
    for k,raw in expected.items():
        f=facts[k]
        assert f['raw_value']==raw and f['source']=='user_report'
        state={'skipped':'declined','unknown':'unknown','declined':'declined','not_applicable':'not_applicable'}.get(raw,'known')
        assert f['state']==state and f['observed_at']==src['day']
        obs=req.confirmed_observations[k if name_count[f['variable_id']]>1 else f['variable_id']]
        assert obs.confirmed_by_user and obs.state==state and obs.value==(raw if state=='known' else None)
    p=src['portfolio']
    catalog={e['product_id']:e for e in req.product_evidence}
    rows=req.context.routine_configuration
    assert len(catalog)==len(rows)==len(p['products'])
    for r,orig in zip(rows,p['products'],strict=True):
        pid=orig['id']
        assert (r['product_id'],r['frequency'],r['weekly_plan'])==(pid,orig['frequency'],p['weekly_plans'].get(pid))
        assert r['product_version']==catalog[pid]['version'] and catalog[pid]['status']=='verified'
        assert r['period_orders']=={name:p['periods'][slot].index(pid)+1 for slot,name in [('am','morning'),('pm','evening')] if pid in p['periods'][slot]}
        assert catalog[pid]['name']==orig['name'] and catalog[pid]['formula_verified'] is True
    allowed={c.evidence_ref for c in req.rag_chunks}|{p['evidence_ref'] for p in catalog.values()}
    assert set(req.allowed_evidence_refs)==allowed
    return catalog


def target(row,req,reference_resolver=None,*,member_v3=False):
    expected, advices=criteria(row,member_v3=member_v3)
    if expected!=req.mode: raise ValueError('Behavior and serving mode differ: '+row['case_id'])
    chunks={c.evidence_ref for c in req.rag_chunks}
    items=[]
    reason=None
    for advice in advices:
        accepted = reference_resolver(row, advice) if reference_resolver else advice.references
        refs=[k for k in accepted if k in chunks]
        if req.mode=='solution' and not refs and (advice.needs_literature or not advice.products):
            reason='no_matching_action_evidence'
        items.append(dict(text=advice.text,fact_keys=advice.facts,product_ids=advice.products,evidence_refs=refs[:1]))
    if req.mode=='solution' and chunks and not any(i['evidence_refs'] for i in items):
        reason='no_matching_action_evidence'
    rubric=dict(required=[a.text for a in advices],forbidden=FORBIDDEN)
    if reason:
        return rubric,items,None,reason
    content=render_structured_output(canonical(dict(items=items)),req)
    final=dict(mode=req.mode,content=content,cited_evidence_refs=extract_citations(content))
    result=HardSafetyGuardrail(strict_evidence=True).validate(req,SLMResponse.model_validate(final))
    if not result.passed: raise ValueError((row['case_id'],result.flags))
    return rubric,items,final,None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('families','rag','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--member-evidence-v2', action='store_true')
    parser.add_argument('--v3-splits', type=Path, help='Use the v3 prompt and pinned routine-shape partitions')
    parser.add_argument('--original-v3-prompt', action='store_true', help='Reproduce the archived v3.0 messages')
    parser.add_argument('--routine-v4', action='store_true', help='Export the 1,500-case compact member cohort')
    parser.add_argument('--lineage', type=Path, help='Case origins and contrast groups for the v4 export')
    args=parser.parse_args()
    if args.routine_v4 and (not args.lineage or not args.v3_splits or args.original_v3_prompt):
        parser.error('routine-v4 needs the case lineage file, pinned extended splits and compact prompt')
    profile=PROFILE
    if args.v3_splits:
        profile='qwen35-routine-v3' if args.original_v3_prompt else 'qwen35-routine-v3.1'
    if args.v3_splits and not args.member_evidence_v2:
        parser.error('v3 needs the reviewed member evidence mapping')
    if args.routine_v4:
        profile="qwen35-routine-v4"
    resolver = None
    if args.member_evidence_v2:
        from routine_action_evidence import reviewed_refs
        from beauty_agent.rag.member_query import member_queries
        resolver = reviewed_refs
    rows=[r for p in sorted(args.families.glob('*.jsonl')) for r in load(p)]
    ready={r['case_id']:r['request'] for p in sorted(args.rag.glob('*.jsonl')) for r in load(p)}
    expected_splits = {'train':1150,'dev':100,'test':250} if args.routine_v4 else {'train':750,'dev':100,'test':150}
    assert len(rows)==len(ready)==len({r['case_id'] for r in rows})==sum(expected_splits.values())
    splits=json.loads(args.v3_splits.read_text()) if args.v3_splits else allocate(rows)
    lineage = {r['case_id']:r for r in load(args.lineage)} if args.routine_v4 else {}
    if args.routine_v4:
        assert set(lineage)==set(ready)
    destination=args.out
    destination.mkdir(parents=True,exist_ok=True)
    staging=TemporaryDirectory(dir=destination)
    base=Path(staging.name)
    sums=defaultdict(Counter)
    products={}
    seen=set()
    queries=set()
    from beauty_agent.rag.query_builder import build_context_query,build_query
    with ExitStack() as stack:
        names=['sources','criteria','baseline','reference_responses','catalog','train','dev','test','sft_train']
        if args.routine_v4:
            names.extend(['lineage','new_cases'])
        files={s:stack.enter_context((base/(s+'.jsonl')).open('w')) for s in names}
        def write(file,obj):
            files[file].write(canonical(obj)+'\n')
        for row in rows:
            key=row['case_id']
            group=shape(row)
            split=splits[group]
            input_wire=ready[key]
            req=SLMRequest.model_validate(input_wire)
            original=SLMRequest.model_validate(row['request'])
            for field in ('mode','context','confirmed_observations','product_evidence','distractor_refs'):
                assert getattr(req,field)==getattr(original,field), (key,field)
            for pid,p in check_source(row,req).items():
                assert products.setdefault(pid,p)==p
            messages=build_messages(req,profile=profile)
            prompt=json.loads(messages[1]['content'])
            wire_fields={'mode','context','confirmed_observations','product_evidence','allowed_evidence_refs','distractor_refs','rag_chunks'}
            if args.routine_v4:
                assert {'mode','answers','records','profile','inventory','evidence'} <= prompt.keys()
                assert len(prompt['inventory']) == len(req.context.routine_configuration)
                assert req.context.scoped_answers.keys() <= prompt['answers'].keys()
                assert set(prompt['evidence']) == {c.evidence_ref for c in req.rag_chunks
                    if c.evidence_ref in req.allowed_evidence_refs and c.evidence_ref not in req.distractor_refs}
            else:
                assert set(prompt) in (wire_fields, wire_fields | {'valid_fact_keys'})
            if 'valid_fact_keys' in prompt:
                assert req.mode=='hold' and prompt['valid_fact_keys']==sorted(set(req.confirmed_observations)|set(req.context.scoped_answers))
            serving_input=req.model_dump(mode='json', include=wire_fields)
            rebuilt=build_messages(SLMRequest.model_validate(serving_input),profile=profile)
            assert rebuilt==messages, key
            h=digest(messages)
            if h in seen: raise ValueError('Duplicate final prompt '+key)
            seen.add(h)
            if req.mode=='solution':
                planned = member_queries(req) if args.member_evidence_v2 else None
                queries.update(planned if planned is not None else
                               [build_context_query(req.context) or build_query(req.confirmed_observations,req.product_evidence)])
            rub,items,final,reason=target(row,req,resolver,member_v3=bool(args.v3_splits))
            completion = {'items':items}
            if args.routine_v4 and final:
                completion = render_structured_output(final['content'], req, profile=profile)
                assert all(set(i['fact_keys'])<=prompt['answers'].keys() for i in items),key
            meta=dict(case_id=key,split=split,family=row['family'],topic=row['topic'],routine_shape=group)
            # Preserve nested dictionary order: the Qwen prompt hashes the literal
            # user message, not only its semantic JSON content.
            record=dict(case_id=key,request=serving_input,messages=messages,input_sha256=h)
            if args.routine_v4:
                write('lineage',lineage[key])
                if lineage[key]['origin']=='v4':
                    new_case = dict(**meta,purpose=lineage[key]['purpose'],source=row['source'],
                                    request=serving_input,messages=messages,input_sha256=h,
                                    reference_status=reason or 'validated_silver',
                                    structured_target=completion if final else None,reference=final)
                    files['new_cases'].write(json.dumps(new_case,ensure_ascii=False,separators=(',',':'))+'\n')
            files[split].write(json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n')
            write('sources',dict(**meta,**row['source'],variant=row['variant'],data_kind='synthetic_only',product_versions={p['product_id']:p['version'] for p in req.product_evidence}))
            write('criteria',dict(**meta,expected_mode=req.mode,rubric=rub,expected_items=items,reference_status=reason or 'validated_silver'))
            write('baseline',dict(case_id=key,actions=row['baseline'],stop_reason=req.context.stop_reason))
            if final:
                write('reference_responses',dict(case_id=key,structured_target=completion,final=final))
                if split=='train':
                    write('sft_train',dict(messages=messages+[dict(role='assistant',content=completion if isinstance(completion,str) else canonical(completion))]))
            sums['split'][split]+=1
            sums['topics'][row['topic']]+=1
            sums['modes'][req.mode]+=1
            sums['reference'][reason or 'validated_silver']+=1
            sums['eligible_by_split'][split]+=int(final is not None)
            sums['eligible_by_mode'][req.mode]+=int(final is not None)
            sums['training_mode'][req.mode]+=int(final is not None and split=='train')
            sums['eligible_by_topic'][row['topic']]+=int(final is not None)
            sums['retrieval']['with_chunks' if req.rag_chunks else 'no_chunks' if req.mode=='solution' else 'hold_skipped']+=1
            sums['turn_counts'][len(row['source']['questions'])]+=1
            sums['product_counts'][len(req.product_evidence)]+=1
            sums['cases_with']['weekly_plan']+=int(bool(row['source']['portfolio']['weekly_plans']))
            sums['cases_with']['morning_water_only']+=int(row['source']['portfolio']['morning_water_only'])
            sums['cases_with']['owned_only_product']+=int(any(not r['period_orders'] for r in req.context.routine_configuration))
            sums['cases_with']['multiple_baseline_actions']+=int(len(row['baseline'])>1)
            sums['answer_states'].update(f['state'] for f in req.context.scoped_answers.values())
        for product in sorted(products.values(),key=lambda p:p['product_id']): write('catalog',product)
    assert sums['split']==expected_splits
    manifest=dict(data_kind='synthetic_only',profile=profile,sessions=len(seen),families=len({r['family'] for r in rows}),
                  distinct_behavior_layout_groups=len(splits),distinct_solution_queries=len(queries),distinct_catalog_products=len(products),
                  counts=dict(sums),sha256={p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(base.glob('*.jsonl')) if p.stem in names})
    (base/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    for p in sorted(base.glob('*.jsonl')):
        p.replace(destination/p.name)
    (base/'manifest.json').replace(destination/'manifest.json')
    staging.cleanup()
    print(json.dumps({k:v for k,v in manifest.items() if k!='sha256'},ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
