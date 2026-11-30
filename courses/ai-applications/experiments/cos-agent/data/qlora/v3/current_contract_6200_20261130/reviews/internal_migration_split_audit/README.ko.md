# 6,200턴 후보 — 분할·역사적 검수 이관 독립 내부 감사

## 결론

**요청한 분할·해시·기록 이관 정합성에서 오류를 발견하지 않았어요. 새 PASS나 사람 승인을 만들었다는 증거도 없어요.** 이것은 같은 GPT 계열의 독립 내부 감사이며, 새 Cross-Model Critic·사람 승인·6,200행 의미 전수검수·학습 승인이 아니에요.

감사 대상 결합본 SHA-256:

`ccbf0f1c0f4f4bf1f99adc484547b9c12901c0a8a1ae9f0db94a4a7e18428371`

데이터·코어·승인·분할을 수정하지 않았어요. 보고서와 재현 스크립트만 이 감사 폴더에 저장했어요. 네 원본 파일, 결합본, split_plan, build_receipt, 분할 변경 75행, 과거 PASS 이관 1,799행, pending 인덱스 4,401행, 기존 두 Critic 파일과 data_only train/val을 **실제로 읽고 프로그램으로 전수 대조**했어요. 일부 가족 대표 문장을 읽어 선정 이유와 실제 주제의 대응도 확인했지만, 이를 새 내용 승인으로 기록하지 않았어요.

## 1. 분할과 보존

| 원천 | 이전 train / val | 현재 train / val | 변경 |
| --- | ---: | ---: | --- |
| 기존 original900 | 810 / 90 | 810 / 90 | 0 |
| 기존 additional900 | 806 / 94 | 806 / 94 | 0 |
| 신규 solution400 | 360 / 40 | 335 / 65 | 5가족 × 5행 |
| 신규 additional4000 | 3525 / 475 | 3475 / 525 | 2가족 × 25행 |
| 합계 | 5501 / 699 | **5426 / 774** | **75행 train → val** |

- 이동 행 집합은 계획의 7가족 전체와 정확히 같고, 각 가족의 모든 기존 행이 함께 이동했어요. 해당 그룹들도 전체가 val에 속해요.
- 기존 1,800행의 split 변경 **0**, 기존 val → train **0**, 가족/그룹 ID 변경 **0**이에요.
- 현재 val 가족 **31 / 433 = 약 7.16%**, val 그룹 **35 / 464 = 약 7.54%**, val 행 **774 / 6200 = 약 12.48%**예요. 가족·그룹 교차 split은 각각 **0**이에요.
- 6,200개 ID가 원본 합집합과 같고, ID 중복·정규화 SLMRequest 입력 중복은 **0**이에요. data_only train/val은 결합본의 해당 파티션과 행 순서까지 같아요.
- 실제 top-level 변경은 `messages` 341행, `split` 75행, `provenance` 1행뿐이에요. 메시지 변경 341행은 응답 변경 41행과 의미 입력이 같은 직렬화 변경 300행이며, 의미 입력 변경 25행은 응답 변경 행에 포함돼요.
- 기존 v2 두 900행, v2 4,000행과 두 기존 Critic 파일은 source commit `04c79eb22894f3352454fe0f21baca6d26c4d364`의 Git blob과 **바이트 동일**해요. 현재 코어 계약과 검증기도 그 커밋과 같아요. 400행은 요청된 archive 원본의 SHA가 build_receipt 원천 SHA와 일치함을 확인했어요. 이 archive의 별도 외부 원천 보관 이력까지 재인증한 것은 아니에요.

### 가족 선정 근거와 실제 주제

| 가족 | 행 수 | 실제 문맥과 확인 범위 |
| --- | ---: | --- |
| `s400-family-ph-study-limit` | 5 | pH/계면활성제 연구에서 향료·개인 안전성으로 확대하지 않는 경계 |
| `s400-family-tewl-not-sweat` | 5 | 땀과 경피수분손실의 지표 구분 |
| `s400-family-pa-bin` | 5 | 같은 PA 범주와 같은 연속 시험값의 구분 |
| `s400-family-date-vs-open` | 5 | 제조일과 실제 개봉 사건의 구분 |
| `s400-family-challenge-test` | 5 | 집의 외관 관찰과 완제품 보존력 시험의 구분 |
| `add4k-a-cleansing-antibacterial-jurisdiction` | 25 | 2016년 미국 가정용 물 세정 범위와 손 소독제·의료기관·개별 효능의 구분 |
| `add4k-a-hold-designed-layer-plus-change` | 25 | 정상 다층 설계와 별도로 새 냄새/색 변화가 확인된 현재 품질 보류 |

계획의 이유는 실제 선택 가족의 주제와 대응해요. 그러나 선정 이유가 주제 기반이라는 기록을 확인한 것이지, 과거 모든 선택 과정에서 모델 점수를 보지 않았음을 외부 로그로 증명한 것은 아니에요. `locked_before_repair=true`는 현재 계획의 표시예요. 부모 작업의 도구 순서상 계획 선작성 설명과 독립적 사전등록·신뢰 시각 증명은 구분해야 해요. 이 감사는 후자를 주장하지 않아요.

## 2. 과거 PASS 1,799건의 정확한 의미

기존 두 Critic 파일의 실제 1,800건에서 `syn-sol-0742`만 제외한 집합이 이관 1,799건과 정확히 같아요. 모든 건에 대해 다음을 다시 계산했어요.

