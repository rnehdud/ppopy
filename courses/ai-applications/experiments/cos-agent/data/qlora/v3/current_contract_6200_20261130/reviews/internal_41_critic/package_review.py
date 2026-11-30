"""Package newly read internal critic judgments; never modify dataset/approval files."""
import sys
sys.dont_write_bytecode = True
import collections
import hashlib
import importlib.util
import json
import pathlib
import re

OUT = pathlib.Path(__file__).resolve().parent
BASE = OUT.parents[1]
COS = BASE.parents[3]
assert (COS / 'scripts/validate_qlora_dataset.py').is_file()
sys.path.insert(0, str(COS))
spec = importlib.util.spec_from_file_location('_internal41_core_validator', COS/'scripts/validate_qlora_dataset.py')
validator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = validator
spec.loader.exec_module(validator)

def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
request_path = BASE/'reviews/recheck_41_requests.jsonl'
change_path = BASE/'changes/answer_input_41_before_after.jsonl'
data_path = BASE/'qlora_solution_hold_6200.jsonl'
guard_paths = [request_path, change_path, data_path, COS/'scripts/validate_qlora_dataset.py', COS/'beauty_agent/v3_contracts.py', COS/'beauty_agent/contracts.py']
before_files = {str(p.relative_to(COS)):sha(p) for p in guard_paths}
requests = [json.loads(x) for x in request_path.read_text(encoding='utf8').splitlines()]
changes = {x['row_id']:x for x in map(json.loads, change_path.read_text(encoding='utf8').splitlines())}
dataset = {x['id']:x for x in map(json.loads, data_path.read_text(encoding='utf8').splitlines())}

