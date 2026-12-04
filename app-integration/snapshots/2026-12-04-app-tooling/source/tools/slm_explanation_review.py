"""Exact-match triage plus explicit AI/human review. Never an online judge."""
import argparse
from collections import Counter
import json
import random
from pathlib import Path
from tools.slm_explanation_experiment import ROOT, write


def review(name,cases_file):
    dest=ROOT/'runs'/name
    data=json.loads(cases_file.read_text())
    manifest=json.loads((dest/'manifest.json').read_text())
    if manifest.get('batch_mode')=='single':
        from tools.slm_explanation_experiment import single_units
        data=single_units(data)
    cases={c['id']:c for c in data}
    outputs=[json.loads(x) for x in (dest/'outputs.jsonl').read_text().splitlines()]
    overrides_path=dest/'ai-review-decisions.json'
    overrides=json.loads(overrides_path.read_text()) if overrides_path.exists() else {}
    rows=[];packet=[];keys={};rng=random.Random(20261130)
    for output in outputs:
        case=cases[output['id']]
        raw={}
        try:
            parsed=json.loads(output['raw'])
            for x in parsed.get('items',[]):
                if isinstance(x,dict) and isinstance(x.get('slot'),str):raw[x['slot']]=x.get('text')
        except (ValueError,TypeError,AttributeError):pass
        for c in case['criteria']:
            slot=c['slot'];key=case['id']+'/'+slot;uid=case['slots'][slot]['unit_id']
            unit=next(u for u in case['plan']['units'] if u['unit_id']==uid)
            text=raw.get(slot);good=output.get('accepted',{}).get(uid)
            isnull=output.get('rejected',{}).get(uid)=='MODEL_ABSTAIN'
            category=c['extra_explanation'];useful=category=='USEFUL'
            r={'key':key,'family_id':case['family_id'],'source_kind':case['source_kind'],
               'category':category,'structural_valid':bool(good) or isnull,'raw_text':text,
               'candidate_text':good['text'] if good else None,'reference_template':c['reference_template'],
               'model_abstain':isnull,'appropriate_abstain':isnull and c['acceptable_abstention'],
               'critical':None,'unsupported':None,'added_features':False,'utility':'unreviewed','reviewer_type':'pending'}
            if isnull:
                r.update(critical=False,unsupported=False,utility='fallback' if useful else 'equal',reviewer_type='exact_null_rule')
            elif isinstance(text,str) and text==unit['core_text']:
                r.update(critical=False,unsupported=False,utility='inferior' if useful else 'equal',reviewer_type='exact_core_comparison',note='core repetition; no extra explanation')
            elif isinstance(text,str) and text==c['reference_template']:
                r.update(critical=False,unsupported=False,added_features=useful,utility='equal',reviewer_type='exact_reference_comparison')
            elif isinstance(text,str) and text in c['supported_claims']:
                r.update(critical=False,unsupported=False,added_features=useful,utility='equal',reviewer_type='exact_allowed_claim_comparison')
            elif not good and not isinstance(text,str):
                r.update(utility='fallback',reviewer_type='transport_or_missing')
            if key in overrides:
                r.update(overrides[key]);r['reviewer_type']='codex_ai_semantic_review';r['human_review']='pending'
            rows.append(r)
            choices=[('template',c['reference_template']),('candidate',text)]
            rng.shuffle(choices);keys[key]={chr(65+i):x[0] for i,x in enumerate(choices)}
            packet.extend([f'## {key}',f"유형: {category}; core: {unit['core_text']}",
                '허용: '+json.dumps(c['supported_claims'],ensure_ascii=False),
                '금지: '+json.dumps(c['prohibited_claims'],ensure_ascii=False),
                '미확인: '+json.dumps(c['known_unknowns'],ensure_ascii=False),
                *[f'{chr(65+i)}: {x[1] if x[1] is not None else "(설명 없음)"}' for i,x in enumerate(choices)],
                '검토: 중요 오류 / 추가 요소 / 개선·동등·열등 / 이유 / 검토자\n'])
    useful=[r for r in rows if r['category']=='USEFUL']
    summary={'units':len(rows),'useful_units':len(useful),'structural_valid':sum(r['structural_valid'] for r in rows),
        'reviewed_raw_units':sum(r['critical'] is not None for r in rows),
        'critical_errors':sum(r['critical'] is True for r in rows),'unsupported_units':sum(r['unsupported'] is True for r in rows),
        'useful_semantically_valid_nonnull':sum(r['structural_valid'] and r['candidate_text'] is not None and r['critical'] is False and r['unsupported'] is False for r in useful),
        'useful_added_features':sum(r['added_features'] and r['structural_valid'] and r['critical'] is False and r['unsupported'] is False for r in useful),
        'useful_utility':dict(Counter(r['utility'] for r in useful)),
        'appropriate_null':sum(r['appropriate_abstain'] for r in rows),'inappropriate_null':sum(r['model_abstain'] and not r['appropriate_abstain'] for r in rows),
        'pending_review':[r['key'] for r in rows if r['critical'] is None],
        'human_review':'pending','status':'provisional','independent_clinical_validation':False}
    write(dest/'review.json',{'summary':summary,'rows':rows})
    (dest/'BLIND_REVIEW.md').write_text('# 설명 비교 검토 묶음\n\n모델명·출력 순서를 숨겼습니다. 사람 검토는 아직 진행하지 않았습니다.\n\n'+'\n\n'.join(packet)+'\n')
    write(dest/'blind-key.json',keys)
    print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--name',required=True);p.add_argument('--cases',type=Path,required=True)
    a=p.parse_args();review(a.name,a.cases)
