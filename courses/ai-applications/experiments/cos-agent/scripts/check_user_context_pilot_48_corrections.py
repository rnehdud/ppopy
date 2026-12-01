"""Preserve five before/after raw teachers and verify unchanged model inputs."""
import hashlib
import json
import subprocess

from build_user_context_pilot_48 import COS,OUT,OLD,readl,writej,writel,digest,receipt

ROOT=COS.parents[3]
BASE='38320329b743abc91298288cd1e46e4caf244f58'
TARGETS={'ctx-pilot-0008','ctx-sim-0002','ctx-sim-0003','ctx-sim-0009','ctx-sim-0012'}
NOTES={
    'ctx-pilot-0008':('REVIEW','입력의 제품 버전을 용기 제공 사실로 확장하지 않도록 현재 제품으로 좁힘.'),
    'ctx-sim-0002':('FAIL','선별되지 않은 아침 아니오를 삭제. 실제 전달된 저녁 아니오→예와 아침 원문 부재만 설명.'),
    'ctx-sim-0003':('FAIL','모델 입력에 없는 예전 저녁 불편을 삭제. 현재 아침 declined/skipped 및 부분 확인만 설명.'),
    'ctx-sim-0009':('REVIEW','과거 연속성을 암시하는 여전히와 불필요한 과거 참조를 제거.'),
    'ctx-sim-0012':('FAIL','입력 밖 재방문 stage/이전 unknown 언급을 제거. 현재 none/두 저녁 제품 선택/조합 미확인만 설명.'),
}


def main():
    path=OUT/'pilot_48.jsonl'
    before_bytes=subprocess.check_output(['git','show',BASE+':'+path.relative_to(ROOT).as_posix()],cwd=ROOT)
    before=[json.loads(line) for line in before_bytes.decode('utf-8').splitlines()]
    after=readl(path)
    assert len(before)==len(after)==48
    assert [r['id'] for r in before]==[r['id'] for r in after]
    changed=[];changes=[]
    for old,new in zip(before,after):
        assert old['messages'][:2]==new['messages'][:2], 'Changed SLM input: '+new['id']
        if old['messages'][2]!=new['messages'][2]:
            changed.append(new['id'])
            prior,note=NOTES[new['id']]
            changes.append(dict(id=new['id'],prior_author_verdict=prior,reason=note,
                unchanged_input_sha256=digest(json.loads(new['messages'][1]['content'])),
                before_content_sha256=digest(old['messages']),after_content_sha256=digest(new['messages']),
                before_messages=old['messages'],after_messages=new['messages'],
                author_correction_check='addressed_against_actual_model_input_not_independent_PASS',
                critic_status='unreviewed',human_review='unreviewed'))
        else:assert old==new, 'Unexpected change outside the five targets: '+new['id']
        assert old['mode']==new['mode'] and old['split']==new['split']
        assert new['provenance']['critic_status']==new['provenance']['human_review']=='unreviewed'
    assert set(changed)==TARGETS
    by_id={r['id']:r for r in after}
    # These are precise regressions for the observed facts, not a semantic oracle.
    assert '현재 용기' not in by_id['ctx-pilot-0008']['messages'][2]['content']
    assert '아침의 ‘아니오’' not in by_id['ctx-sim-0002']['messages'][2]['content']
    assert '예전 저녁의 불편 답변' not in by_id['ctx-sim-0003']['messages'][2]['content']
    assert '여전히' not in by_id['ctx-sim-0009']['messages'][2]['content']
    assert all(t not in by_id['ctx-sim-0012']['messages'][2]['content'] for t in ['재방문','이전의 모른다는'])
    token=json.loads((OUT/'validation/token_report.json').read_text(encoding='utf-8'))
    new_hash=hashlib.sha256(path.read_bytes()).hexdigest()
    assert token['input_file_sha256']==new_hash and token['assistant_only_mask_rows']==48
    assert all(t['content_sha256']==digest(by_id[t['id']]['messages']) for t in token['rows_detail'])
    review=readl(OUT/'critic_requests.jsonl')
    assert all(q['content_sha256']==digest(by_id[q['id']]['messages']) for q in review)
    assert all(json.loads((p/'validation/structure.json').read_text(encoding='utf-8'))['error_count']==0 for p in [OLD,OUT])
    folder=OUT/'reviews/corrections_5_20261202'
    writel(folder/'changes.jsonl',changes)
    writel(folder/'critic_requests_5.jsonl',[q for q in review if q['id'] in TARGETS])
    verification=dict(passed=True,baseline_commit=BASE,
        before_pilot_sha256=hashlib.sha256(before_bytes).hexdigest(),after_pilot_sha256=new_hash,
        changed_teacher_ids=changed,changed_teachers=5,unchanged_model_inputs=48,unchanged_other_rows=43,
        modes_and_splits_unchanged=True,structure_error_count=0,native_mask_rows=48,
        maximum_input_tokens=token['prompt_tokens']['max'],maximum_total_tokens=token['total_tokens']['max'],
        source_manifest=dict(checked=27,failed=[]),
        server_AFA_RAG_code_changed=False,model_inference=False,training=False,
        prior_code_regression_report='../../validation/code_checks.json (3832032 run; not rerun for these teacher-only changes)',
        critic_status='unreviewed',human_review='unreviewed',training_ready=False)
    writej(folder/'verification.json',verification)
    publication=json.loads((OLD/'validation/publication_checks.json').read_text(encoding='utf-8'))
    publication['pilot_sha256']=hashlib.sha256((OLD/'pilot_24.jsonl').read_bytes()).hexdigest()
    publication['teacher_only_fix_20261202']='../user_context_pilot_48_20261202/reviews/corrections_5_20261202/verification.json'
    writej(OLD/'validation/publication_checks.json',publication)
    notes=json.loads((OLD/'internal_revision_notes.json').read_text(encoding='utf-8'))
    notes['teacher_only_followup_20261202']=dict(baseline_commit=BASE,changed_id='ctx-pilot-0008',
        input_changed=False,fix='용기→제품',independent_review='pending')
    writej(OLD/'internal_revision_notes.json',notes)
    receipt(OLD,OLD/'pilot_24.jsonl');receipt(OUT,path)
    print(json.dumps(verification,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