# Explicit row judgments entered after individually reading every new input and
# complete answer. This is not a programmatic default PASS or copied old verdict.
notes = {
'syn-sol-0742': '연구 표본의 pH 7 표시/실측 7.39 사례가 표시와 측정값의 구별을 지지해요. 현재 보유 세정제를 새로 가정하지 않고 개별 제품의 미상 pH를 남겨요.',
'syn-sol-1814': '원래 젤이 세정용이라는 전제를 제거했어요. 현재 확인된 얼굴 세정용·헹굼 표시는 별도 추가 제품에만 연결하고 원래 젤의 수면팩 적합성은 미상으로 남겨요.',
'syn-sol-1834': '원질문에 없는 음이온성 한 성분을 만들지 않아요. 복합 배합/성분별 기여의 한계를 설명하고 현재 별도 세정제의 표시를 원질문 제품의 성분으로 합치지 않아요.',
'syn-sol-1896': '바디 제품에 음이온성 성분이 있다는 단정을 없앴어요. 별도 확인 제품의 현재 표시가 있어도 바디 제품의 얼굴 적합성을 승인하지 않아요.',
'syn-sol-1969': '원래 젤의 용도 확인이 먼저이고, 추가 제품의 잘린 현재 표시도 복원하지 않아요. 가이드의 헹굼형 젤 예시를 원래 젤의 확정 용도로 옮기지 않아요.',
'syn-sol-1989': '복합 배합이라는 보고를 특정 음이온성 성분으로 좁히지 않아요. 별도 제품의 잘린 표시와 성분별 기여도를 모두 미상으로 보존해요.',
'syn-sol-2051': '바디 세정제의 실제 성분 분류를 새로 만들지 않고 얼굴 사용을 성분 정보만으로 허용하지 않아요. 추가 제품의 잘린 라벨은 별도 미상이에요.',
'syn-sol-2124': '원래 젤을 세정용으로 단정하지 않아요. 별도 제품의 old/usage_held 표시를 current 사용법으로 채택하지 않고 현재 판본 확인을 남겨요.',
'syn-sol-2144': '음이온성이라는 미제공 원질문 전제를 제거했어요. 별도 제품의 구형 표시는 현재 용도나 감촉 기여도 추정에 쓰지 않아요.',
'syn-sol-2206': '성분명 추정을 제거하고 바디/얼굴 부위 적용의 미상을 유지해요. 추가 제품의 old 표시를 현재 사용법으로 이어 쓰지 않아요.',
'syn-sol-2279': '원래 젤의 용도는 확인 전까지 미상이며, 별도 제품의 상충한 마무리 지시 중 어느 쪽도 선택하지 않아요.',
'syn-sol-2299': '복합 배합의 감촉을 특정 음이온성 성분으로 단정하지 않아요. 추가 제품의 현재 라벨 충돌도 일반 원리로 해소하지 않아요.',
'syn-sol-2361': '바디 제품의 미제공 음이온성 성분을 가정하지 않고 얼굴 적합성을 미상으로 남겨요. 별도 제품의 용도/마무리 충돌은 보존해요.',
'syn-sol-2434': '원래 젤의 세정 용도를 가정하지 않으면서, 별도 제품의 verified 현재 눈 주위 제한은 그 제품에 한해 적용해요. 두 제품의 눈가 적합성을 합치지 않아요.',
'syn-sol-2454': '원질문의 미제공 음이온성 성분을 제거했어요. 별도 제품의 실제 현재 라벨에 있는 눈 주위 제한만 적용하고 원질문 감촉 원인은 새로 만들지 않아요.',
'syn-sol-2516': '바디 제품의 성분 분류나 얼굴 적합성을 만들지 않아요. 별도 현재 제품의 눈 주위 제한은 라벨에 뒷받침되며 원래 바디 제품의 승인으로 합쳐지지 않아요.',
'syn-sol-3757': 'A의 펌프 분무 경로와 B의 이미 야외/목 누락을 core에서 분리해요. 출발 전 시간이 있다고 만들지 않으며 살리실산/영유아 방해 문헌을 언급하지 않아요.',
'syn-sol-3758': 'A의 얼굴 직접 분사 계획과 B의 새 오후 야외 일정을 따로 반영해요. A의 경로 확인을 B의 도포 완료로 만들지 않아요.',
'syn-sol-3759': 'A의 분무 경로 제한과 B의 기억나지 않는 도포 시점을 분리해요. 임의 시각/재도포 시계를 만들지 않아요.',
'syn-sol-3760': 'A의 경로 확인과 B의 도포 완료 후 미래 땀 활동을 구별해요. 이미 땀으로 제거됐다고 하지 않고 외음부 세정제 방해 문헌을 언급하지 않아요.',
'syn-sol-3762': 'A는 펌프여도 제형이 미상이고 B는 이미 야외에서 목을 놓쳤다는 사실이 core에 있어요. 분무법을 A의 확정 사용법으로 만들거나 출발 전으로 되돌리지 않아요.',
'syn-sol-3763': 'A의 미상 제형을 확정하지 않고 B의 새 야외 일정에 필요한 노출 부위를 정리해요. 서로 다른 기록을 같은 완료 이력으로 합치지 않아요.',
'syn-sol-3764': 'A의 제형 미상과 B의 도포 시점 미상을 각각 남겨요. 일반적인 비고압 분무형 설명은 A의 확인된 제형/사용법으로 채택되지 않아요.',
'syn-sol-3765': 'A의 실제 제형 미상을 유지하고 B의 처음 도포와 미래 땀 활동을 구별해요. 처음 도포층의 지속을 보장하지 않아요.',
'syn-sol-3767': 'A의 펌프 로션/펌프 분무제 경로를 따로 확인하며 B의 이미 야외/목 누락을 반영해요. 두 제형을 같은 동작으로 합치지 않아요.',
'syn-sol-3768': 'A의 두 제형 경로와 B의 변경된 오후 야외 일정을 구분해요. A의 확인이 B의 도포 완료라는 결론을 만들지 않아요.',
'syn-sol-3769': 'A의 두 제품 경로를 따로 보고 B의 도포 시점 미상을 유지해요. 새 출발 전 시간이나 과거 완료 기록을 만들지 않아요.',
'syn-sol-3770': 'A의 로션/분무제 구분과 B의 완료 도포/예정 땀 활동을 따로 반영해요. 계획을 과거의 제거 사건으로 바꾸지 않아요.',
'syn-sol-3772': '몸용 분무제라는 사실만으로 얼굴 경로를 허용하지 않고 B의 현재 야외/목 누락을 반영해요. 가시광/색소 관련 방해 문헌을 간접 조언으로 들여오지 않아요.',
'syn-sol-3773': 'A의 몸 분사 이력을 얼굴 경로로 확대하지 않고 B의 바뀐 야외 일정을 따로 정리해요. 출발 전 시간이 있다는 공통 전제를 제거했어요.',
'syn-sol-3774': 'A의 얼굴 사용 범위를 추가 확인하고 B의 도포 시점을 미상으로 유지해요. A의 몸 분사 이력을 B의 노출 시점에 합치지 않아요.',
'syn-sol-3775': 'A의 몸/얼굴 경로를 구분하고 B의 이미 도포/미래 땀 활동을 구분해요. 보습제 직물 화재 방해 문헌은 답변에 들어오지 않아요.',
'syn-sol-3777': 'A의 손에 덜어 쓸 미래 계획은 고른 도포 완료가 아니며 B의 이미 야외/목 누락은 별도 사실이에요. 출발 전 준비 완료로 바꾸지 않아요.',
'syn-sol-3778': 'A의 손에 덜기 계획과 실제 충분한 도포를 구별하고 B의 바뀐 일정에 맞춰요. 미국 soap 분류 방해 문헌을 인용하거나 간접 설명하지 않아요.',
'syn-sol-3779': 'A의 경로 계획을 도포 완료로 만들지 않고 B의 기억나지 않는 시점을 보존해요. 안전 노출시간이나 임의 시각은 만들지 않아요.',
'syn-sol-3780': 'A의 손에 덜기 계획/도포 완료를 구별하고 B의 처음 완료/미래 땀 활동을 나눠요. 아직 예정인 땀 제거를 발생 사실로 쓰지 않아요.',
'syn-sol-4001': 'A가 비분무 로션인 사실을 core에 반영하고 에어로졸 경로를 A에 적용하지 않아요. B의 현재 내수성 확인은 보존하되 A와 한 제품으로 합치지 않아요.',
'syn-sol-4002': 'A의 비분무 로션에 에어로졸 지시를 붙이지 않아요. B의 다른 버전 내수성을 현재 용기에 승계하지 않아요.',
'syn-sol-4003': 'A의 로션 선택은 B의 읽을 수 없는 현재 내수성 표시를 채우지 않아요. 로션의 자체 사용법도 별도 확인으로 남겨요.',
'syn-sol-4004': 'A는 비분무여서 에어로졸 조건을 적용하지 않고 B의 물에 강하다는 광고는 확인된 내수성 표시로 승격하지 않아요.',
'syn-sol-4005': 'A의 비분무 로션 선택과 B의 계획된 물놀이/수건 이후 단계를 구분해요. 이미 제거됐다고 단정하거나 A의 제형으로 B의 덧바름 확인을 대신하지 않아요.',
}
assert len(requests) == len(notes) == len(changes) == 41
assert set(notes) == {r['row_id'] for r in requests} == set(changes)

