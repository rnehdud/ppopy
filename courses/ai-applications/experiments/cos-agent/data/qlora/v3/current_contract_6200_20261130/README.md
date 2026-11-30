# 현재 계약 보정본 — SOLUTION/HOLD 6,200턴

2026-11-30. 사용자 요청에 따라 [PPO-37](https://linear.app/ppopy/issue/PPO-37)·[PPO-40](https://linear.app/ppopy/issue/PPO-40)·[PPO-44](https://linear.app/ppopy/issue/PPO-44) 본문과 완료 댓글을 읽고, `origin/main@2ee3e63` / 데이터 브랜치 `04c79eb`의 현재 계약에 맞춰 **기존 1,800 + 추가 400 + 추가 4,000턴**을 새 버전으로 조립했어요. [Linear 요구사항과 반영 근거](LINEAR_REQUIREMENTS.ko.md).

## 현재 판정

**데이터의 구조·분포·Wire·실제 안전장치 정합성은 보정했어요. 최종 외부 검수·사람 승인·학습까지 완료한 것은 아니에요.**

- [공식 Stage 1 검사](validation/combined_stage1.json): `passed=true`, **`error_count=0`**.
- [원본 사실·문헌·현재 해시·전체 Wire·안전장치 대조](validation/content_integrity.json): **6,200/6,200**.
- [수정 41행 내부 독립 재검토](reviews/internal_41_critic/report.ko.md): 입력과 전체 답변을 개별 독해했으며 blocking 0. **같은 GPT 계열의 역할 분리 검토**로, 외부 Cross-Model이나 사람 승인이 아니에요.
- [기존 PASS 형식 이관](reviews/historical_pass_hash_migrated.jsonl): **1,799행**, 원래 검수 내용이 동일함을 해시로 증명한 기록이에요. 새 Gemini 검수나 새 사람 승인으로 세지 않아요.
- [외부 재검수 대기 인덱스](reviews/pending_4401_index.jsonl): **4,401행 = 신규 4,400 + 답변 변경 `0742` 1행**. 공식 최종 검수 게이트는 [검수 누락 4,401건](validation/combined_review_pending.json)으로 아직 실패해요. 내용 해시 불일치와 합본 비율 오류는 더 이상 남아 있지 않아요.

## 사용할 파일

| 파일 | 용도 |
|---|---|
| [qlora_solution_hold_6200.jsonl](qlora_solution_hold_6200.jsonl) | 현재 계약으로 재조립한 전체 6,200턴 후보 |
| [data_only/train.jsonl](data_only/train.jsonl) | train 5,426턴 |
| [data_only/val.jsonl](data_only/val.jsonl) | val_internal 774턴 |
| [data_only/dataset_info.json](data_only/dataset_info.json) | 데이터 해시·분할·검수 상태·학습 적용 조건 |
| [subsets/existing_1800.jsonl](subsets/existing_1800.jsonl) | 기존 1,800턴의 현재 계약 보정 view |
| [subsets/solution_400.jsonl](subsets/solution_400.jsonl) | 추가 400턴의 합본용 보정 view |
| [subsets/additional_4000.jsonl](subsets/additional_4000.jsonl) | 추가 4,000턴의 합본용 보정 view |

**학습용 Dataset에는 `data_only/`의 세 파일만 사용해요.** 실행 코드·검수 자료·ZIP·가중치를 섞지 않아요. 여기에 있는 코드는 Git 재현용이며 Dataset에서 불러와 실행하는 구성은 아니에요.

### 학습 방식 확정 — 원본 Qwen에서 새 QLoRA 어댑터

사용자가 **“원본 Qwen에서 새로 학습할예정입니다.”**라고 확인했어요. [확정된 학습 계획](training_plan.json)에 따라 **Qwen/Qwen3-4B-Instruct-2507 원본에서 새 QLoRA 어댑터로 시작하고, 기존 어댑터·optimizer는 이어 쓰지 않아요.** 따라서 이번 개발용 분할의 학습 방식 조건은 충족해요. 실제 학습은 아직 실행하지 않았어요.

기존 400턴의 train이던 25행이 새 val에 포함돼 있으므로, 나중에 과거 2,200턴 어댑터를 이어 쓰는 것으로 계획을 바꾸면 그 25행을 미노출 검증이라고 부를 수 없어요. 내부 감사의 “학습 방식 미확정” 기록은 이 사용자 확인 **이전 시점의 기록**으로 보존해요. 이번 확인은 데이터셋 사람 승인이나 외부 검수 PASS를 의미하지 않아요.

기존 2,200턴 전용 Kaggle 노트북은 행 수·지문·데이터 정보 형식이 고정되어 있어 이 6,200턴을 그대로 받지 않아요. 학습을 시작할 때에는 **새 manifest를 검증하는 로더/노트북 설정**이 별도로 필요해요. 단순히 기존 assert를 지워 우회하거나 6,200을 2,200이라고 표기하지 않았어요.

## 보정 내용과 raw

### 1. 기존 검수 해시 — 1,799행만 기술적 이관

현재 계약의 `reference_question:null` 기본값은 Wire에서 생략되지만 `req.model_dump()` 기반 해시에 포함돼 기존 검수 해시가 달라졌어요. 기존 요청·답변·검수 메타데이터는 그대로이고 **이 기본값 하나만 제외한 legacy payload가 기존 Gemini hash와 일치**하는 1,799행만 현재 해시로 연결했어요.

- `decision_origin=historical_unchanged_review_schema_hash_migration`, `new_critic_review=false`, `legacy_content_sha256`와 원래 커밋을 함께 기록했어요.
- 300행은 현재 `build_messages()`로 JSON 공백/직렬화를 맞췄어요. 문자열 바이트까지 같다는 뜻은 아니며, JSON 의미와 검수 payload가 같음을 대조했어요.
- `0742`는 답변이 바뀌었으므로 이관에서 제외하고 **critic_model=null, critic_status=unreviewed, human_review=unreviewed**로 되돌렸어요. 기존 승인 원본은 v2 파일에 그대로 보존했어요.
- [독립 해시/분할 감사](reviews/internal_migration_split_audit/summary.json), [현재 전체 내용 해시](reviews/current_content_bindings_6200.jsonl).

### 2. 답변 41행·질문 맥락 25행 보정

[41행 전체 수정 전후 raw·입력·출처·옛/새 해시](changes/answer_input_41_before_after.jsonl), [외부 재검수 요청 41행](reviews/recheck_41_requests.jsonl).

| 범위 | 변경 |
|---|---|
| `0742` 1행 | 연구 표본의 표시/측정 비교를 현재 제품 사실 확인 주장과 구분하고, 미제공 보유품 pH를 단정하지 않도록 보정 |
| A 전제 15행 | 원래 젤을 세정용으로 단정하거나 미제공 성분을 음이온성으로 좁히는 표현 제거 |
| B 시점 20행 | 출발 전 공통 도입부 대신 이미 야외·계획 변경·시점 미상·향후 땀 활동에 맞춘 핵심 안내 |
| C 비분무 5행 | 실제 비분무 로션 분기를 먼저 반영하고 분사·흡입 조건을 현재 적용 지시처럼 말하지 않음 |

관찰의 실제 사실·UNKNOWN 상태·제품 근거·RAG 본문/메타데이터·허용/방해 ref·HN 분류·런타임 불변식은 바꾸지 않았어요. 입력 의미 수정은 25행의 `method.user_question` 문맥만이며, 기존 주장을 정당화하려고 사실을 덧붙이지 않았어요.

### 3. 합본 분할 — 기존 1,800은 고정, 신규 가족 전체만 검증에 추가

- [선정 계획과 의미별 이유](split_plan.json), [75행의 분할 전후 raw](changes/split_75_before_after.jsonl).
- 신규 400턴의 5가족×5행과 신규 4,000턴의 2가족×25행, 총 **7가족·75행**을 통째로 train→val_internal 배정했어요.
- 기존 1,800의 split 변경 **0**, 기존 val→train **0**, 가족/그룹 ID 쪼개기·이름 변경 **0**이에요.
- 새 val 행은 **774/6,200=12.48%**, 가족은 **31/433=7.16%**, 그룹은 **35/464=7.54%**예요. 기존 가족·그룹 정의를 유지한 채 공식 비율을 충족해요.
- 선정은 모델 점수나 학습 결과를 보고 하지 않았어요. 연구 일반화·지표 구분·날짜/표시·관할·보류 범위를 개발 검증에 보강한 설계 선택이에요. 독립적으로 공증된 사전등록이나 최종 test를 만들었다고 주장하지 않아요.
- 문헌과 일반 원칙은 train/val에 공유될 수 있어요. 이 분할이 모든 실제 사용자 사례에 대한 독립 일반화를 입증하지는 않아요.

## 수치와 검사 범위

| 항목 | 현재 값 |
|---|---:|
| 총 턴 | 6,200 |
| SOLUTION / HOLD | 4,880 / 1,320 |
| HOLD | 21.29% |
| Hard Negative | 2,752 / 6,200 (44.39%) |
| 허용 영어 문헌 포함 SOLUTION | 1,745 / 4,880 (35.76%) |
| train / val_internal | 5,426 / 774 |
| ID·정규화 입력·전체 답변 중복 및 가족/그룹 ID 교차 분할 | 0 |
| 실제 151개 풀과 청크 객체 대조 | 8,821회, 불일치 0 |
| Qwen3-4B-Instruct-2507 실제 최대 토큰 | 2,009 |
| 길이 2,048 초과 | 0 |

- [기존 1,800 Stage 1](validation/existing1800_stage1.json), [400 구조](validation/solution400_structure.json), [4,000 Stage 1](validation/additional4000_stage1.json), [6,200 Stage 1](validation/combined_stage1.json): 각각 오류 0. 400은 요청상 SOLUTION 보강용으로, 단독 900행 SOLUTION/HOLD 완성셋이라고 주장하지 않아요.
- [142개 관련 소프트웨어 테스트](validation/software_tests_execution.json) 통과. 의미 검수나 실제 학습 결과와 구분해요.
- [토크나이저 결과](validation/tokens/token_report.json): 현재 파일 해시로 다시 측정했어요. prefix·본문·종료 표식 보존. GPU 메모리·모델 추론·학습은 미실행이에요.
- [보호 파일 검사](validation/protected_and_source_manifest.json): 108개 파일 바이트 변경 0. KB·계약·core·검증기·151청크 풀을 수정하지 않았어요. Windows working tree source manifest는 CRLF 차이 27건이며 Git 원본 바이트를 실제 공식 도구로 검사하면 **27/27** 통과해요. 원본 해시나 기준을 바꿔 숨기지 않았어요.

## 원본·역사적 기록 보존

기존 v2의 두 900턴·4,000턴·기존 sidecar는 덮어쓰지 않았어요. 새 버전은 별도 경로에 있어요. 미업로드였던 400턴 원본은 [archive/source_400_before.jsonl](archive/source_400_before.jsonl)에 고정했어요. [제작/변경 영수증과 원본 SHA](build_receipt.json).

수정본 제작은 다음 스크립트로 재현할 수 있어요. 공식 core·검증기와 실제 풀을 사용하고, 원본 SHA가 다르면 중단해요.

```powershell
python -m uv run --locked python scripts/align_qlora_current_contract_6200.py
python -m uv run --locked python scripts/validate_qlora_dataset.py --profile rag-free --stage1 --input data/qlora/v3/current_contract_6200_20261130/qlora_solution_hold_6200.jsonl
```

같은 데이터라도 의미를 수정했다면 이전 PASS를 재사용하지 않아요. 최종 외부 검수·필요한 사람 확인을 받은 뒤 최종 검수 게이트를 다시 실행해야 해요. 사용자 요청에 따른 공유 대상은 기존 원격 브랜치 **`data/qlora-v4-rag-free`**예요. 검증 영수증의 `commit=false`·`push=false`는 로컬 검증 시점 기록으로 보존해요. 브랜치 공유가 외부 검수 승인이나 학습 실행을 뜻하지 않으며, Linear 쓰기·학습·PR 생성은 별도예요.
