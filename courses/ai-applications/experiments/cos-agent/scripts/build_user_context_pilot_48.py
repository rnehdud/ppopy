"""Package corrected authored24 + API-captured24; never generate model answers.

Run the API simulator once and copy only its non-secret capture/summary to raw/.
Teachers are separately authored review drafts. The source API JSON is immutable.
"""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

COS=Path(__file__).resolve().parents[1]
OUT=COS/'data/qlora/v3/user_context_pilot_48_20261202'
OLD=COS/'data/qlora/v3/user_context_pilot_24_20261201'


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def readl(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def writel(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in rows),encoding='utf-8',newline='\n')


def writej(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')


def review_files(folder,rows):
    requests=[]
    for row in rows:
        user=json.loads(row['messages'][1]['content'])
        requests.append(dict(id=row['id'],input_sha256=digest(user),content_sha256=digest(row['messages']),
            split=row['split'],messages=row['messages'],review_status='unreviewed',human_review='unreviewed',
            review_focus=['입력에 없는 사실 추가','제품·회차·시간·부위 범위','선택≠수행','답변 변경≠증상 변화',
                          '부분 이력과 unknown 유지','인용 원문 정합성','HOLD 행동 안내 금지'],
            known_review_flags=row.get('review_flags',[])))
    writel(folder/'critic_requests.jsonl',requests)
    with (folder/'human_review.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.writer(stream,lineterminator='\n')
        writer.writerow(['id','input_sha256','content_sha256','verdict','reviewer','notes'])
        for r in requests:writer.writerow([r['id'],r['input_sha256'],r['content_sha256'],'unreviewed','',''])
    return requests


def receipt(folder,pilot):
    writej(folder/'artifact_receipt.json',dict(pilot_sha256=hashlib.sha256(pilot.read_bytes()).hexdigest(),
        receipt_scope='현재 파일 무결성. 과거 검수 판정의 재사용을 뜻하지 않음.',
        files={p.relative_to(folder).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(folder.rglob('*')) if p.is_file() and p.name!='artifact_receipt.json'}))


def main():
    old=readl(OLD/'pilot_24.jsonl')
    raw=readl(OUT/'raw/api_captures_24.jsonl')
    teachers=json.loads((OUT/'teachers_api_24.json').read_text(encoding='utf-8'))
    assert len(old)==len(raw)==len(teachers)==24
    assert [r['id'] for r in raw]==[r['id'] for r in teachers]
    rows=[]
    for capture,teacher in zip(raw,teachers):
        model_input=capture['model_input'];mode=model_input['mode']
        headings=['핵심 안내','근거 및 이유','확인이 필요한 한계'] if mode=='solution' else ['개별 권고 보류 안내','필요한 다음 단계']
        assert len(headings)==len(teacher['sections'])
        answer='\n\n'.join('### '+h+'\n'+t for h,t in zip(headings,teacher['sections']))
        family=f"api-user-{capture['user_index']:02d}"
        rows.append(dict(id=capture['id'],scenario_id=capture['id']+'-scenario',scenario_family_id=family,group_id=family,
            split='val_internal' if capture['user_index'] in {2,7} else 'train',mode=mode,
            domains=[{'cleanser':'cleansing','moisturizer':'moisturizing','sunscreen':'sun_protection'}[capture['catalog_role']]],
            pilot_bucket=capture['stage'],allowed_evidence_refs=model_input['allowed_evidence_refs'],
            distractor_refs=model_input['distractor_refs'],
            chunk_origins={c['evidence_ref']:'reference_excerpt' for c in model_input['rag_chunks']},
            runtime_invariants=dict(mode='development_preview',production_enabled=False,requires_approval=True,saved=False),
            provenance=dict(source_origin='new_synthetic',human_review='unreviewed',critic_status='unreviewed',
                generator_model='Codex (current session; exact model identifier not exposed)',critic_model=None,
                creation_method='actual_development_API_AFA_offline_RAG_capture_plus_authored_teacher',
                input_capture_id=capture['id'],mode_assignment='unchanged_actual_AFA_runtime',
                real_model_inference=False,clock_kind='explicit_synthetic_record_clock'),
            review_flags=teacher['flags'],teacher_claim_connection=teacher['reason'],
            messages=[*capture['model_messages'],dict(role='assistant',content=answer)]))
    combined=old+rows
    writel(OUT/'api_24.jsonl',rows);writel(OUT/'pilot_48.jsonl',combined)
    (OUT/'data_only').mkdir(exist_ok=True)
    for split,name in [('train','train.jsonl'),('val_internal','val.jsonl')]:
        writel(OUT/'data_only'/name,[r for r in combined if r['split']==split])
    info=dict(name='무날씨 사용자 문맥 파일럿 48턴',rows=48,corrected_authored_rows=24,new_API_rows=24,
        modes=dict(Counter(r['mode'] for r in combined)),splits=dict(Counter(r['split'] for r in combined)),
        new_API_stages=dict(Counter(r['pilot_bucket'] for r in rows)),
        split_note='기존 20/4 유지 + 새 API 사용자 8명 중 2명 전체를 검증으로 분리. 38/10이며 90/10이라고 주장하지 않음.',
        source_origin='new_synthetic',human_review='unreviewed',critic_status='unreviewed',training_ready=False,
        production_enabled=False,training_executed=False,model_inference_executed=False,
        input_fields=['mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs','user_context'],
        limitations=['48행은 독립 학습 예제이며 한 요청의 48개 과거 턴이 아님.',
            '기존 24는 직접 합성, 새 24 입력은 실제 개발 API와 원본 AFA/CPU 기본 검색 결과.',
            'HTTP 생성 모델은 캡처용 모의 응답. 그 응답은 정답도 다음 요청의 과거 답변도 아님.',
            '모든 교사 답변은 Codex가 작성한 미검수 초안. 별도 모델 검수·사람 승인·학습 미실행.',
            '평탄 슬롯의 제품/회차 범위 손실과 기본 검색의 관련성 한계는 raw 및 flags에 남김.',
            '의미 검수·AFA 담당자 확인 전 학습 투입하지 않음. 카탈로그 속성은 미검증 상태 유지.'],
        files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((OUT/'data_only').glob('*.jsonl'))})
    writej(OUT/'data_only/dataset_info.json',info)
    requests=review_files(OUT,combined)
    review_files(OLD,old)
    old_by_id={r['id']:r for r in readl(OLD/'review_requests.jsonl')}
    old_critic={r['id']:r for r in readl(OLD/'reviews/gemini_cross_model_critic_24.jsonl')}
    revisions=[]
    for r in old:
        previous=old_critic[r['id']]
        revisions.append(dict(id=r['id'],previous_critic_verdict=previous.get('verdict'),
            previous_critic_hash=previous.get('content_sha256'),content_sha256=digest(r['messages']),
            input_sha256=digest(json.loads(r['messages'][1]['content'])),new_review_status='unreviewed',
            prior_PASS_transferred=False,teacher_connection=old_by_id[r['id']].get('claims')))
    writej(OUT/'revision_manifest.json',dict(baseline_commit='3eb1d753db5192a2759563d78c9575a3018d0ad9',
        original_pilot_sha256='69e266739b2dd5cc1d26cb0208e3c58d84f159254ab0438459af92693945dd98',
        reason='팀원 1 FAIL/5 REVIEW 조치 및 24행 전부 선택·루틴 출처 보강/공유 프롬프트 동기화',rows=revisions,
        immutable_review_paths=['../user_context_pilot_24_20261201/reviews/gemini_cross_model_critic_24.jsonl',
                                '../user_context_pilot_24_20261201/reviews/gemini_cross_model_critic_24_summary.md']))
    text=['무날씨 사용자 문맥 48턴 · raw 검수 자료','전건 unreviewed. 구조 검사 통과는 의미 PASS/사람 승인이 아님.']
    for row,request in zip(combined,requests):
        text.extend([f"\n===== {row['id']} | {row['split']} | {row['mode']} =====",'content_sha256: '+request['content_sha256'],
            'RAW SLM INPUT',json.dumps(json.loads(row['messages'][1]['content']),ensure_ascii=False,indent=2),
            'RAW TEACHER OUTPUT',row['messages'][2]['content'],'RAW 근거와 주장 연결',
            row.get('teacher_claim_connection') or json.dumps(old_by_id[row['id']]['claims'],ensure_ascii=False,indent=2),
            '검토 플래그: '+json.dumps(row.get('review_flags',[]),ensure_ascii=False),'판정: unreviewed'])
    (OUT/'review_48.txt').write_text('\n\n'.join(text)+'\n',encoding='utf-8',newline='\n')
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
