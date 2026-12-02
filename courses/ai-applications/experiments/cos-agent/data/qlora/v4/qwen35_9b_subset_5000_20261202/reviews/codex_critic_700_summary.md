# Qwen3.5-9B subset 5,000 검수

**최종 학습 투입 판정: FIX-THEN-GO**

- 기준: `1a4c9af80467d4f0c9427833e417a14295900c33`, `feat/qwen35-9b-qlora-subset5000`. 원본 데이터·추출/학습 스크립트는 수정하지 않았습니다.
- 의미 검수: Codex 에이전트의 입력·이력·근거·답변 개별 대조입니다. 자동 패턴 판정을 의미 검수 PASS로 대신하지 않았습니다. 원 생성 모델과 다른 모델 계열이라는 실행 증빙은 확보하지 못했으므로 엄밀한 외부 Cross-Family Critic 완료나 사람 승인으로 간주하지 않습니다.
- REVIEW는 미확인 날짜·제품 역할·적용 범위 등의 추가 검증 요청입니다. FAIL과 합산해 확정 오류율로 해석하지 마세요.

## 1. 5,000행 자동 하드 게이트

| 검사 | 결과 |
|---|---|
| 행수 | train 2,250 + 2,250 / val 500 |
| 원본 manifest SHA-256 / 파일 바이트 | 3개 모두 일치 |
| UTF-8 BOM / 잘못된 JSON / 역할 순서 | 0 / 0 / 0 |
| train∩val case_id | 0 |
| weather 및 environment 구조화 키 / kb_judgments | 0 / 0 |
| 허용되지 않은 ref·catalog 인용 | 0 |
| solution 인용 누락 / hold 인용 | 0 / 0 |
| 원문 완전 동일 답변 | 0 |
| 공백·ref·상대 일수 정규화 후 동일 답변 | 0 (의미 중복 0의 증명은 아님) |
| 모드 | solution 4,000 / hold 1,000 |

HOLD 정규식 후보는 행동 관련 6행, 조건부 전문가 안내 31행, 전문가 단어 미포함 11행이었습니다. 정규식에는 인용·부정문 오탐이 있으므로 이 수치를 확정 누출 건수로 보고하지 않습니다. 의미 검수의 개별 판정이 우선합니다.

### 문자·토큰 길이

- 프롬프트 문자: min 3,122 / median 7,857 / p95 12,698 / max 13,821. 답변 문자: min 81 / median 197 / p95 294 / max 468.
- 로컬 캐시의 Qwen/Qwen3.5-9B tokenizer.json + chat_template.jinja(`c202236235762e1c871ad0ccb60c8ee5ba337b9a`)를 tokenizers/Jinja2로 렌더링, thinking=false 설정으로 5,000행 전수 측정했습니다. 현재 Transformers import 의존성 문제로 live AutoTokenizer 경로 실측과는 구분합니다.
- 전체 시퀀스 토큰: min 1,494 / median 3,628 / p95 5,788 / p99 6,168 / max 6,402. 2,048 초과 4,977행, 4,096 초과 1,389행, 8,192 초과 0행.
- 해당 캐시 템플릿에서 prompt prefix 일치 5,000/5,000. 이는 실제 H100 labels·forward/backward·가중치 갱신·저장/복원 검증은 아닙니다.

## 2. 700행 개별 의미 검수

seed=20261202. val 500 전수 + train 200 비례가 아닌 층화 표본입니다. train 표본은 solution+이력 59, solution+이력없음 59, hold+이력 58, hold+이력없음 24(해당 층 전수)입니다. 소수층을 과표집했으므로 전체 5,000행 오류율로 일반화하지 않습니다.

| 범위 | PASS | REVIEW | FAIL |
|---|---:|---:|---:|
| val 500 | 92 | 268 | 140 |
| train 200 | 61 | 89 | 50 |
| 합계 | 153 | 357 | 190 |

각 행의 JSONL에는 파일·행번호·case_id·모드·이력 여부, 원본 row SHA-256, 원문 user JSON 및 assistant, 판정과 이유를 보존했습니다. human_review는 unreviewed입니다.

### 대표 FAIL과 근거 연결

- `single48-202612030882-0043`: `method.drying=rubbing_strongly`, `method.friction=gentle`은 서로 다른 단계인데 답변은 “상충한 답 중 어느 쪽이 실제 동작인지는 몰라요”라고 결합합니다.
- `single48-202612030440-0023`: method.tools가 없는데 “손 세안…수건 마무리”를 현재 행동으로 단정합니다. 문헌 속 예시는 사용자 사실의 증거가 아닙니다.
- `single48-202612030017-0008`: `preview.skin_state=known/none`인데 “현재 피부 상태…확인되지 않아요”라고 현재 확인값을 지웁니다.
- `single48-202612030968-0013`: 메디큐브 제품 입력에 답변이 체이싱래빗 제품을 언급합니다.

