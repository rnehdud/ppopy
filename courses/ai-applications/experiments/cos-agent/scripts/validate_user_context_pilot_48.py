"""Check real API capture integrity, contracts and static guardrails, not truth."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import sys

COS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(COS))
from beauty_agent.v3_contracts import SLMRequest,SLMResponse
from beauty_agent.slm.context_contract import ContextSLMRequest
from beauty_agent.slm.user_context_messages import build_user_context_messages
from beauty_agent.slm._citations import extract_citations
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from build_user_context_pilot_48 import OUT,OLD,readl,digest,writej


def main():
    rows=readl(OUT/'pilot_48.jsonl');captures=readl(OUT/'raw/api_captures_24.jsonl')
    by_id={r['id']:r for r in captures};errors=[];checks=[];groups=defaultdict(set)
    corpus={r['evidence_ref']:r for r in readl(COS/'data/rag/chunks.jsonl')}
    assert len(rows)==48 and len(by_id)==24
    assert rows[:24]==readl(OLD/'pilot_24.jsonl')
    assert len(set(r['id'] for r in rows))==48
    for r in rows:
        try:
            user=json.loads(r['messages'][1]['content']);ctx=user['user_context']
            assert set(user)=={'mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs','user_context'}
            core=SLMRequest.model_validate({k:v for k,v in user.items() if k!='user_context'})
            assert build_user_context_messages(ContextSLMRequest.model_validate(user))==r['messages'][:2]
            assert r['provenance']['human_review']==r['provenance']['critic_status']=='unreviewed'
            assert r['provenance']['source_origin']=='new_synthetic'
            assert r['runtime_invariants']==dict(mode='development_preview',production_enabled=False,requires_approval=True,saved=False)
            assert all(c==corpus[c['evidence_ref']] for c in user['rag_chunks'])
            assert not any(k.startswith(('weather.','environment.weather','product.')) for k in user['confirmed_observations'])
            events={e['event_id']:e for e in ctx['relevant_history']}
            asof=datetime.fromisoformat(ctx['context_as_of'])
            assert all(datetime.fromisoformat(e['recorded_at'])<=asof and e['occurred_at'] is None for e in events.values())
            for e in events.values():
                for relation in ['previous_event_id','supersedes_event_id','follows_recommendation_id']:
                    if relation in e:assert e[relation] in events
            answer=r['messages'][2]['content']
            headings=['### 핵심 안내','### 근거 및 이유','### 확인이 필요한 한계'] if r['mode']=='solution' else ['### 개별 권고 보류 안내','### 필요한 다음 단계']
            assert [s for s in answer.splitlines() if s.startswith('### ')]==headings
            refs=extract_citations(answer)
            result=HardSafetyGuardrail().validate(core,SLMResponse(mode=r['mode'],content=answer,cited_evidence_refs=refs))
            checks.append(dict(id=r['id'],passed=result.passed,flags=result.flags))
            assert result.passed,str(result.flags)
            groups[r['scenario_family_id']].add(r['split'])
            if r['id'] in by_id:
                raw=by_id[r['id']]
                assert r['messages'][:2]==raw['model_messages'] and user==raw['model_input']
                from beauty_agent.slm.prompt_builder import build_messages
                assert {k:v for k,v in user.items() if k!='user_context'}==json.loads(build_messages(SLMRequest.model_validate(raw['core_request']))[1]['content'])
                assert ctx['record_clock_kind']=='explicit_synthetic_record_clock'
                assert len(events)<=12
                assert len(json.dumps(list(events.values()),ensure_ascii=False).encode())<=6000
                assert ctx['history_selection']['previous_display_policy']=='excluded_capture_only_no_teacher_leakage'
                assert not any(e['event_type']=='recommendation_presented' for e in events.values())
                assert '입력 캡처 전용 모의 응답' not in r['messages'][1]['content']+answer
        except Exception as exc:errors.append(r['id']+': '+str(exc))
    assert not any(len(s)>1 for s in groups.values())
    for name,split in [('train.jsonl','train'),('val.jsonl','val_internal')]:
        assert readl(OUT/'data_only'/name)==[r for r in rows if r['split']==split]
    requests=readl(OUT/'critic_requests.jsonl')
    assert [r['id'] for r in requests]==[r['id'] for r in rows]
    assert all(q['content_sha256']==digest(r['messages']) and q['input_sha256']==digest(json.loads(r['messages'][1]['content'])) for r,q in zip(rows,requests))
    summary=json.loads((OUT/'raw/capture_summary.json').read_text(encoding='utf-8'))
    for sample in summary['clock_samples']:
        at=datetime.fromisoformat(sample['at']).astimezone(timezone(timedelta(hours=9)))
        hour=at.hour+at.minute/60+at.second/3600
        assert 6<=hour<=14 or 18<=hour<=22
        assert 3600<=sample['gap_seconds']<=864000
    assert summary['model_calls_real']==0 and summary['users']==8
    for p in [OUT/'pilot_48.jsonl',OUT/'api_24.jsonl',OUT/'critic_requests.jsonl',OUT/'human_review.csv']:
        raw=p.read_bytes();assert not raw.startswith(b'\xef\xbb\xbf') and b'\r' not in raw
    report=dict(passed=not errors,error_count=len(errors),errors=errors,rows=48,modes=dict(Counter(r['mode'] for r in rows)),
        split=dict(Counter(r['split'] for r in rows)),API_users=8,API_input_writes=len(summary['clock_samples']),
        original_core_and_API_capture_preserved=True,clock_and_group_leakage_checks=True,
        static_guardrail_checks=checks,semantic_review='unreviewed',human_review='unreviewed',training_ready=False,
        model_inference_or_training=False,pilot_sha256=hashlib.sha256((OUT/'pilot_48.jsonl').read_bytes()).hexdigest())
    writej(OUT/'validation/structure.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='static_guardrail_checks'},ensure_ascii=False,indent=2))
    if errors:raise SystemExit(1)


if __name__=='__main__':main()
