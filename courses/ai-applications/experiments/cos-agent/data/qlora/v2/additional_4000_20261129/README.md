# PPO-37 — 추가 SOLUTION/HOLD 4,000턴 후보

**현재 계약 보정본:** 이후 사용자 요청으로 400·1,800·4,000턴을 보정한 [v3 6,200턴 후보](../../v3/current_contract_6200_20261130/README.md)를 별도로 만들었어요. 아래의 4,000턴 원본과 검수 기록은 해당 해시의 역사적 버전으로 보존하며 덮어쓰지 않았어요. 현재 보정본의 승인 대기 상태·분할 적용 조건은 새 README를 확인하세요.

기존 원격 브랜치 **`data/qlora-v4-rag-free`**에 추가하는 별도 데이터셋이에요. 기존 데이터·분할·KB·core를 덮어쓰지 않아요. 최신 main의 계약은 브랜치에 병합해 동기화했으며, 이번 데이터 작업에서 core 규칙을 별도로 편집하지 않았어요.

## 먼저 확인할 상태

**400·기존 1,800·추가 4,000 합본 준비 상태:** [6,200턴 실제 정합성·토큰·마스킹·검수 해시 검사](readiness_6200_20261130/README.ko.md). 구조는 호환되지만 합본 분할·검수 바인딩·신규 승인·2,200턴 전용 로더 때문에 **아직 최종 학습 준비 완료는 아니에요.**

**구조 검증은 통과했지만 최종 승인된 학습셋은 아니에요.** 같은 GPT 계열의 독립 역할 검수 결과, 범위가 모호한 표현 15행과 상황에 덜 맞는 도입부 25행을 **검토 대상으로 남긴 현재 원본**이에요. 40행을 확정 안전 위반/FAIL로 단정하지 않았고, 나머지도 개별 의미 PASS로 승인하지 않았어요. 이번 업로드에서 이 40행을 수정하지 않았어요.

- [최신 검수 보고서: raw 근거·각 주장과의 연결·독해 범위](reviews/diversity_recheck_v2_20261129/README.ko.md)
- [검토 대상 40행의 전체 입력·답변·청크·해시](reviews/diversity_recheck_v2_20261129/focused_review_40_raw.jsonl)
- [전체 4,000행 검수 해시 인덱스](reviews/diversity_recheck_v2_20261129/coverage_4000.jsonl)
- [검수 요약 JSON](reviews/diversity_recheck_v2_20261129/summary.json)

## 데이터와 분포

| 항목 | 값 |
|---|---:|
| 학습 턴 수 | 4,000 |
| SOLUTION / HOLD | 3,100 / 900 |
| 세정 / 보습 / 자외선차단 / 보관·표시 SOLUTION | 각 775 |
| train / val_internal | 3,525 / 475 |
| 가족 ID 수 | 153 |
| Hard Negative | 1,710 |
| 허용 영어 원문 포함 SOLUTION | 1,125 / 3,100 |
| 허용 참고 청크 / 전체 풀 | 95 / 151 |

- 전체 원본: [additional_4000.jsonl](additional_4000.jsonl).
- 데이터만 사용할 때: [train.jsonl](data_only/train.jsonl), [val.jsonl](data_only/val.jsonl), [dataset_info.json](data_only/dataset_info.json). `data_only/`는 이 세 파일만 포함해요.
- 원본 SHA-256: `4d4ff804ef24c6d496877f71cb7d206c1d8d9eb2370b409db0806e50b417bb30`.
- 신규 ID: `syn-sol-1781`~`syn-sol-4880`, `syn-hold-0421`~`syn-hold-1320`.
- 1행은 입력 1개와 assistant 답변 1개로 구성한 학습 턴이에요. **4,000종의 독립적인 실생활 판단을 뜻하지 않아요.** 원칙의 조건 대조·조합 학습이 포함돼요.
- 사용자 상황·assistant는 한국어이며 공식 영문 RAG 원문은 번역하지 않고 유지해요. 합성 제품 표시는 실제 제품의 확인 결과가 아니에요.

## 검증과 학습 설정 주의