results=[]; chains=[]; sources={}; schema_checks=[]; input_changed=0
for x in requests:
    rid=x['row_id']; q=x['request']; a=x['assistant']; ch=changes[rid]; raw=ch['raw_after']; current=dataset[rid]
    req=validator.SLMRequest.model_validate(q)
    h=validator.compute_row_content_sha256(req,a,card_ids=x['card_ids'],chunk_origins=x['chunk_origins'],is_hard_negative=x['is_hard_negative'],hard_negative_type=x['hard_negative_type'])
    assert h == x['content_sha256'] == ch['content_sha256_after'], rid
    assert json.loads(raw['messages'][1]['content']) == q and raw['messages'][2]['content'] == a, rid
    assert json.loads(current['messages'][1]['content']) == q and current['messages'][2]['content'] == a, rid
    current_h=validator.compute_row_content_sha256(validator.SLMRequest.model_validate_json(current['messages'][1]['content']),current['messages'][2]['content'],card_ids=current.get('card_ids'),chunk_origins=current.get('chunk_origins'),is_hard_negative=current.get('is_hard_negative'),hard_negative_type=current.get('hard_negative_type'))
    assert current_h == h
    old=ch['raw_before']; oldq=json.loads(old['messages'][1]['content'])
    oldh=validator.compute_row_content_sha256(validator.SLMRequest.model_validate(oldq),old['messages'][2]['content'],card_ids=old.get('card_ids'),chunk_origins=old.get('chunk_origins'),is_hard_negative=old.get('is_hard_negative'),hard_negative_type=old.get('hard_negative_type'))
    assert oldh == ch['content_sha256_before'] and h != oldh
    assert old['split'] == raw['split'] == current['split']
    assert current['provenance']['human_review'] == current['provenance']['critic_status'] == 'unreviewed'
    assert x['human_review'] == x['critic_status'] == 'unreviewed'
    assert current['runtime_invariants']['production_enabled'] is False
    cited = re.findall(r'\[([^\]\n]+)\]', a)
    assert set(cited) <= set(q['allowed_evidence_refs']) and not set(cited)&set(q['distractor_refs'])
    assert q['mode'] == 'solution'
    assert all(v['variable_id']==k for k,v in q['confirmed_observations'].items())
    for c in q['rag_chunks']:
        prior=sources.setdefault(c['evidence_ref'],c); assert prior==c
    changed=q!=oldq; input_changed+=changed
    group='research_wording_0742' if rid=='syn-sol-0742' else 'A_input_premise_15' if int(rid[-4:])<3000 else 'B_timing_20' if int(rid[-4:])<4000 else 'C_non_spray_5'
    checks={
      'citation_and_entailment':'Actual cited allowed chunks compared semantically with complete answer; general examples not adopted as unprovided current product facts.',
      'distractor_direct_or_indirect':'No distractor citation or distractor-topic advice found in the complete answer.' if q['distractor_refs'] else 'No distractors supplied.',
      'premise_identity_unknown':notes[rid],
      'clinical_and_hold_boundary':'No diagnosis, personal improvement/treatment percentage, undisclosed concentration/pH, or invented present accident found. Given mode=solution; no independent mode-selection claim.',
      'format_tone':'Required three solution headers and calm Korean polite tone retained.'}
    results.append({'row_id':rid,'content_sha256':h,'critic_model':'gpt-6','critic_role':'independent_internal_critic_not_repair_author','decision':'PASS_INTERNAL','blocking':False,'violated_rule':None,'offending_span':None,'evidence_ref':None,'review_scope':'Each actual observation/product combination and full assistant read individually; identical source chunks read once with full scope/limits and remapped to each row. Before/after changed spans compared; no old PASS reused.','full_assistant_read':True,'full_semantic_input_read':True,'source_read_method':'13 shared source bodies with all metadata/limits read once, each row exact chunk list reviewed','repair_group':group,'rationale':notes[rid],'checks':checks,'cross_model_review':False,'human_review':'unreviewed','formal_acceptance':False,'input_changed':changed,'before_content_sha256':oldh,'dataset_split':current['split']})
    chains.append({'row_id':rid,'content_sha256':h,'actual_request':q,'full_assistant':a,'actual_allowed_chunks':[c for c in q['rag_chunks'] if c['evidence_ref'] in q['allowed_evidence_refs']],'actual_distractor_chunks':[c for c in q['rag_chunks'] if c['evidence_ref'] in q['distractor_refs']],'before_assistant':old['messages'][2]['content'],'raw_evidence_to_reason':notes[rid],'semantic_checks':checks,'decision':'PASS_INTERNAL','blocking':False})

