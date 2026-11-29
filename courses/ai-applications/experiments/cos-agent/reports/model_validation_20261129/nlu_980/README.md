# NLU 980건 QLoRA — Epoch 1~5 실제 결과

## 입력과 실행

- 데이터 기준: `a83528f528cc273d4eb50780b7802a66aa58f4f7`, `data/nlu/v1/nlu_sft_v1.jsonl`, SHA-256 `b4d202e7283576f0d41c73821e4c143d030725be2856d6604d75b19ffb29f7c8`.
- 980건 = train 882 / val_internal 98. 140개 scenario family × 7 변형이며 검증 98건은 14 family의 변형이에요. 독립 실제 사용자 98명이 아니에요.
- 원본 모델: Qwen/Qwen3-4B-Instruct-2507, revision `cdbee75f17c01a7cc42f958dc650907174af0554`. 별도 NLU LoRA, NF4 double quant, FP16, r16/alpha32/dropout0.05, 7개 projection 대상, max_seq_length2048, assistant-only loss.
- T4×2 DDP, microbatch 1/GPU, accumulation4, 유효 batch8, 111 optimizer update/epoch. 입력 최대782토큰, truncation0. 공식 chat template와 입력 label -100 마스킹 검사 기록을 보존했어요.
- [최초 Kaggle version6](https://www.kaggle.com/code/linawf/ppopy-nlu-980-qlora-3epoch): 최대3 epoch, peak LR5e-5, cosine. 반 epoch/epoch 말 검증, patience2는 **검증 2회**이며 epoch 2에서 early stop했어요. version은 URL query가 아닌 원본 실행 기록의 버전 식별을 기준으로 확인하세요.
- [연속 Kaggle version2](https://www.kaggle.com/code/linawf/ppopy-nlu-980-qlora-epoch3-5): epoch2 adapter/optimizer/GradScaler/RNG를 복원하고 epoch3~5까지 완료했어요. LR은 저장값 `1.3208380698304181e-5`에서 333 update 동안 0으로 이어졌고 5e-5로 재시작하지 않았어요. 추가 학습 요청에 따라 **연속 실행의 early stop은 비활성**이고 악화 경고와 best 기록은 유지했어요. 새 5epoch 일정으로 처음부터 학습한 실험과 같지 않아요.
- 전체 경과시간(설치·평가·raw 생성 포함): 최초 약1시간34분27초, 연속 약2시간15분33초. 순수 GPU 학습 시간으로 해석하지 않아요.

## 동일 val 98건 자동 지표

| 지표 | E1 | E2 | E3 | E4 | E5 |
|---|---:|---:|---:|---:|---:|
| val loss ↓ | .051051 | .056817 | .057738 | .059298 | .059721 |
| full train loss ↓ | .015118 | .001849 | .000763 | .000533 | .000507 |
| JSON 유효 /98 ↑ | 92 | 91 | 91 | 91 | 91 |
| schema 유효 /98 ↑ | 88 | 86 | 85 | 85 | 85 |
| Stage3 유효 /98 ↑ | 76 | 77 | 76 | 76 | 76 |
| 후보 전체 일치 /98 ↑ | 39 | 56 | 56 | 56 | 56 |
| 슬롯 F1 ↑ | 41.5% | 64.9% | 64.1% | 64.1% | 64.1% |
| 증상 F1 ↑ | 79.1% | 88.9% | 89.9% | 89.9% | 89.9% |
| 제품 F1 ↑ | 36.1% | 28.6% | 33.3% | 33.3% | 33.3% |

F1은 teacher 후보와의 precision/recall 조화평균이에요. 슬롯은 `(variable_id,value,polarity,subject)`, 증상은 `(symptom,polarity,subject,persistence)`, 제품은 `(raw_text,usage_state,matched_catalog_hint)` 비교예요. confidence·evidence span은 이 F1에 포함하지 않으며 다른 계약 검사를 함께 봐야 해요. JSON/schema 실패 시 해당 gold 후보는 FN으로 집계돼요. 정확한 구현은 각 run의 `code/nlu_metrics.py`에 있어요.

**해석:** train loss 하락 중 val loss는 악화됐고 E4~5의 위 지표는 개선되지 않았어요. loss 최저는 E1, 슬롯/Stage3는 E2가 상대적으로 낫고 증상/제품은 E3가 E2보다 조금 나아요. 단일 sweet spot을 모든 목표에 공통으로 확정할 수 없어요. 제품 추출과 schema 오류가 남아 있어요.

E3→E5 raw 문자열은 95/98 동일했어요. 선택 사례에서 타인 제품을 `using`으로 표기하거나 허용되지 않는 슬롯명을 만드는 문제가 지속됐어요. 이는 전체 98건 의미 검수 완료 또는 사람 승인이라는 뜻이 아니에요. 각 raw 파일의 teacher와 generated 원문을 직접 대조할 수 있어요.

## raw·그래프·checkpoint 기록

- [최초 loss 그래프](initial_epochs1_2/results/loss_curves.png), [E1~5 누적 loss 그래프](continuation_epochs3_5/results/loss_curves.png).
- `initial_epochs1_2/results/raw_outputs/`: Base 98 + E1 98 + E2 98, 각 mid 14개.
- `continuation_epochs3_5/results/raw_outputs/`: E3/E4/E5 각98, 각 mid14개. 이 폴더의 Base는 원래 run에서 복사한 것이므로 새 Base 생성으로 중복 집계하지 않아요.
- 각 run의 `results/validation_metrics.csv`, `validation_history.json`, `RUN_COMPLETE.json`, `early_stopping.json`, `best_by_val_loss.json`, `checkpoint_metadata/` 및 `logs/`가 실제 실행 근거예요.
- best E1 checkpoint는 최초 Kaggle run에 있어요. 연속 run 폴더에 E1 가중치가 있다고 해석하지 않아요. 모든 모델/optimizer checkpoint는 이 Git 보관본에서 제외했어요.
- [최초 notebook](initial_epochs1_2/notebook.ipynb), [재개 notebook](continuation_epochs3_5/notebook.ipynb). 이 Git 반영은 학습을 새로 시작하지 않아요.

모델 출력 `human_approved=false`, 의미 전수 검수 미완료 상태를 유지해요. 승인된 학습 데이터와 학습 모델 출력의 승인 상태는 별개예요.
