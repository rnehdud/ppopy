날씨 없는 사용자 문맥 파일럿 24턴 — 팀원 검수 안내

현재 상태
- 신규 합성 24턴: solution 18 / hold 6. 네 버킷에 각각 6턴입니다.
- 2026-12-02: 팀원 검수(이전 해시 18 PASS / 1 FAIL / 5 REVIEW)를 반영해 24턴 전부 수정했습니다.
- 이전 검수 원문은 reviews/에 보존했으며 현재 해시의 PASS로 이월하지 않습니다. 현재 전건 재검수·사람 확인 전입니다.
- 모든 행은 source_origin=new_synthetic, human_review=unreviewed입니다.
- 실제 사용자 기록, AFA 판단 실행, 실시간 검색 결과, 9B 생성 결과가 아닙니다.

모델 입력
기존 mode / confirmed_observations / product_evidence / rag_chunks /
allowed_evidence_refs / distractor_refs에 user_context만 추가한 7개 필드입니다.
날씨, kb_judgments, kb_card_context, context_contract_version, 서버 실행 시각,
raw 출력 파일 경로는 모델 user JSON에 보내지 않습니다.
서버의 실험용 전송 계약과 모델에 직렬화하는 계약을 구분합니다.
제품 label_guidance는 해당 합성 제품의 표시 자료이며 KB 판단 결론이 아닙니다.

출력 형식
solution: 핵심 안내 / 근거 및 이유 / 확인이 필요한 한계
hold: 개별 권고 보류 안내 / 필요한 다음 단계
인용은 허용된 ref: 또는 catalog:만 사용하며 H/K/W 인용 형식을 추가하지 않습니다.

검수 파일
1. review_24.txt: 24턴의 raw 입력, 교사 답변, 작성 이유 전체
2. pilot_24.jsonl: system/user/assistant 메시지와 검수용 메타데이터
3. critic_requests.jsonl: 전체 메시지와 content_sha256를 포함한 검수 요청
4. human_review.csv: 사람이 판정과 근거를 기록하는 미검수 양식
5. validation/structure.json: 기존 6개 계약 및 문맥 확장 구조 검사 결과
6. validation/token_report.json, mask_example.json: 토큰 길이와 실제 labels 확인

특히 확인할 내용
- 과거 보고와 현재 보고를 구분하고 오입력 정정을 실제 행동 변화로 오해하지 않는가?
- 제품 선택을 실제 사용으로, 과거 추천을 실행 또는 승인으로 단정하지 않는가?
- 제품·버전·회차·본인/타인 범위를 넘겨 과거 사실을 현재로 옮기지 않는가?
- 확인된 부분은 유지하고 미확인 부분만 한계로 남기는가?
- 실제 문헌이 안내를 뒷받침하며 방해 청크의 개념을 간접 언급하지 않는가?
- HOLD 답변에 제품·루틴·사용 행동 안내가 새어 나오지 않는가?
- 수정 후에는 변경된 content_sha256로 다시 검수하는가?

분할과 길이
- train 20 / val_internal 4: 파일럿 네 버킷에 검증 1턴씩을 배정한 분할입니다.
- 비율은 83.3/16.7이며 본 데이터의 90/10 분할을 주장하지 않습니다.
- 같은 시나리오 계열의 학습/검증 혼입은 구조 검사에서 0건입니다.
- Qwen3.5-9B native template, thinking=false로 수정 후 최대 2,648토큰입니다.
- 2,048토큰을 넘는 행은 17건입니다. 원래의 2,365토큰 측정치는 수정 전 초안 값입니다.
- 실제 system/user labels=-100, assistant만 학습 대상인 것을 24턴 모두 확인했습니다.
- 이는 CPU 토크나이저 확인이며 GPU 메모리·속도·학습 안정성을 검증한 것은 아닙니다.

검사 범위와 보존
- 원래 validate_qlora_dataset.py는 수정하지 않았습니다. 그 검증기가 새 문맥을 승인한 것도 아닙니다.
- validate_user_context_pilot.py가 원래 SLMRequest의 6개 계약과 문맥 확장을 구분해 검사합니다.
- 자동 검사 통과는 교사 답변의 정답성, Cross-Model Critic PASS, 사람 승인이 아닙니다.
- 기존 2,200/2,290턴, 원본 KB/AFA 계약, 과거 실험 자료는 보존했습니다.
- 수정 전 미검수 초안은 outputs/user_context_pilot_24_20261201/drafts/에 보존했습니다.
- data_only/에는 train.jsonl / val.jsonl / dataset_info.json만 있습니다. 실행 코드는 없습니다.
- 제작 과정에서 학습·Modal 배포·Kaggle 실행을 하지 않았습니다. 공유 commit/push 상태는 Git 이력으로 확인합니다.

재검사 명령 (cos-agent 디렉터리)
.venv/Scripts/python.exe scripts/validate_user_context_pilot.py --input data/qlora/v3/user_context_pilot_24_20261201/pilot_24.jsonl --report data/qlora/v3/user_context_pilot_24_20261201/validation/structure.json

문헌 출처 및 재사용 조건: data/rag/SOURCES.md. 합성 제품의 표시 확인은 실제 제품 검증을 뜻하지 않습니다.

공유 범위와 재현
- 이 수정은 팀원 검수가 올라온 data/qlora-v4-rag-free(3eb1d75)에서 분기한 feat/slm-context-pilot48에 공유합니다.
- 기존 승인 데이터, AFA/KB 알고리즘, 원본 SLMRequest/프롬프트/검증기는 보존합니다.
- 이번 공유에는 문맥 전송 실험 계약, 7개 필드 serializer, 작성기·확장 검증기·관련 테스트를 포함합니다.
- 로컬에서 사용하던 WebUI/Modal 서버 전체 또는 HTTP 라우팅 변경을 이 데이터 공유에 섞지 않습니다.
- 기존 기본 API는 그대로입니다. 문맥을 쓰려면 별도 tools.slm_user_context_server를 명시적으로 실행해야 합니다.
- scripts/check_user_context_pilot_tokens.py는 Qwen3.5-9B 토크나이저가 로컬 캐시에 있는 별도 Transformers 환경에서 실행합니다.
- 토큰 검사는 CPU 전용이며 모델 가중치를 로딩하거나 학습하지 않습니다. 데이터만 들어 있는 data_only/는 그대로 유지합니다.

수정 내용과 새 24턴
- 0005/0018 팔 범위, 0009 과거 손 범위를 교정했습니다.
- 0007/0016의 제품 속성은 product_evidence로만 유지하고 product.* 관찰은 제거했습니다.
- 0018은 동행인의 계획과 본인 보고를 구분하도록 다양화했고 0020 persistent는 지속되는 불편으로 고쳤습니다.
- 24턴 모두 명시적 합성 루틴 선택 이벤트·회차·순서를 보강했습니다. 선택은 실제 수행 증거가 아닙니다.
- 새 API 입력 24턴과 합본 48턴 및 변경 전후 해시는 ../user_context_pilot_48_20261202/에 있습니다.
