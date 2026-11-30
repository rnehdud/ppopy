"""Rebuild candidate data only; preserve core, sources and historical approvals."""
from __future__ import annotations
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

sys.dont_write_bytecode = True
COS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(COS), str(COS/'scripts')]
from beauty_agent.v3_contracts import SLMRequest, SLMResponse
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from validate_qlora_dataset import compute_row_content_sha256

DEST = COS/'data/qlora/v3/current_contract_6200_20261130'
SOURCE_REF = '04c79eb22894f3352454fe0f21baca6d26c4d364'


def load(path):
    return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]


def write(path, obj, *, jsonl=False):
    path.parent.mkdir(parents=True,exist_ok=True)
    value=''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in obj) if jsonl else json.dumps(obj,ensure_ascii=False,indent=2)+'\n'
    path.write_text(value,encoding='utf-8',newline='\n')


def hash_obj(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def content_hash(row):
    return compute_row_content_sha256(SLMRequest.model_validate_json(row['messages'][1]['content']),row['messages'][2]['content'],
        card_ids=row.get('card_ids',[]),chunk_origins=row.get('chunk_origins',{}),
        is_hard_negative=row.get('is_hard_negative'),hard_negative_type=row.get('hard_negative_type'))


def legacy_hash(row):
    user=SLMRequest.model_validate_json(row['messages'][1]['content']).model_dump(mode='json')
    assert user.pop('reference_question') is None
    payload=dict(user=user,assistant=row['messages'][2]['content'],card_ids=sorted(row.get('card_ids') or []),
        chunk_origins=row.get('chunk_origins') or {},is_hard_negative=row.get('is_hard_negative'),hard_negative_type=row.get('hard_negative_type'))
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def replace_core(answer, core):
    first,rest=answer.split('\n\n### 근거 및 이유\n',1)
    assert first.startswith('### 핵심 안내\n')
    return '### 핵심 안내\n'+core+'\n\n### 근거 및 이유\n'+rest


def repair(row, scopes):
    r=deepcopy(row);rid=r['id'];answer=r['messages'][2]['content'];q=json.loads(r['messages'][1]['content']);reason=None
    if rid=='syn-sol-0742':
        reason='연구의 표시/측정 비교를 현재 제품 확인 주장과 구분하고 미제공 보유품을 단정하지 않아요.'
        answer=answer.replace('연구에서는 pH 관련 다양한 표시와 측정 결과를 따로 확인했어요. [ref:cleansing-018].',
            '연구 표본에는 pH 표시 문구와 실험실 측정값이 서로 다른 사례가 있어요. [ref:cleansing-018]')
        answer=answer.replace('현재 세정제의 정확한 pH는 unknown이에요.',
            '이 문헌만으로 개별 제품의 pH를 확정할 수 없어 unknown으로 남겨요.')
        r['provenance'].update(critic_status='unreviewed',critic_model=None,human_review='unreviewed')
    elif rid in scopes['A-purpose']:
        reason='별도 세안제의 표시를 원래 젤의 용도 식별에 사용하지 않아요.'
        answer=answer.replace('세정용 젤을 보습 수면팩으로 남기는 용도로 바꾸지 않아요.',
            '원래 젤의 용도와 마무리 표시를 확인하기 전에는 수면팩으로 남기는 사용법을 정하지 않아요.')
    elif rid in scopes['A-ingredient']:
        reason='성분명이 없는 원질문을 음이온성 성분으로 좁히지 않아요.'
        answer=answer.replace('복합 배합의 모든 감촉이 음이온성 한 성분 때문이라고 단정하지 않아요.',
            '복합 배합의 감촉을 한 성분만으로 설명하지 않아요.')
    elif rid in scopes['A-body']:
        reason='미제공 음이온성 성분을 전제하지 않고 원질문의 바디 세정제 범위를 유지해요.'
        answer=answer.replace('바디 제품의 음이온성 성분표만 보고 얼굴 사용을 허용하지 않아요.',
            '바디 세정제의 성분 정보만으로 얼굴 사용을 허용하지 않아요.')
    elif rid in scopes['B-timing']:
        reason='공통 출발 전 도입부를 실제 제형/노출 단계의 분기에 맞춰 좁혀요.'
        o=q['confirmed_observations'];a=o['context.spray']['value'];b=o['context.timing']['value']
        a_map={
            '비교대상 A: 국내 펌프 분무제를 얼굴에 바로 뿌리려 해요.':'A는 펌프 모양만 보고 얼굴 직접 분사를 정하지 말고 실제 표시의 사용 경로를 대조해요.',
            '비교대상 A: 펌프지만 로션인지 분무형인지는 몰라요.':'A의 펌프 제품은 실제 제형이 미상이므로 분무형 사용법부터 확정하지 않아요.',
            '비교대상 A: 펌프 로션과 펌프 분무제가 각각 있어요.':'A의 펌프 로션과 펌프 분무제는 사용 경로를 각각 살펴요.',
            '비교대상 A: 몸에 뿌리던 국내 분무제를 얼굴에 쓰려 해요.':'A는 몸에 쓰던 분무제라는 이유로 얼굴에도 같은 경로를 허용하지 않아요.',
            '비교대상 A: 국내 비고압 분무제를 손에 덜어 쓸 계획이에요.':'A의 손에 덜어 쓸 계획과 실제 고른 도포의 완료 여부는 구분해요.'}
        b_map={
            '비교대상 B: 밖에서 얼굴만 바르고 목은 놓쳤어요.':'B는 이미 야외에 있고 목을 놓친 상태예요. 얼굴 기록으로 목까지 완료 처리하지 않아요.',
            '비교대상 B: 실내 예정이었다가 오후 야외 일정이 생겼어요.':'B는 바뀐 야외 일정의 노출 부위를 따로 정리해요. A의 경로 확인이 B의 도포 완료를 뜻하지는 않아요.',
            '비교대상 B: 바른 시점이 기억나지 않지만 외출은 계속돼요.':'B의 도포 시점은 미상으로 남겨요. 계속되는 외출에서 필요한 확인을 과거 완료 기록으로 대신하지 않아요.',
            '비교대상 B: 도포는 마쳤지만 이후 땀 흘리는 활동이 예정돼요.':'B는 도포를 마친 기록과 이후 땀 흘릴 활동을 나눠 봐요. 처음 바른 층이 계속 유지된다고 하지 않아요.'}
        answer=replace_core(answer,a_map[a]+' '+b_map[b])
        slot=o['method.user_question'];old='분사형을 준비하는 외출에서 경로 확인과 출발 전 준비 순서를 함께 정하기'
        assert old in slot['value'];slot['value']=slot['value'].replace(old,'제품의 사용 경로와 현재 노출 단계에 맞는 확인 순서를 함께 정하기')
    elif rid in scopes['C-lotion']:
        reason='확인된 비분무 로션 분기를 앞세우고 에어로졸 경로를 현재 적용 조건으로 말하지 않아요.'
        o=q['confirmed_observations'];b=o['context.water']['value']
        b_map={
            '비교대상 B: 현재 용기에서 내수성 표시를 확인했어요.':'B의 내수성 표시와 A의 로션 제형을 같은 제품의 자료로 합치지 않아요.',
            '비교대상 B: 내수성 표시는 집에 둔 다른 버전에만 있어요.':'B의 다른 버전 표시를 현재 용기에도 있다고 옮기지 않아요.',
            '비교대상 B: 현재 내수성 표시는 읽을 수 없어요.':'B의 현재 내수성은 미확인으로 남겨요. A의 제형 선택으로 그 정보를 채우지 않아요.',
            '비교대상 B: 물에 강하다는 광고만 보았어요.':'B의 물에 강하다는 광고만으로 현재 용기의 내수성 표시를 확정하지 않아요.',
            '비교대상 B: 물에서 나와 수건으로 닦은 뒤 다시 밖에 나갈 계획이에요.':'B는 물놀이와 수건 사용 뒤의 단계를 따로 살펴요. A의 로션 선택이 이후 덧바름 확인을 대신하지 않아요.'}
        answer=replace_core(answer,'A는 비분무 로션이므로 에어로졸의 분사·흡입 조건을 현재 사용 지시로 옮기지 않아요. '+b_map[b])
        slot=o['method.user_question'];old='물놀이에 가져갈 분사 제품에서 내수성과 노출 경로를 함께 점검하기'
        assert old in slot['value'];slot['value']=slot['value'].replace(old,'물놀이 준비에서 제형과 내수성 표시를 따로 점검하기')
    if reason:
        assert answer!=row['messages'][2]['content'],rid
    req=SLMRequest.model_validate(q)
    r['messages']=build_messages(req)+[dict(role='assistant',content=answer)]
    return r,reason


def main():
    src={'original900':COS/'data/qlora/v2/qlora_solution_hold_v2.jsonl',
         'additional900':COS/'data/qlora/v2/additional_900_20261126/qlora_solution_hold_additional_900.jsonl',
         'solution400':DEST/'archive/source_400_before.jsonl',
         'additional4000':COS/'data/qlora/v2/additional_4000_20261129/additional_4000.jsonl'}
    source_hashes={k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in src.items()}
    assert source_hashes=={'original900':'1b1d6b3102b77b7ecb82ea431e454d7cab82898f8454d5882437fc5b311197de',
        'additional900':'d1ae911d69cbc73cc750051fa39a81eeb0cb4cf0324b603ede9b97d6f2b83b17',
        'solution400':'e6ace7f7ce6e43256028ea8abef14c924dabdd60358975b10e6fae5f60988943',
        'additional4000':'4d4ff804ef24c6d496877f71cb7d206c1d8d9eb2370b409db0806e50b417bb30'}
    original={k:load(p) for k,p in src.items()}
    old_reviews={x['row_id']:x for p in [COS/'data/qlora/v2/reviews/stage1_critic.jsonl',COS/'data/qlora/v2/additional_900_20261126/reviews/additional_900_critic.jsonl'] for x in load(p)}
    plan=json.loads((DEST/'split_plan.json').read_text(encoding='utf-8'));plan_hash=hashlib.sha256((DEST/'split_plan.json').read_bytes()).hexdigest()
    migration_only_fields={'source','id','expected_rows','reason'}
    assert all(set(x)==migration_only_fields for x in plan['families'])
    scopes={x['finding_id']:set(x['ids']) for x in json.loads((COS/'data/qlora/v2/additional_4000_20261129/reviews/diversity_recheck_v2_20261129/focused_review_scopes.json').read_text(encoding='utf-8'))}
    moves={x['id']:x for x in plan['families']};move_counts=Counter();fixed={};changes=[];split_changes=[];migration=[];pending=[];bindings=[];request41=[]
    guard=HardSafetyGuardrail();seen=set()
    for source,rows in original.items():
        revised=[]
        for old in rows:
            row,reason=repair(old,scopes);rid=row['id'];assert rid not in seen;seen.add(rid)
            if row['scenario_family_id'] in moves:
                spec=moves[row['scenario_family_id']];assert spec['source']==source and old['split']=='train'
                row['split']='val_internal';move_counts[spec['id']]+=1
                split_changes.append(dict(row_id=rid,family=row['scenario_family_id'],group_id=row['group_id'],from_split=old['split'],to_split=row['split'],reason=spec['reason'],old_content_sha256=content_hash(old),new_content_sha256=content_hash(row)))
            if source in ['original900','additional900']:assert row['split']==old['split']
            req=SLMRequest.model_validate_json(row['messages'][1]['content'])
            checked=guard.validate(req,SLMResponse(mode=req.mode,content=row['messages'][2]['content']))
            assert checked.passed,(rid,checked.flags)
            current_hash=content_hash(row)
            if rid in old_reviews:
                previous=old_reviews[rid];assert previous['decision']=='PASS' and previous['content_sha256']==legacy_hash(old)
                if reason is None:
                    assert legacy_hash(row)==previous['content_sha256']
                    assert old['messages'][2]==row['messages'][2]
                    assert json.loads(old['messages'][1]['content'])==json.loads(row['messages'][1]['content'])
                    entry=deepcopy(previous);entry.update(content_sha256=current_hash,legacy_content_sha256=previous['content_sha256'],
                        decision_origin='historical_unchanged_review_schema_hash_migration',new_critic_review=False,
                        migration_proof='legacy payload with only default reference_question:null omitted exactly matches original reviewed hash',
                        source_commit=SOURCE_REF)
                    migration.append(entry)
                else:
                    assert row['provenance']['critic_status']==row['provenance']['human_review']=='unreviewed'
            if row['provenance']['critic_status']=='unreviewed':
                pending.append(dict(row_id=rid,content_sha256=current_hash,source=source,split=row['split'],reason='changed_after_prior_approval' if rid in old_reviews else 'no_external_critic_record',human_review=row['provenance']['human_review']))
            if reason:
                detail=dict(row_id=rid,source=source,reason=reason,raw_before=old,raw_after=row,
                    content_sha256_before=content_hash(old),content_sha256_after=current_hash,old_external_review=old_reviews.get(rid),
                    status='needs_external_recheck_not_approved')
                changes.append(detail)
                request41.append(dict(row_id=rid,content_sha256=current_hash,request=json.loads(row['messages'][1]['content']),assistant=row['messages'][2]['content'],
                    card_ids=row.get('card_ids',[]),chunk_origins=row['chunk_origins'],is_hard_negative=row['is_hard_negative'],hard_negative_type=row['hard_negative_type'],
                    intended_repair=reason,human_review='unreviewed',critic_status='unreviewed'))
            bindings.append(dict(row_id=rid,content_sha256=current_hash,raw_row_sha256=hash_obj(row),source=source,split=row['split'],human_review=row['provenance']['human_review']))
            revised.append(row)
        fixed[source]=revised
    assert move_counts==Counter({x['id']:x['expected_rows'] for x in plan['families']})
    assert len(changes)==41 and len(split_changes)==75 and len(migration)==1799 and len(pending)==4401
    combined=[r for name in ['original900','additional900','solution400','additional4000'] for r in fixed[name]]
    assert len(combined)==len(seen)==6200
    train=[r for r in combined if r['split']=='train'];val=[r for r in combined if r['split']=='val_internal']
    assert (len(train),len(val))==(5426,774)
    for field in ['id','scenario_family_id','group_id']:assert not {r[field] for r in train}&{r[field] for r in val}
    write(DEST/'qlora_solution_hold_6200.jsonl',combined,jsonl=True)
    for name,rows in [('existing_1800',fixed['original900']+fixed['additional900']),('solution_400',fixed['solution400']),('additional_4000',fixed['additional4000'])]:write(DEST/'subsets'/f'{name}.jsonl',rows,jsonl=True)
    write(DEST/'data_only/train.jsonl',train,jsonl=True);write(DEST/'data_only/val.jsonl',val,jsonl=True)
    write(DEST/'reviews/historical_pass_hash_migrated.jsonl',migration,jsonl=True)
    write(DEST/'reviews/pending_4401_index.jsonl',pending,jsonl=True)
    write(DEST/'reviews/recheck_41_requests.jsonl',request41,jsonl=True)
    write(DEST/'changes/answer_input_41_before_after.jsonl',changes,jsonl=True)
    write(DEST/'changes/split_75_before_after.jsonl',split_changes,jsonl=True)
    write(DEST/'reviews/current_content_bindings_6200.jsonl',bindings,jsonl=True)
    combined_sha=hashlib.sha256((DEST/'qlora_solution_hold_6200.jsonl').read_bytes()).hexdigest()
    files={name:hashlib.sha256((DEST/'data_only'/name).read_bytes()).hexdigest() for name in ['train.jsonl','val.jsonl']}
    fingerprint=hash_obj(files)
    training_plan_path=DEST/'training_plan.json'
    training_plan=json.loads(training_plan_path.read_text(encoding='utf-8')) if training_plan_path.exists() else {}
    if training_plan.get('confirmed_by_user'):
        assert training_plan['strategy']=='fresh_base_new_qlora_adapter'
        assert training_plan['base_model']=='Qwen/Qwen3-4B-Instruct-2507' and training_plan['resume_adapter'] is None
    info=dict(format='ppopy-solution-hold-6200-current-contract-v1',rows=6200,train_rows=len(train),val_rows=len(val),
        model='Qwen/Qwen3-4B-Instruct-2507',source_sha256=combined_sha,file_sha256=files,training_split_fingerprint=fingerprint,
        fingerprint_definition='sha256 UTF-8 json.dumps(file_sha256,ensure_ascii=False,sort_keys=True,separators=(comma,colon))',
        source_origin='new_synthetic',source_counts={k:len(v) for k,v in fixed.items()},mode_counts=dict(Counter(r['mode'] for r in combined)),
        fully_reviewed=False,historical_unchanged_external_pass_rows=1799,pending_external_critic_rows=4401,
        newly_human_approved_rows=0,development_preview=True,production_enabled=False,requires_approval=True,saved=False,
        dataset_only=True,code_or_notebook_or_weights_included=False,training_executed=False,
        fully_training_ready=False,contract_origin_main='2ee3e631d6e6a3daaa94ae6289a8cbbc1eb524e4',
        fresh_base_new_adapter_required_for_this_split=True,user_training_strategy_confirmed=training_plan.get('confirmed_by_user',False),
        prior_2200_adapter_unseen_validation_claim=False,
        split_warning_ko='기존 400턴의 train 25행이 새 val에 포함돼요. 원본 Qwen에서 새 어댑터로 시작할 때 사용할 개발분할이며, 기존 2200턴 어댑터 이어학습의 미노출 검증으로 쓰지 않아요.',
        existing_2200_notebook_compatible_without_loader_update=False)
    if training_plan.get('confirmed_by_user'):
        info.update(training_strategy=training_plan['strategy'],resume_adapter=None,resume_optimizer=False,
            user_training_strategy_statement=training_plan['user_statement_raw'])
    token_path=DEST/'validation/tokens/token_report.json'
    if token_path.exists():
        token=json.loads(token_path.read_text(encoding='utf-8'))
        if token['dataset_sha256']==combined_sha:
            info['tokenizer_preflight']=dict(model='Qwen/Qwen3-4B-Instruct-2507',revision='cdbee75f17c01a7cc42f958dc650907174af0554',
                observed_max_total_tokens=token['total_tokens']['max'],sequence_length_2048_exceeding=token['truncation']['2048']['exceeding'],
                all_template_prefixes_match=token['all_template_prefixes_match'],model_training_or_GPU_memory_tested=False)
    write(DEST/'data_only/dataset_info.json',info)
    for name,path in src.items():assert hashlib.sha256(path.read_bytes()).hexdigest()==source_hashes[name]
    receipt=dict(source_commit=SOURCE_REF,source_sha256=source_hashes,split_plan_sha256=plan_hash,current_dataset_sha256=combined_sha,
        rows=6200,modes=info['mode_counts'],splits=dict(Counter(r['split'] for r in combined)),
        assistant_changed_rows=41,semantic_input_changed_rows=25,wire_serialization_only_changed_rows=sum(old['messages'][:2]!=new['messages'][:2] and json.loads(old['messages'][1]['content'])==json.loads(new['messages'][1]['content']) for k in original for old,new in zip(original[k],fixed[k])),
        split_changed_rows=75,whole_families_reassigned=7,old_1800_split_changed_rows=0,family_or_group_ids_renamed=0,
        hard_guardrail_passed=6200,historical_review_hash_migrated=1799,historical_review_not_migrated_changed_rows=['syn-sol-0742'],
        current_external_recheck_pending=4401,old_sources_or_approvals_overwritten=False,new_critic_or_human_PASS_invented=False,
        new_cross_model_critic_performed=False,training_executed=False)
    write(DEST/'build_receipt.json',receipt)
    print(json.dumps(receipt,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