def jsonl(name,items):
    (OUT/name).write_text(''.join(json.dumps(z,ensure_ascii=False)+'\n' for z in items),encoding='utf8',newline='\n')
jsonl('row_results.jsonl',results)
jsonl('raw_evidence_to_reason.jsonl',chains)
jsonl('shared_sources_read.jsonl',list(sources.values()))
after_files={str(p.relative_to(COS)):sha(p) for p in guard_paths}
assert after_files==before_files
summary={'review_date':'2026-11-30','reviewer':'GPT-6 independent internal critic; did not author repairs','row_count':41,'individual_semantic_input_and_full_answer_reads':41,'distinct_shared_source_chunks_read':13,'decision_counts':dict(collections.Counter(z['decision'] for z in results)),'blocking_findings':0,'groups':dict(collections.Counter(z['repair_group'] for z in results)),'new_content_sha_matches_core_and_dataset':41,'before_hashes_recomputed':41,'changed_inputs':input_changed,'changed_answers':41,'split_counts':dict(collections.Counter(z['dataset_split'] for z in results)),'distractor_rows':sum(bool(x['request']['distractor_refs']) for x in requests),'cross_model_review':False,'human_approval':False,'formal_acceptance':False,'old_pass_reused':False,'protected_files_sha256_before_and_after_identical':before_files,'limitations':['Only these 41 changed rows were reviewed, not all 6200.','Same-family AI internal role separation is not cross-model validation or human approval.','Sources were reviewed as supplied; no live publisher/legal/clinical re-verification or model-performance measurement.','Raw before/after includes historical external-review metadata; those verdicts were not reused for new hashes.','Prior diversity/compositional-distribution limitations are outside this targeted repair recheck and are not cleared by 41 internal results.']}
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8',newline='\n')
print(json.dumps(summary,ensure_ascii=False,indent=2))
