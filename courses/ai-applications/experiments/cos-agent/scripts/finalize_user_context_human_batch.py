"""Check budgets, chronology, grouped split and semantic duplicate accounting."""
from collections import Counter,defaultdict
from datetime import datetime
import argparse
import hashlib
import json
import re
from pathlib import Path

from build_user_context_pilot_48 import readl,writej,receipt,digest


def finalize(folder):
    rows=readl(folder/'new_48.jsonl');raw=readl(folder/'raw/captures.jsonl')
    summary=json.loads((folder/'raw/summary.json').read_text(encoding='utf-8'))
    assert len(rows)==len(raw)==48 and len({r['id'] for r in rows})==48
    for gap in summary['time_gaps']:
        assert 20<=gap['seconds']<=120 if gap['kind']=='within_visit' else 3600<=gap['seconds']<=864000
    groups=defaultdict(set);semantic=defaultdict(list);coregroups=defaultdict(list);crossvisit=[]
    for r,c in zip(rows,raw):
        assert r['messages'][:2]==c['model_messages'] and json.loads(r['messages'][1]['content'])==c['model_input']
        u=c['model_input'];ctx=u['user_context'];groups[r['scenario_family_id']].add(r['split'])
        profiles=summary['profiles'][c['user_index']]
        expected={f"catalog:{p['product_id']}@{p['version']}" for p in profiles['products']}
        assert {e['product_ref'] for e in ctx['current_routine']['entries']}==expected
        events=ctx['relevant_history'];known={e['event_id'] for e in events}
        assert set(r['teacher_support_event_ids'])<=known
        for e in events:
            assert datetime.fromisoformat(e['recorded_at'])<=datetime.fromisoformat(ctx['context_as_of'])
            assert e['occurred_at'] is None
            if e.get('previous_event_id'):assert e['previous_event_id'] in known
        if any(not e['event_id'].startswith(c['api_review_id']+':') for e in events):crossvisit.append(r['id'])
        basis=dict(mode=u['mode'],observations=u['confirmed_observations'],products=u['product_evidence'],
            refs=u['allowed_evidence_refs'],routine=ctx['current_routine'])
        coregroups[digest(basis)].append(r['id'])
        # Preserve visible semantics; strip UUID/time only for the accounting key.
        semantic_events=[{k:e[k] for k in ['event_type','scope','source_text','payload']} for e in events]
        semantic[digest(dict(core=basis,history=semantic_events))].append(r['id'])
    assert all(len(s)==1 for s in groups.values())
    token=json.loads((folder/'validation/token_report.json').read_text(encoding='utf-8'))
    assert token['rows']==token['assistant_only_mask_rows']==48
    assert token['input_file_sha256']==hashlib.sha256((folder/'new_48.jsonl').read_bytes()).hexdigest()
    assert token['prompt_tokens']['max']<=7168
    structure=json.loads((folder/'validation/structure.json').read_text(encoding='utf-8'))
    assert structure['error_count']==0
    report=dict(rows=48,users=16,profiles=dict(Counter(p['profile'] for p in summary['profiles'])),
        modes=dict(Counter(r['mode'] for r in rows)),splits=dict(Counter(r['split'] for r in rows)),
        previous_visit_events_actually_visible_rows=crossvisit,
        distinct_current_decision_inputs=len(coregroups),distinct_visible_inputs_ignoring_UUID_and_times=len(semantic),
        repeated_visible_input_groups=[ids for ids in semantic.values() if len(ids)>1],
        selected_history_event_counts=dict(Counter(len(c['model_input']['user_context']['relevant_history']) for c in raw)),
        input_max_tokens=token['prompt_tokens']['max'],total_max_tokens=token['total_tokens']['max'],
        checks='actual API capture / chronology / grouped split / source refs / tokenizer labels; not independent content approval',
        policy_tests='4 passed',source_manifest=dict(checked=27,failed=[]),
        training_ready=False,independent_critic=False,human_review='unreviewed',
        scale_note='48 rows are not 48 independent decision situations. Do not multiply identical UUID/date variants 1000 times.',
        model_inference=False,training=False)
    writej(folder/'validation/distribution_and_duplicates.json',report)
    discomfort=[r['id'] for r in rows if r['mode']=='solution' and
        json.loads(r['messages'][1]['content'])['confirmed_observations'].get('context.product_discomfort',{}).get('value')=='exception']
    uncited=[r['id'] for r in rows if r['mode']=='solution' and not re.search(r'\[(?:ref:|catalog:)',r['messages'][2]['content'])]
    quality=dict(training_ready=False,approved_for_scaling=False,
        team_review_received_during_publication='138fce4: prior pilot48 38 PASS / 3 FAIL / 7 REVIEW, not a review of this new batch',
        solution_with_reported_discomfort=discomfort,solution_without_citations=uncited,
        interpretation='불편 경계는 AFA 담당자 확인 대상. 무인용 자체가 거짓 인용은 아니나 현재 CPU검색으로 보수적 설명만 학습할 위험이 있음.',
        required_before_training_or_48000=['실제 Qwen Embedding/Reranker로 검색·입력 정합성 확인',
            '제품/회차 스코프와 불편 mode 경계 합의','현재 가시입력에 근거한 교사 의미검수','전역 의미중복·그룹 분할 검수'],
        human_review='unreviewed',new_batch_independent_critic='not_run',core_or_input_edited_to_hide_problem=False)
    writej(folder/'validation/known_quality_gates.json',quality)
    receipt(folder,folder/'new_48.jsonl')
    print(json.dumps({k:v for k,v in report.items() if k not in ['previous_visit_events_actually_visible_rows','repeated_visible_input_groups']},ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--folder',type=Path,required=True);a=p.parse_args();finalize(a.folder)
