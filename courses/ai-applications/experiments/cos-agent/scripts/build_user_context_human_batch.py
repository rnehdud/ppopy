"""Package 48 real API captures plus separately authored Korean teachers.

The old48 file is read-only. Default data_only contains the NEW48, not96.
No model calls and no automatic author/critic/human approval.
"""
from collections import Counter
from copy import deepcopy
import argparse
import hashlib
import json
from pathlib import Path
import sys

COS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(COS))
from build_user_context_pilot_48 import readl,writej,writel,digest,review_files,receipt
from beauty_agent.v3_contracts import SLMRequest,SLMResponse
from beauty_agent.slm.context_contract import ContextSLMRequest
from beauty_agent.slm.user_context_messages import build_user_context_messages
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.slm._citations import extract_citations
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail


def build(folder):
    oldpath=COS/'data/qlora/v3/user_context_pilot_48_20261202/pilot_48.jsonl'
    old=readl(oldpath);before_hash=hashlib.sha256(oldpath.read_bytes()).hexdigest()
    raw=readl(folder/'raw/captures.jsonl')
    summary=json.loads((folder/'raw/summary.json').read_text(encoding='utf-8'))
    teachers=json.loads((folder/'teachers_48.json').read_text(encoding='utf-8'))
    assert len(raw)==len(teachers)==48 and [r['id'] for r in raw]==[t['capture_id'] for t in teachers]
    seed=summary['seed'];rows=[];reviews=[]
    corpus={c['evidence_ref']:c for c in readl(COS/'data/rag/chunks.jsonl')}
    for capture,teacher in zip(raw,teachers):
        u=capture['model_input'];mode=u['mode'];ctx=u['user_context']
        core=SLMRequest.model_validate(capture['core_request'])
        assert json.loads(build_messages(core)[1]['content'])=={k:v for k,v in u.items() if k!='user_context'}
        # SQLite sorts mapping keys in the diagnostic projection. Preserve the
        # exact wire JSON order from model_messages instead of reordering it.
        wire_user=json.loads(capture['model_messages'][1]['content'])
        assert wire_user==u
        assert capture['model_messages']==build_user_context_messages(ContextSLMRequest.model_validate(wire_user))
        assert all(c==corpus[c['evidence_ref']] for c in u['rag_chunks'])
        headings=['핵심 안내','근거 및 이유','확인이 필요한 한계'] if mode=='solution' else ['개별 권고 보류 안내','필요한 다음 단계']
        assert len(headings)==len(teacher['sections'])
        answer='\n\n'.join('### '+h+'\n'+v for h,v in zip(headings,teacher['sections']))
        refs=extract_citations(answer)
        guard=HardSafetyGuardrail().validate(core,SLMResponse(mode=mode,content=answer,cited_evidence_refs=refs))
        assert guard.passed,(capture['id'],guard.flags)
        selected={e['event_id'] for e in ctx['relevant_history']}
        support_ids=[ctx['relevant_history'][i]['event_id'] for i in teacher['support_event_indices']]
        assert set(support_ids)<=selected,'Teacher uses an event not actually delivered'
        assert support_ids,'At least one visible user fact must support the teacher'
        assert all(e['event_type']!='recommendation_presented' for e in ctx['relevant_history'])
        assert len(selected)<=8
        identifier=f"ctx-human-{seed}-{capture['id'][-4:]}"
        family=f"human-{seed}-user-{capture['user_index']:02d}"
        row=dict(id=identifier,scenario_id=identifier+'-scenario',scenario_family_id=family,group_id=family,
            split='val_internal' if capture['user_index'] in {5,14} else 'train',mode=mode,
            domains=sorted(set({'cleanser':'cleansing','moisturizer':'moisturizing','sunscreen':'sun_protection'}[v] for v in capture['catalog_roles'])),
            allowed_evidence_refs=u['allowed_evidence_refs'],distractor_refs=u['distractor_refs'],
            chunk_origins={c['evidence_ref']:'reference_excerpt' for c in u['rag_chunks']},
            runtime_invariants=dict(mode='development_preview',production_enabled=False,requires_approval=True,saved=False),
            provenance=dict(source_origin='new_synthetic',human_review='unreviewed',critic_status='unreviewed',
                creation_method='actual_synthetic_development_API_capture_plus_authored_teacher',
                generator_model='Codex current session (exact model identifier not exposed)',critic_model=None,
                simulation_seed=seed,source_capture_id=capture['id'],source_user_index=capture['user_index'],
                real_model_inference=False,mode_assignment='unchanged_actual_AFA_runtime'),
            teacher_support_event_ids=support_ids,teacher_claim_connection=teacher['reason'],
            review_flags=teacher.get('flags',[]),messages=[*capture['model_messages'],dict(role='assistant',content=answer)])
        rows.append(row)
    writel(folder/'new_48.jsonl',rows);writel(folder/'combined_96.jsonl',old+rows)
    for split,name in [('train','train.jsonl'),('val_internal','val.jsonl')]:writel(folder/'data_only'/name,[r for r in rows if r['split']==split])
    review_files(folder,rows)
    # Equal current decision inputs are deliberate revisit contrasts, not new
    # independent situations. Do not count UUID/date differences as diversity.
    core_hashes=[digest(r['core_request']) for r in raw]
    signatures=Counter(core_hashes)
    info=dict(rows=48,combined_rows=96,seed=seed,users=16,visits_per_user=3,
        modes=dict(Counter(r['mode'] for r in rows)),splits=dict(Counter(r['split'] for r in rows)),
        existing48_sha256=before_hash,new48_sha256=hashlib.sha256((folder/'new_48.jsonl').read_bytes()).hexdigest(),
        unique_current_core_requests=len(signatures),repeated_current_core_rows=sum(v-1 for v in signatures.values()),
        profile_counts=dict(Counter(p['profile'] for p in summary['profiles'])),
        data_only_scope='NEW48 only; combined96 is a separate preview file',
        source_origin='new_synthetic',human_review='unreviewed',critic_status='unreviewed',training_ready=False,
        limitations=['CPU default RAG and HTTP mock only; not Qwen inference or clinical validation.',
            'Simulation profiles/stage/whole DB are not extra model input facts.',
            'Designed profile coverage is not a population probability distribution.',
            'Some repeated current inputs are revisit contrasts;48 rows do not mean48 independent situation types.',
            'No48000 generation/QLoRA/hosting started. Scale only after content review and semantic deduplication.',
            'User-group split excludes record leakage, not proof of unseen archetype generalization.'])
    writej(folder/'data_only/dataset_info.json',info)
    text=['신규48턴 · 실제 전달된 모델 입력과 교사 답변 · 전건 미검수']
    for r in rows:text.extend([r['id'],json.dumps(json.loads(r['messages'][1]['content']),ensure_ascii=False,indent=2),
        r['messages'][2]['content'],'근거 연결: '+r['teacher_claim_connection'],'지원 이벤트: '+json.dumps(r['teacher_support_event_ids'])])
    (folder/'review_48.txt').write_text('\n\n'.join(text)+'\n',encoding='utf-8',newline='\n')
    assert hashlib.sha256(oldpath.read_bytes()).hexdigest()==before_hash
    writej(folder/'validation/structure.json',dict(passed=True,error_count=0,rows=48,
        unchanged_model_inputs=48,unchanged_existing48=True,original_contract_and_static_guardrail_checked=True,
        teacher_support_ids_all_present=True,source_corpus_exact_match=True,human_review='unreviewed',critic_status='unreviewed'))
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--folder',type=Path,required=True);a=p.parse_args();build(a.folder)
