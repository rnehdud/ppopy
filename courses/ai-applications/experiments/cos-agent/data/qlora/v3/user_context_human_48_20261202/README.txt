사람처럼 일관된 가상 사용자 · 신규48턴 / 합본96턴 — 2026-12-02

현재 산출물
- 신규48턴: 실제 개발 API 입력 + 별도 작성한 한국어 교사 답변입니다.
- 기존 수정48턴(a2120a08...)은 그대로 보존했습니다. combined_96.jsonl은 기존48+신규48의 검수용 합본입니다.
- data_only/의 train42 / val_internal6은 신규48만 담습니다. 합본96은 train80 / val16입니다.
- 같은 가상 사용자의3회 방문은 같은 분할에 묶었습니다. 90/10 본학습 분포를 주장하지 않습니다.
- 새48의 AFA 모드는 solution33 / hold15, 합본96은 solution59 / hold37입니다.
- 전건 source_origin=new_synthetic, human_review=unreviewed, critic_status=unreviewed, training_ready=false입니다.

완전 무작위가 아닌 이유
- 가상16명에게 안정5/건조4/미상3/마찰습관2/국소불편2의 조건을 배정하고 seed로 섞었습니다.
- 이 분포는 개발용 커버리지 설계이지 실제 이용자 비율이나 실패 확률이 아닙니다.
- 각 사용자는 현재 카탈로그의 같은 제품ID/버전·아침/저녁 회차를3회 방문에서 유지합니다.
- 전체2,929개 카탈로그에서 이번에23개 제품이 선택됐습니다. 모델 학습/실제 제품 적합성 검증은 아닙니다.
- 일반 얼굴 루틴 시뮬레이션에 맞춰 이름상 눈·입술·바디·헤어·아동 전용 제품은 선택 풀에서 제외했습니다.
  원본 카탈로그 분류를 수정한 것이 아니고 단순 시나리오 필터이므로 검증된 제품 용법을 뜻하지 않습니다.
- 대부분의 답은 반복 방문에도 유지합니다. 건조/마찰 조건 일부의 보고 방식만 제한적으로 바뀝니다.
- 피부 상태 UI에는 dry라는 선택지가 없으므로 이를 만들지 않았습니다. 건조감은 실제 skin.dryness 질문에서 보고합니다.
- 안정형 사용자에게 임의의 지속 통증을 부여하지 않습니다. 지원하지 않는 질문값/미공개pH·양은 unknown으로 남깁니다.
- 이번 최종 캡처에는 답 재선택 이벤트0개입니다. 재선택을 시도하는 코드가 있다고 실제 정정이 발생했다고 말하지 않습니다.
- 같은 문진 내 버튼 답 간격20~120초, 재방문1시간~10일입니다. 이전 배치처럼 모든 버튼을 수일 간격으로 답하게 하지 않습니다.
- KST 방문 시작 창은08/12/20시 ±2시간입니다. 오전/정오 창은 겹치며 구간 길이에 비례한 샘플링입니다.
- 기록 시각은 명시적 합성 시계이고 실제 사용 시각 occurred_at은 null입니다. 인증/session 만료는 실제 시계를 유지합니다.

실제 경로와 선별 이력
- 기존 인증/API/Catalog/ReviewHub/AFA/CPU 기본 RAG를 실행했습니다. AFA/KB/검색/원래 SLMRequest/기존 안전 게이트 수정0입니다.
- 모델 HTTP만 캡처용 모의 응답입니다. 실제 Qwen 생성/임베딩/리랭커/GPU 품질 시험이 아닙니다.
- 서버의 현재6필드에 읽기 전용 user_context만 추가합니다. 날씨/KB 판단 필드를 넣지 않습니다.
- 실제 답변 쓰기233회에서48개 SLM checkpoint를 수집했습니다. 질문 진행을 강제로 종료하거나 모드를 바꾸지 않았습니다.
- 문맥 상한8이벤트/4500UTF8바이트를 요청했고 실제로는2~5개가 선별됐습니다.
- 과거 방문 이벤트가 모델에게 실제 전달된 행은12/48개입니다. DB에48개 방문이 있어도 SLM이 전부 읽은 것이 아닙니다.
- 나머지는 범위/용량 선별 뒤 현재 방문 답만 남은 경우입니다. 외부 persona·visit_index·전체DB를 교사 정답의 추가 사실로 쓰지 않습니다.
- 각 교사는 support_event_indices로 실제 전달된 이벤트에 연결하고, 패키지에는 그 실제 event_id도 저장합니다.
- 과거값이 보이면 현재값과 비교하되 실제 수행·개선·악화·원인으로 확대하지 않습니다.
- 입력의 제품 불편 exception+mode solution 사례는 원본 그대로 두고 review_flags에 표시했으며 교사는 새 사용권고를 하지 않습니다.
- CPU 기본 검색의 관련성이 약한 경우가 있습니다. 있는 문헌을 억지로 현재 행동의 근거로 인용하지 않습니다.
- 따라서33solution이33개의 새로운 행동조정 권고를 뜻하지 않습니다. 문맥 충실성과 한계를 가르치는 미검수 교사 예제입니다.