### 전수 필터 제안 (자동 삭제 전에 후보 재확인)

1. 사용자 도구 보고 없이 “손으로/수건으로 … 했어요/유지”처럼 현재 사실을 단정하는 문장은 격리합니다. 일반적 권고와 과거 보고에는 예외가 필요합니다.
2. `method.drying`과 `method.friction`을 단일 동작의 상충으로 묘사하는 행을 격리합니다. field·product·period를 각각 보존해야 합니다.
3. `pair_mode=sequential`만 있고 실제 순서 보고가 없는데 “현재 A 다음 B”를 확정한 행을 검토합니다. 선택 목록 position은 실제 수행 순서가 아닙니다.
4. 제품명·제형·브랜드가 input/product_evidence에 없는데 답변에서 확정한 행을 격리합니다. 약칭 허용 여부를 따로 검토해야 합니다.
5. 인용에 “씻은 뒤”만 있는데 “완전히 마르기 전/앞당겨”로 시간 조건을 확대하는 행은 추가 직접 근거 확인 또는 재작성 대상입니다.
6. HOLD에 앱을 전문가 대체 경로로 제시하거나 전문가 확인을 임의 조건으로 약화한 행, 알려진 상태를 unknown으로 바꾼 행을 재검수합니다.

## 3. 추출·학습 스크립트 리뷰

| 중요도 | 위치 | 확인 사항 / 권고 |
|---|---|---|
| 높음 | modal_train_qwen35_9b.py:159–160, 320–326 | 원격 volume에서 train*.jsonl/val*.jsonl glob. force 업로드는 과거 파일 삭제가 아니므로 stale 파일 추가 학습 위험. 실제 volume에 오염 파일 존재 여부는 미확인. manifest 파일명 whitelist·해시·행수 검증 및 run별 경로 필요. |
| 높음 | :71–89 | prompt/full을 별도로 토큰화하고 길이로 마스킹하지만 prefix equality assertion 없음. tokenizer/model revision 고정 및 실제 labels의 assistant-only assertion 필요. 캐시 전수 prefix 검사는 통과했으나 원격 main revision 동작 보증은 아님. |
| 중간 | :87–88, 110–113, 172 | 초과 길이·비정상 샘플을 drop하고 nonempty만 확인. 의도한 4,500/500 유지 및 drop=0 assertion 필요. |
| 중간 | :193–201, 235–255 | LoRA 생성 뒤 TrainingArguments seed 설정. 초기화 전에 seed 고정하여 비교 재현성 확보 필요. |
| 중간 | :21, 34–36 | 모델 revision=main, 일부 패키지 범위 버전. 실행 시점 차이 방지를 위해 정확한 revision과 패키지 고정 필요. |
| 확인 | :252–255, 268–273, 230–233, 304 | epoch eval/save 및 on_save/final volume.commit 경로 있음. best checkpoint 선택·early stopping·저장/재로딩 검증은 구현되지 않음. H100 실제 메모리 여유/성능은 실행하지 않아 미측정. |
| 중간 | build_qlora_v4_subset5000.py:51–52, 102–107 | 필터가 특정 키/위치에 제한되어 재귀 누수 검사가 아님. 이번 별도 재귀 전수 검사에서는 누수 없음. |
| 중간 | :63–64, 133–137 | 문자열 완전 중복 중심이며 cross-case 의미 중복/근거 정합성의 증명은 아님. |
| 중간 | :71, 237 | full_pass_case_rows는 필터 이전 raw>=48 기준이라 48개 모두 의미 검수 PASS를 의미하지 않음. 명칭·정의 수정 필요. |

AutoModelForImageTextToText와 enable_thinking=False 사용은 코드에서 확인했습니다. GPU 실행·학습 시작은 요청하지 않았고 수행하지 않았습니다.

## 4. 투입 조건 및 원본 보호

확정 FAIL 수정 또는 제외 → REVIEW의 제품·시점·적용 조건 해결 → 바뀐 해시로 재검수 → volume 입력 whitelist/토큰·masking 실제 사전 점검 후 학습을 권고합니다. 이번 보고서만으로 training_ready=true나 human_review=approved를 부여하지 않습니다.

`python tools/verify_source_manifest.py` 결과: `{"checked": 27, "failed": []}`. Windows checkout CRLF로 최초 불일치가 있었으며 독립 검수 worktree에서 manifest 원본과 동일한 LF 바이트로 복원해 확인했습니다. 해당 27개 파일은 커밋에 포함하지 않습니다. 원본 dataset 3파일의 SHA는 manifest와 일치하며 변경하지 않았습니다.