- [최신 공식 구조 검증](reviews/diversity_recheck_v2_20261129/structure.json): `--profile rag-free --stage1`, `passed=true`, `error_count=0`.
- [현재 해시의 실제 guardrail·Wire 일치 검사](reviews/diversity_recheck_v2_20261129/summary.json): 각 4,000행 통과. 제공 청크는 실제 151개 풀과 일치해요.
- [업로드 직전 대조](validation/upload_verification_20261130.json): 데이터 원본·train/val·검수 해시를 다시 확인했어요. 기존 source manifest의 작업 폴더 바이트 검사는 Windows CRLF 때문에 27개 불일치였고, Git 원본 바이트 검사는 `checked=27, failed=[]`예요. 모두 줄바꿈 차이임을 대조했으며 KB/원본 파일을 고쳐 결과를 숨기지 않았어요.
- `source_origin=new_synthetic` 100%, `kb_judgments`/`[kb:...]` 미포함. UNKNOWN·개발 미리보기·승인 필요·미저장 경계를 유지해요.
- `human_review=unreviewed`, `critic_status=unreviewed`, `critic_model=null`. 이번에는 다른 모델 계열 전수 Critic이나 사람 승인을 실행하지 않았어요.
- **검수 방식:** 반복 원문 단위를 읽고 전체 행을 무손실 조합 대조했어요. 별도 전체 입력·답변 예시는 39행이며, 4,000행을 하나씩 정독해 의미 PASS한 것은 아니에요.
- [기존 토크나이저 측정](validation/tokens/token_report.json): Qwen3-4B-Instruct-2507 chat template 기준 최대 2,009토큰, 길이 2,048 초과 0행. 기존 길이 **1,800이면 152행이 초과**해요. 모델 추론·GPU 메모리·학습 효과를 검증한 수치는 아니에요.
- 학습·추론·Kaggle 제출·PR 생성·Linear 갱신은 이번 업로드에 포함하지 않아요.

## 합본과 검수 인계

로컬의 기존 2,200턴과 합친 6,200턴은 [검증 가족·그룹 비율 문제](validation/combined6200_structure.json)가 있어 별도 검토 대기예요. 사용자가 선택한 **추가 4,000턴 별도 보존 / 합본 분할 별도 검토**를 유지해요. 수치를 맞추려고 가족이나 분할을 바꾸지 않았고, 합본 학습 승인을 하지 않았어요. 이 업로드는 추가 4,000턴만 포함하며, 별도 로컬 400턴을 함께 올린다는 뜻은 아니에요.

우선 40행의 국소적인 표현 범위를 검토하고, 수정하면 새 내용 해시로 다시 검수해야 해요. 다양한 사례를 실제로 학습했는지는 동결 평가셋으로 학습 전·후를 비교해야 하며 이번 검수만으로 입증되지 않아요.

## 공유 파일의 범위

[UPLOAD_SELECTION.json](UPLOAD_SELECTION.json)에 복사한 원본 파일과 SHA-256을 기록했어요. 최종 데이터, 최신 검수의 입력 스냅샷·원문 단위·매핑·의심 사례, 내용 해시 바인딩, 현재 토큰·구조 검사 기록을 포함해요. 최신 검수 스크립트의 공통 해시 의존 파일은 `scripts/additional4000_common.py`에 있어요.

중간 후보·생성자 scratch·과거 중복 스냅샷·캐시·모델 가중치·PDF는 올리지 않았어요. 과거 raw·수정 이력은 원래 로컬 작업 폴더에 보존하며 이 공개 패키지가 중간 생성 과정 전체라고 주장하지 않아요. `input_manifest.json`은 생성 시작 시점의 동결 기록이고, 각 검수 receipt의 실행 여부는 **해당 검수 시점**의 기록이에요.

검수 `snapshot/guide.md`는 원래 위치의 내용을 바이트 그대로 보존한 증빙이므로 내부 상대 링크도 원래 문서 위치 기준이에요. 탐색에는 저장소의 현행 `docs/qlora-synthetic-dataset-guide.md`를 사용하세요.

원문·재사용 조건은 저장소의 [공식 청크 출처 등록부](../../../rag/SOURCES.md)를 따르며, 제3자 PDF는 포함하지 않아요.
