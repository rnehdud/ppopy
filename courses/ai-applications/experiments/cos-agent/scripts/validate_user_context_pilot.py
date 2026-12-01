"""Validate the explicit six-plus-user_context extension without changing v3 validator."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys

COS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(COS))
from beauty_agent.v3_contracts import SLMRequest,SLMResponse
from beauty_agent.slm.context_contract import ContextSLMRequest
from beauty_agent.slm.user_context_messages import build_user_context_messages
from beauty_agent.slm._citations import extract_citations
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail

FIELDS={'mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs','user_context'}
BUCKETS={'normal_guidance','unknown_or_version','distractor_or_defense','hold'}

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def validate(path):
    errors=[];rows=[];inputs=[];review_hashes={};guardrail_rows=[];english=[]
    corpus_path=COS/'data/rag/chunks.jsonl'
    corpus={c['evidence_ref']:c for c in map(json.loads,corpus_path.read_text(encoding='utf-8').splitlines())}
    raw=path.read_bytes()
    if raw.startswith(b'\xef\xbb\xbf') or b'\r' in raw:errors.append('UTF-8 without BOM and LF required')
    try:rows=[json.loads(line) for line in raw.decode('utf-8').splitlines()]
    except Exception as error:errors.append(str(error))
    if len(rows)!=24:errors.append('Exactly 24 rows required')
    bucket_counts=Counter(r['pilot_bucket'] for r in rows)
    if dict(bucket_counts)!={key:6 for key in BUCKETS}:errors.append('Four buckets of six required')
    if Counter(r['mode'] for r in rows)!=Counter(solution=18,hold=6):errors.append('18 solution / 6 hold required')
    ids=set();families={split:set() for split in ['train','val_internal']}
    banned_concepts={13:['퍼머넌트','헤어','7일','에어로졸'],14:['재도포','두 시간'],
                    15:['SPF','PA','자외선 차단 지수'],16:['퍼머넌트','헤어','7일','에어로졸'],
                    17:['세안','수건','헹굼','손 씻'],18:['리무버','메이크업','제거']}
    for number,row in enumerate(rows,1):
        prefix=row.get('id',str(number))+': '
        try:
            assert row['id'] not in ids,'duplicate id'
            ids.add(row['id']);families[row['split']].add(row['scenario_family_id'])
            assert row['group_id']==row['scenario_family_id'],'group mismatch'
            assert row['provenance']['source_origin']=='new_synthetic'
            assert row['provenance']['human_review']=='unreviewed'
            assert row['provenance']['critic_status']=='unreviewed'
            assert row['runtime_invariants']==dict(mode='development_preview',production_enabled=False,requires_approval=True,saved=False)
            messages=row['messages'];assert [m['role'] for m in messages]==['system','user','assistant']
            user=json.loads(messages[1]['content']);assert set(user)==FIELDS,'unexpected input field'
            # Original contract for six fields + explicit extension contract for seven.
            core=SLMRequest.model_validate({k:v for k,v in user.items() if k!='user_context'})
            request=ContextSLMRequest.model_validate(user)
            assert messages[:2]==build_user_context_messages(request),'training/API serializer skew'
            assert row['mode']==user['mode']
            assert not any(k.startswith('product.') for k in user['confirmed_observations']),'product fact in observations'
            assert row['allowed_evidence_refs']==user['allowed_evidence_refs']
            assert row['distractor_refs']==user['distractor_refs']
            assert user['user_context']['data_kind']=='synthetic_test'
            assert user['user_context']['history_selection']['is_complete'] is False
            assert user['user_context']['history_selection']['truncated'] is False
            events={e['event_id']:e for e in user['user_context']['relevant_history']}
            routine=user['user_context']['current_routine']
            assert routine['entries'] and all(e['period'] in {'morning','evening','both'} and e['position']>0 for e in routine['entries'])
            assert routine['source_event_id'] in events,'routine selection without source'
            assert events[routine['source_event_id']]['payload']['entries']==routine['entries']
            for e in events.values():
                if e.get('payload',{}).get('variable_id')=='method.body_site' and e['payload'].get('value') in {'face','hands','arms'}:
                    assert e['scope']['body_site']==e['payload']['value'],'body-site scope mismatch'
            if number in {5,18}:assert all(s['body_site']=='arms' for s in user['user_context']['observation_scopes'])
            assert set(events)==set(user['user_context']['history_selection']['selected_event_ids'])
            for event in events.values():
                for relation in ['supersedes_event_id','previous_event_id','follows_recommendation_id']:
                    if relation in event:
                        assert event[relation] in events,'broken relation'
                        assert datetime.fromisoformat(events[event[relation]]['recorded_at'])<=datetime.fromisoformat(event['recorded_at']),'future relation'
                if event['event_type']=='observation_corrected':assert 'supersedes_event_id' in event
            for change in user['user_context']['changes']:
                assert change['previous_event_id'] in events and change['current_event_id'] in events
                old,new=events[change['previous_event_id']],events[change['current_event_id']]
                assert old['scope']==new['scope'],'cross-scope change'
                if change['change_kind']=='reported_behavior_change':assert not change['variable_id'].startswith(('skin.','eye.')),'symptom change is not behavior'
            assert all(chunk==corpus[chunk['evidence_ref']] for chunk in user['rag_chunks']),'invented/changed chunk'
            supplied={c['evidence_ref'] for c in user['rag_chunks']}
            verified_catalog={f"catalog:{p['product_id']}@{p['version']}" for p in user['product_evidence'] if p['status']=='verified'}
            assert set(user['allowed_evidence_refs'])<=supplied|verified_catalog,'unbacked allowed ref'
            assert set(user['distractor_refs'])<=supplied,'missing distractor'
            assert not set(user['allowed_evidence_refs'])&set(user['distractor_refs'])
            answer=messages[2]['content']
            expected=['### 핵심 안내','### 근거 및 이유','### 확인이 필요한 한계'] if row['mode']=='solution' else ['### 개별 권고 보류 안내','### 필요한 다음 단계']
            assert [line for line in answer.splitlines() if line.startswith('### ')]==expected,'output headings'
            assert '[H' not in answer and '[K' not in answer and '[W' not in answer,'wrong output profile'
            assert not any(key in answer for key in ['weather_context','user_context','kb_card_context','confirmed_observations']),'raw field leak'
            assert not any(term in answer for term in banned_concepts.get(number,[])),'distractor topic keyword'
            actual=extract_citations(answer)
            result=HardSafetyGuardrail().validate(core,SLMResponse(mode=row['mode'],content=answer,cited_evidence_refs=actual))
            guardrail_rows.append({'id':row['id'],'passed':result.passed,'flags':result.flags})
            assert result.passed,'guardrail '+str(result.flags)
            if row['mode']=='hold':assert not user['rag_chunks'] and not actual
            if row['mode']=='solution' and any(not re.search('[가-힣]',c['text']) and re.search('[A-Za-z]{4}',c['text']) for c in user['rag_chunks'] if c['evidence_ref'] in user['allowed_evidence_refs']):english.append(row['id'])
            inputs.append(digest(user));review_hashes[row['id']]=digest(messages)
        except Exception as error:errors.append(prefix+str(error))
    if families['train']&families['val_internal']:errors.append('train/val family leakage: '+str(sorted(families['train']&families['val_internal'])))
    if len(inputs)!=len(set(inputs)):errors.append('duplicate model input')
    requests=[json.loads(line) for line in path.with_name('review_requests.jsonl').read_text(encoding='utf-8').splitlines()]
    for review in requests:
        if review_hashes.get(review['id'])!=review['content_sha256']:errors.append('review hash mismatch: '+review['id'])
    for name,split in [('train.jsonl','train'),('val.jsonl','val_internal')]:
        part=[json.loads(line) for line in (path.parent/'data_only'/name).read_text(encoding='utf-8').splitlines()]
        if part!=[r for r in rows if r['split']==split]:errors.append('data-only split mismatch '+split)
    return dict(passed=not errors,error_count=len(errors),errors=errors,total_rows=len(rows),modes=dict(Counter(r['mode'] for r in rows)),
        buckets=dict(bucket_counts),splits=dict(Counter(r['split'] for r in rows)),model_input_fields=sorted(FIELDS),
        original_six_field_SLMRequest_checked=True,extension_ContextSLMRequest_checked=True,
        API_prompt_equivalence_checked=True,train_val_family_leakage=sorted(families['train']&families['val_internal']),
        guardrail_rows=guardrail_rows,english_evidence_solution_rows=len(english),english_evidence_denominator=18,
        citation_and_distractor_keyword_checks_only=True,critic_review='unreviewed',human_review='unreviewed',training_ready=False,
        old_v3_validator_modified=False,model_inference_or_training=False,pilot_sha256=hashlib.sha256(raw).hexdigest())

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--report',type=Path,required=True)
    args=p.parse_args();result=validate(args.input);args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    print(json.dumps(result,ensure_ascii=False,indent=2));raise SystemExit(0 if result['passed'] else 1)
