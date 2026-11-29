"""Read-only structural/readiness audit of 1800 + 400 + 4000 source turns."""
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BASE = HERE.parent
COS = BASE.parents[3]
ROOT = COS.parents[3]
sys.path[:0] = [str(COS),str(COS/'scripts')]
from validate_qlora_dataset import load_jsonl_files, load_kb_index, load_v67_index, load_external_reviews, validate_rows
from additional4000_common import row_hash
from beauty_agent.v3_contracts import SLMRequest, SLMResponse
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail


def write(name, value, jsonl=False):
    raw=''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in value) if jsonl else json.dumps(value,ensure_ascii=False,indent=2)+'\n'
    (HERE/name).write_text(raw,encoding='utf-8',newline='\n')


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    paths={
        'original900':COS/'data/qlora/v2/qlora_solution_hold_v2.jsonl',
        'additional900':COS/'data/qlora/v2/additional_900_20261126/qlora_solution_hold_additional_900.jsonl',
        'solution400':Path('C:/Users/ling/Desktop/projects/ppopy-solution400/courses/ai-applications/experiments/cos-agent/data/qlora/v2/solution_400_20261129/solution_additional_400.jsonl'),
        'additional4000':BASE/'additional_4000.jsonl'}
    snapshots={k:dict(path=str(p),sha256=sha(p),bytes=p.stat().st_size) for k,p in paths.items()}
    data={k:load_jsonl_files([p])[0] for k,p in paths.items()}
    groups={'existing1800':data['original900']+data['additional900'],
            'solution400':data['solution400'],'additional4000':data['additional4000']}
    groups['combined2200']=groups['existing1800']+groups['solution400']
    groups['combined6200']=groups['combined2200']+groups['additional4000']
    kb=load_kb_index(ROOT/'KB/Poppy_KB_v0.6.1')
    v67=load_v67_index(COS/'data/action_policy/v67')
    review_paths=[COS/'data/qlora/v2/reviews/stage1_critic.jsonl',COS/'data/qlora/v2/additional_900_20261126/reviews/additional_900_critic.jsonl']
    reviews={}
    for p in review_paths:
        loaded=load_external_reviews(p);assert not set(reviews)&set(loaded);reviews.update(loaded)
    results={}
    for name,items in groups.items():
        results[name]={}
        for gate in ['structure','distribution','review']:
            r=validate_rows(items,kb,v67,profile='rag-free',input_files=sorted({f for f,n,row in items}),
                enforce_ratios=gate!='structure',enforce_stage1_min_rows=gate!='structure',
                require_review=gate=='review',external_reviews=reviews if gate=='review' else None)
            payload=r.to_dict();write(name+'_'+gate+'.json',payload)
            errors=payload['errors']
            results[name][gate]=dict(passed=payload['passed'],error_count=payload['error_count'],
                non_review_errors=[e for e in errors if 'review' not in e.lower()],
                review_error_count=sum('review' in e.lower() for e in errors),
                first_errors=errors[:5])
    pool={x['evidence_ref']:x for x in map(json.loads,(COS/'data/rag/chunks.jsonl').read_text(encoding='utf-8').splitlines())}
    guard=HardSafetyGuardrail();by_group={};raw=[];bindings=[]
    for name in ['existing1800','solution400','additional4000']:
        rows=[row for f,n,row in groups[name]]
        counters=Counter();bad=defaultdict(list);used=set();valid=set()
        for row in rows:
            req=SLMRequest.model_validate_json(row['messages'][1]['content'])
            input_obj=json.loads(row['messages'][1]['content']);expected=build_messages(req)
            counters['wire_byte_exact']+=row['messages'][:2]==expected
            semantic=(row['messages'][0]==expected[0] and input_obj==json.loads(expected[1]['content']))
            counters['wire_semantic_exact']+=semantic
            if not semantic:bad['wire_semantic_mismatch'].append(row['id'])
            for c in input_obj['rag_chunks']:
                used.add(c['evidence_ref'])
                if c!=pool.get(c['evidence_ref']):bad['pool_mismatch'].append(row['id'])
            valid.update(r for r in req.allowed_evidence_refs if r.startswith('ref:'))
            result=guard.validate(req,SLMResponse(mode=req.mode,content=row['messages'][2]['content'],provider='openai_compat'))
            counters['guardrail_passed']+=result.passed
            if not result.passed:
                bad['guardrail_failed'].append(row['id']);raw.append(dict(kind='guardrail',group=name,row=row,flags=result.flags))
            p=row['provenance'];counters['human_'+p['human_review']]+=1;counters['critic_'+p['critic_status']]+=1
            h=row_hash(row); review=reviews.get(row['id']);matches=review is not None and review.get('content_sha256')==h
            counters['matching_external_PASS']+=bool(matches and review['decision']=='PASS')
            if review and not matches:
                bad['review_hash_stale'].append(row['id']);raw.append(dict(kind='stale_review',group=name,row_id=row['id'],actual_content_sha256=h,review_record=review))
            bindings.append(dict(group=name,row_id=row['id'],mode=row['mode'],split=row['split'],family=row['scenario_family_id'],group_id=row['group_id'],content_sha256=h,
                human_review=p['human_review'],critic_status=p['critic_status'],sidecar_hash_matches=matches))
        by_group[name]=dict(rows=len(rows),modes=dict(Counter(r['mode'] for r in rows)),splits=dict(Counter(r['split'] for r in rows)),
            families=len({r['scenario_family_id'] for r in rows}),groups=len({r['group_id'] for r in rows}),checks=dict(counters),issues=dict(bad),
            input_reference_coverage=len(used),allowed_reference_coverage=len(valid))
    allrows=[row for f,n,row in groups['combined6200']]
    duplicate={}
    for field,fn in [('id',lambda r:r['id']),('canonical_request',lambda r:json.dumps(json.loads(r['messages'][1]['content']),ensure_ascii=False,sort_keys=True,separators=(',',':'))),('normalized_answer',lambda r:' '.join(r['messages'][2]['content'].split()))]:
        m=defaultdict(list)
        for row in allrows:m[fn(row)].append((row['id'],row['split']))
        duplicate[field]=[v for v in m.values() if len(v)>1]
    overlap={}
    for field in ['scenario_family_id','group_id']:
        m=defaultdict(set)
        for row in allrows:m[row[field]].add(row['split'])
        overlap[field]=dict(unique=len(m),train_only=sum(v=={'train'} for v in m.values()),val_only=sum(v=={'val_internal'} for v in m.values()),cross_split=[k for k,v in m.items() if len(v)>1])
    encoding={k:dict(utf8_no_bom=not p.read_bytes().startswith(b'\xef\xbb\xbf'),LF=b'\r' not in p.read_bytes()) for k,p in paths.items()}
    for k,p in paths.items():assert sha(p)==snapshots[k]['sha256']
    summary=dict(inputs=snapshots,encoding=encoding,groups=by_group,official_gates=results,combined6200=dict(rows=len(allrows),
        modes=dict(Counter(r['mode'] for r in allrows)),splits=dict(Counter(r['split'] for r in allrows)),
        duplicate_group_counts={k:len(v) for k,v in duplicate.items()},split_units=overlap),
        review_sidecars=[dict(path=str(p),sha256=sha(p)) for p in review_paths],
        source_files_modified=False,model_training_or_inference_executed=False,new_semantic_manual_full_review_performed=False,
        scope='Current contract/Wire/pool/guardrail/hash/split readiness checks, not fresh 6200 semantic approvals')
    write('summary.json',summary);write('row_bindings.jsonl',bindings,True);write('issues_raw.jsonl',raw,True);write('duplicate_groups.json',duplicate)
    brief={name:dict(rows=g['rows'],checks=g['checks'],issue_counts={k:len(v) for k,v in g['issues'].items()}) for name,g in by_group.items()}
    print(json.dumps(dict(groups=brief,combined6200=summary['combined6200'],gates={k:{n:dict(passed=v['passed'],error_count=v['error_count']) for n,v in g.items()} for k,g in results.items()}),ensure_ascii=False))


if __name__=='__main__':main()