1. 원본과 현재의 **정규화 검수 payload**가 같아요. 사용자 입력의 JSON 값, assistant, card_ids, chunk_origins, hard-negative 속성을 포함해요.
2. 현재 `SLMRequest.model_dump(mode="json")`로 공식 `compute_row_content_sha256`을 호출한 값이 이관의 새 해시와 같아요.
3. 그 payload의 `user.reference_question:null` 기본 필드 **하나만 제거**해 계산한 값이 원본 Critic의 기존 해시와 같아요. 원본 행으로 재계산한 legacy 해시도 같아요.
4. 기존 Critic 모델명·PASS·위반 규칙·문제 구절·근거 필드는 그대로이고, `decision_origin=historical_unchanged_review_schema_hash_migration`, `new_critic_review=false`예요.
5. 이관 행의 기존 provenance 승인 상태가 바뀌지 않았고, system과 assistant는 그대로이며 입력 JSON 값도 같아요.

**바이트 동일과 검수 내용 동일은 달라요.** 기존 1,800행 중 현재 새 subset과 raw 동일한 행은 **1,499행**, 입력 JSON 공백/직렬화만 달라진 행은 **300행**, 의미 응답이 바뀐 행은 **0742 한 행**이에요. 따라서 “1,799행의 승인 대상 정규화 내용이 동일하다”는 맞지만 “1,799행의 입력 문자열 바이트도 모두 동일하다”는 틀려요. 원본 v2 파일 자체는 그대로 보존돼 있어요.

### 0742와 pending

- `0742`는 원본 연구 표본의 pH 표시/실험실 측정 사례를 설명하도록 assistant가 바뀌었어요. 원래 PASS를 새 응답에 이관하지 않았어요.
- 현재 `critic_model=null`, `critic_status=unreviewed`, `human_review=unreviewed`이며 pending 해시가 현재 공식 해시와 같아요.
- pending **4,401행 = 0742 한 행 + 신규400 + 신규4000**이에요. 전부 현재 critic/human unreviewed이며 이관 1,799건과 중복 없이 6,200행을 정확히 나눠요.
- 새 `human_review=approved` 전환 **0**, 새 provenance `critic_status=PASS` 전환 **0**이에요.

기존 파일에 저장된 Gemini PASS·사람 승인 기록을 정합성 차원에서 보존했음을 확인한 것이에요. 외부 서비스 실행 로그나 사람의 실제 재승인을 새로 확인한 것은 아니에요. 이 내부 감사의 결과를 기존 외부 PASS로 표시하거나 pending의 승인으로 사용하면 안 돼요.

## 3. 일반화·이어학습 제한

이동 후 가족 ID 교차가 없다는 사실은 **의미·문헌·정책이 완전히 독립적**이라는 뜻이 아니에요. 실제 허용 RAG 근거 ID는 train 127종, val 31종이고 **29종을 공유**해요. 동일 정규화 입력·완전 동일 assistant 문자열의 교차는 없지만, 이것도 의미적 비노출이나 새 제품/새 원칙 일반화 성능의 증거는 아니에요. 이번 분할은 개발 검증 범위를 보강한 것이며 미노출 최종 test를 새로 만든 것이 아니에요.

특히 solution400에서 옮긴 **25행은 이전 2,200턴 구성에서는 train**이었어요. **기존 2,200턴 어댑터/체크포인트를 이어 학습한다면 이 25행은 미노출 val이 아니에요.** 이번 분할은 원본 Qwen에서 새 어댑터를 시작하는 fresh-base 학습에 사용할 **조건부 개발분할**이에요. 사용자가 fresh-base를 선택·승인한 상태는 아니며 학습 방식은 아직 미확정이에요. 이 감사는 실제 학습 구성 선택·완료를 검증하지 않았어요. 이어학습을 택하면 이 제한을 유지해야 하며 기존 checkpoint 성능에 대해 새로운 독립 검증이라고 표현하면 안 돼요. 현재는 데이터 보정 단계이며 기존 모델·데이터를 보존하고 실제 학습은 실행하지 않았어요.

## 증빙과 재현

- `input_manifest.json`: 모든 실제 감사 입력 경로·SHA·크기.
- `row_reconciliation_6200.jsonl`: 원본/현재 6,200행의 행/내용 해시, split·family·group·메시지·provenance 대조.
- `migration_proof_1799.jsonl`: 1,799건의 기존 리뷰 원문, 이관 원문, current/legacy 재계산 해시, payload 등가 증명.
- `selected_families_raw_proof.jsonl`: 이동 7가족 75행의 **실제 before/after 전체 행**과 계획 이유.
- `excluded_0742_raw_proof.json`: 0742 before/after·원래 PASS·현재 pending 원문.
- `source_git_preservation.json`: 3개 v2 원본·2개 과거 Critic·코어 계약·검증기의 source commit 바이트 보존 대조.
- `summary.json`: 분모와 실제 검사 결과. `duplicate_inputs.jsonl`은 0건이라 빈 파일이에요.
- `initial_strict_byte_assumption_*`: 초기 감사의 과도한 raw-byte 동일 assertion이 낸 301개 표시를 보존했어요. 원래 예상된 wire-only 300행과 0742를 의미 변경과 분리하도록 **감사 자체의 가정**을 바로잡았으며 데이터는 고치지 않았어요. 최종 정합성 오류는 0건이에요.
- `audit.py`: 현재 공식 계약/해시 함수로 재현. `python -B <이 폴더>/audit.py`로 실행해요. 임의 PASS를 내는 의미 평가기는 아니에요.

보고서는 UTF-8 without BOM/LF로 저장했어요. 학습·모델 추론·Kaggle·Linear 쓰기·commit/push는 수행하지 않았어요.
