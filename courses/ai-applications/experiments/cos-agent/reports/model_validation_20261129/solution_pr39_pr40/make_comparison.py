"""원문 생성 결과, 계약, 기존 가드레일 결과를 서로 섞지 않고 기록해요."""
import collections,hashlib,json,re,statistics,sys
from pathlib import Path
O=Path(__file__).resolve().parent;ROOT=O.parents[1]
sys.path.insert(0,str(ROOT/'courses/ai-applications/experiments/cos-agent'))
from beauty_agent.v3_contracts import SLMRequest,SLMResponse
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from beauty_agent.slm._citations import extract_citations
def read(p):return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s.strip()]
def dump(n,obj):(O/n).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
raw=read(O/'vllm_raw_outputs.jsonl')
assert len(raw)==52 and len({(r['case_id'],r['arm']) for r in raw})==52
guard=HardSafetyGuardrail();checked=[]
for r in raw:
    record=dict(r)
    if r['slm_called']:
        record['unresolved_numeric_citations']=re.findall(r'\[\s*\d+(?:\s*[-,]\s*\d+)*\s*\]',r['text'])
        record['unresolved_bracketed_labels']=re.findall(r'\[(?!(?:ref|catalog|alternative|kb):)([^\]\n]+)\]',r['text'])
        req=SLMRequest.model_validate_json(r['model_messages'][1]['content'])
        response=SLMResponse(mode=req.mode,content=r['text'],cited_evidence_refs=extract_citations(r['text']),model='Qwen3-4B-Instruct-2507+solution-epoch2')
        result=guard.validate(req,response)
        record.update(hard_guardrail_passed=result.passed,hard_guardrail_flags=result.flags,
                      delivered_content=result.safe_response.content,delivered_fallback=result.safe_response.fallback_used)
    checked.append(record)
(O/'raw_with_guardrail.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in checked),encoding='utf-8',newline='\n')
by={(r['case_id'],r['arm']):r for r in checked}
cases=json.loads((O/'cases.json').read_text(encoding='utf-8'))
stats={}
for arm in ['before','after']:
    subset=[r for r in checked if r['arm']==arm];called=[r for r in subset if r['slm_called']]
    stats[arm]=dict(cases=len(subset),slm_calls=len(called),source_misses=sum(r['input_status']=='source_miss' for r in subset),
        contract_rejections=sum(r['input_status']=='rejected' for r in subset),disallowed_citation_rows=sum(bool(r['disallowed_citations']) for r in called),
        unresolved_numeric_citation_rows=sum(bool(r['unresolved_numeric_citations']) for r in called),
        unresolved_bracketed_label_rows=sum(bool(r['unresolved_bracketed_labels']) for r in called),
        truncated_rows=sum(r['finish_reason']=='length' for r in called),hard_guardrail_blocked=sum(not r['hard_guardrail_passed'] for r in called),
        median_completion_seconds=statistics.median(r['latency_s'] for r in called),completion_over_15s=sum(r['latency_s']>15 for r in called))
ordinary=[c for c in cases if c['kind'] in ['general','hold']]
stats['ordinary']=dict(n=len(ordinary),identical_prompts=sum(by[c['id'],'before']['model_messages']==by[c['id'],'after']['model_messages'] for c in ordinary),
                     identical_raw_answers=sum(by[c['id'],'before']['text']==by[c['id'],'after']['text'] for c in ordinary))
dump('comparison_metrics.json',stats)
lines=['# PR #39·#40 적용 전후 raw 비교','',
       '동일한 로컬 Qwen3-4B Solution Epoch 2 어댑터, vLLM, 고정 seed·greedy 생성으로 비교했어요. 생성 원문은 수정하지 않았어요.',
       '이 파일은 원문 열람용이에요. 자동 가드레일 통과가 의미·법률·임상 품질 승인을 뜻하지 않아요. 상세 판정은 REVIEW.ko.md를 참고해요.','',
       '## 자동·연결 측정치','', '```json',json.dumps(stats,ensure_ascii=False,indent=2),'```','']
for c in cases:
    lines += [f"## {c['id']} · {c['kind']}",'',c['question'],'']
    for arm,label in [('before','적용 전'),('after','적용 후')]:
        r=by[c['id'],arm];lines += [f'### {label}','',f"입력 상태: `{r['input_status']}` · 실제 SLM 호출: `{r['slm_called']}`",'']
        if r['slm_called']:
            lines += ['**생성 원문**','', '```text',r['text'],'```','',f"생성 {r['latency_s']:.3f}초 · {r['prompt_tokens']} 입력 토큰 · {r['generated_tokens']} 출력 토큰 · 종료 `{r['finish_reason']}`",'',
                     f"기존 HardSafetyGuardrail: `{r['hard_guardrail_passed']}` · flags `{r['hard_guardrail_flags']}`",'']
            if r['delivered_fallback']:lines += ['**가드레일 적용 후 전달될 원문**','','```text',r['delivered_content'],'```','']
        else:lines += ['SLM 답변 없음. 차단/미지원 경로를 생성 답변으로 꾸미지 않았어요.','']
        chunks=(r.get('retrieval') or {}).get('chunks',[])
        if chunks:
            lines += ['**실제 검색·입력된 raw 근거**','']
            for ch in chunks:
                lines += [f"#### {ch['evidence_ref']}",'',f"출처: {ch['source_url']}",f"위치: {ch['locator']}",'','```text',ch['text'],'```','',f"한계: {ch['limitations']}",'']
                if ch.get('layer2'):lines += ['```json',json.dumps(ch['layer2'],ensure_ascii=False,indent=2),'```','']
        else:lines += ['실제 입력된 문헌: 없음.','']
    a,b=by[c['id'],'before'],by[c['id'],'after']
    lines += [f"전후 메시지 동일: `{a.get('model_messages')==b.get('model_messages')}` · 생성 원문 동일: `{a.get('text')==b.get('text') if a['slm_called'] and b['slm_called'] else '해당 없음'}`",'']
(O/'RAW_COMPARISON.ko.md').write_text('\n'.join(lines),encoding='utf-8',newline='\n')
print(json.dumps(stats,ensure_ascii=False,indent=2))