길이와 검증
- pinned Qwen3.5-9B native tokenizer / thinking=false / CPU측정입니다. 실제 forward/backward/VRAM 시험은 아닙니다.
- 신규48 입력: 중앙4516.5 / p95 5154 / 최대5261토큰. 교사 답변 포함 최대5398토큰입니다.
- 신규48의2048초과45 /4096초과31 /6144초과0입니다. 2048로 학습하면 다수 답변이 잘립니다.
- 기존48과 합쳐도 최대값은 기존5767토큰입니다(원문 불변+두 측정 결과에서 도출).
- 원래 계약/serializer/API 원문 일치, 기존 정적 guardrail, 실제RAG청크, 지원이벤트 존재, 시간·제품/계정 그룹 분할을 검사했습니다.
- 모델의 실제 labels는 system/user=-100, assistant만 target인 것을48행 확인했습니다.
- 사용자 일관성 정책 단위검사4 passed, 원본 source manifest checked27/failed[]입니다.
- 작성자가48개의 선택된 입력·교사·인용을 읽었지만 독립Critic/사람승인 PASS를 만들지는 않았습니다.

48턴 × 1,000으로 확대하기 전
- 현재 core_request가 다른 조건은20개이고 UUID/시각만 무시한 가시입력은28개입니다.
- 48행은48개의 독립 상황종류가 아닙니다. 반복방문 대비를 보존하되 같은 상태의 중복 가중치를 관리해야 합니다.
- 이번에48,000행 생성/학습/호스팅을 시작하지 않았습니다. 현재 배치의 교사 검수부터 진행해야 합니다.
- 다음 배치는 다른 seed와 가상계정을 사용하되 제품/질문/조건/이력관계의 중복을 전역 집계해야 합니다.
- ID에 seed를 포함해 파일끼리 충돌하지 않게 했지만 ID가 다르다는 이유로 새 시나리오라고 세지 않습니다.
- 전역 사용자·시나리오·제품 범위의 train/val 고정 정책을 먼저 정해야 합니다. 현재 사용자 분할은 미노출 유형 성능을 입증하지 않습니다.
- 단순한 상품명·날짜 치환으로48행을1,000번 복제하지 않습니다.

파일
- new_48.jsonl: 신규48 전 행. combined_96.jsonl: 기존48 불변 합본.
- review_48.txt: 실제 모델 user JSON/교사 원문/주장 연결/지원 이벤트.
- critic_requests.jsonl / human_review.csv: 현재 해시 기준 미검수 양식.
- raw/captures.jsonl / actions.jsonl / summary.json: 입력·API답변 동작·seed/시간/프로필/생성코드해시.
- validation/: 구조/중복분포/토큰/실제labels. artifact_receipt.json: 파일 해시.
- data_only/: train.jsonl / val.jsonl / dataset_info.json만 있습니다. 코드·DB·암호·토큰·가중치 없음.
- 원문문헌과 재사용 조건은 data/rag/SOURCES.md를 따릅니다. 영어 원문은 번역·변경하지 않았습니다.

재현
저장소 루트: python -m tools.slm_context_human_batch --out outputs/새로운폴더 --seed 2026120202
계정 DB는 outputs에만 보관합니다. 공유하는 것은 captures/actions/summary뿐이며 교사는 실제 캡처 후 별도 작성합니다.
cos-agent: python scripts/build_user_context_human_batch.py --folder data/qlora/v3/user_context_human_48_20261202
cos-agent: python scripts/measure_user_context_tokens.py --input data/qlora/v3/user_context_human_48_20261202/new_48.jsonl --output data/qlora/v3/user_context_human_48_20261202/validation --tokenizer-path <이미 내려받은 pinned snapshot>
cos-agent: python scripts/finalize_user_context_human_batch.py --folder data/qlora/v3/user_context_human_48_20261202
실제 실행은 기존 project venv와 별도 CPU tokenizer 환경을 사용했습니다. uv가 PATH에 없어 uv 명령을 실행했다고 하지 않습니다.
API 동작은 seed 재현이지만 리뷰UUID/DB salt는 달라 파일 byte-identical 재실행은 보장하지 않습니다.

제작 중 보정
- 초기 출력에서 미지원 dry 선택값과 기본 분류의 속눈썹용 제품 등이 드러나 최종 캡처 전에 사용자 정책/시나리오 풀만 보정했습니다.
- 초기 캡처는 outputs에 보존하고 최종 캡처만 공유합니다. 운영 알고리즘/KB/카탈로그 사실을 정답에 맞춰 바꾸지 않았습니다.
- JSON 키 순서가 SQLite 저장시 정렬되는 점을 구분했습니다. 실제 model_messages의 원문 순서는 그대로 보존합니다.
- 공유된 배치는48행이며 외부 모델 검수와 사람 확인 후 수정될 수 있습니다.

공유 직전 도착한 팀원 검수와 대량 확대 금지 조건
- 같은 브랜치의138fce4가 기존 pilot48(18dd351)에 대한 Gemini 검수38 PASS/3 FAIL/7 REVIEW를 추가했습니다.
- 해당 리포트를 원문 그대로 병합했습니다. 이것은 새 ctx-human48을 검사한 결과가 아닙니다.
- 리포트는 실제 Qwen Embedding/Reranker와 제품/회차 평탄화·불편 mode 경계를 본 데이터 확장 전 선행조건으로 요구합니다.
- 새48에도 mode=solution+제품불편 exception6건과 무인용 solution24건이 있습니다. 둘은 중복될 수 있습니다.
- 새 교사의 해당 제품 사용권고는 없고 거짓 인용도 만들지 않았지만, 안전한 설명만 반복 학습하는 품질 문제는 별도 남습니다.
- validation/known_quality_gates.json에 대상ID를 공개했습니다. 이48행/96합본/data_only는 승인 학습셋이 아니라 검수용 후보입니다.
- 자동 게이트 통과나 이 파일 제공이 이 조건을 해결했다는 뜻이 아닙니다.48,000턴 자동확대나 학습은 시작하지 않습니다.
