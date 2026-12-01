무날씨 사용자 문맥 파일럿 48턴 — 2026-12-02

1. 산출물과 상태
- 기존 수작업 합성 24턴 수정 + 실제 개발 API 입력 신규 24턴 = 48턴입니다.
- solution 26 / hold 22. train 38 / val_internal 10. 본 학습용 90/10 분포가 아니라 작은 검수 파일럿입니다.
- 같은 API 사용자 1명의 첫 방문·답변 변경·재방문은 같은 분할에 묶었습니다. 시나리오 계열 누수도 검사합니다.
- 전 행 source_origin=new_synthetic, human_review=unreviewed, critic_status=unreviewed, training_ready=false입니다.
- 별도 Critic/사람 승인이나 GPU 추론·학습·Modal/Kaggle 실행을 하지 않았습니다.

2. 실제 코드와 합성 자료의 경계
- 기존 계약 mode / confirmed_observations / product_evidence / rag_chunks / allowed_evidence_refs / distractor_refs는 그대로입니다.
- 모델 user JSON에 user_context만 추가합니다. 기존 Tier2 reference_question 경로는 기존대로 유지하며 이 48턴에는 없습니다.
- 날씨, kb_judgments, KB 카드, 새 AFA 결론 필드를 넣지 않았습니다. AFA/KB/검색 알고리즘은 변경하지 않았습니다.
- 기존 24턴은 입력과 정답을 사람이 읽을 수 있게 직접 작성한 합성 fixture입니다. 실제 API 캡처라고 부르지 않습니다.
- 신규 24턴은 인증된 개발 API → 원본 Catalog/ReviewHub/AFA → 원본 CPU 기본 RAG → 문맥 projection을 실제 실행한 입력입니다.
- 모델 HTTP 호출만 MockTransport입니다. 캡처용 모의 출력은 교사 정답도 과거 사용자 사실도 아닙니다.
- 교사 답변은 따로 Codex가 작성했습니다. Qwen3.5-9B가 생성하거나 검수한 답변이 아닙니다.
- 데이터 원문은 review_48.txt, raw/api_captures_24.jsonl에 있습니다. 학습 입력은 캡처된 model_messages와 바이트 내용이 같습니다.
- data_only/에는 train.jsonl / val.jsonl / dataset_info.json만 있습니다. 실행 코드·가중치·계정 DB·토큰·암호가 없습니다.
- 영어 출처의 원문은 원문 그대로 보존하고 교사 답변/검수 설명은 한국어로 작성했습니다. 출처·재사용 조건은 data/rag/SOURCES.md를 따릅니다.

3. 시뮬레이터와 기록 시각
- seed=20261202, 개발 계정 8개, review/detail/comfort/combination 각 2명, 제품 역할 cleanser/moisturizer/sunscreen을 사용했습니다.
- 현재 버전 카탈로그에서 1~2제품을 무작위 선택합니다. API의 최대 12제품 전체 조합을 검증한 것은 아닙니다.
- 첫 방문8 / 기존 노출 버튼 답변 변경8 / 같은 사용자 재방문8을 수집했고 실제 입력 쓰기는 93회입니다.
- KST 오전8/정오12/저녁20시 ±2시간 창과 이전 입력 이후 1시간~10일의 교집합에서 시각을 샘플링합니다.
- 오전/정오 창은 겹치므로 허용 구간 06~14시와 18~22시의 길이에 비례한 무작위입니다. 세 구간을 1/3씩 뽑았다고 주장하지 않습니다.
- 사용자별 2026-12-02 08:00에서 시작하는 명시적 합성 기록 시계입니다. 여러 질문의 간격이 누적돼 2027년 날짜도 생깁니다.
- 이는 기록 시각이고 실제 제품 사용 시각은 occurred_at=null입니다. 과거를 실제 날짜에 소급 저장한 것이 아닙니다.
- 인증·세션 만료 시계는 실제 시계입니다. record_clock 주입은 테스트 전용이며 기본 API는 실제 시계를 그대로 씁니다.
- API 요청 순서와 선택은 seed 재현 가능하지만 리뷰 UUID/DB salt는 실행마다 다릅니다. 파일의 byte-identical 재실행을 주장하지 않습니다.
- 개인별 이력을 product_id+version으로 제한하고 모의 추천 출력은 다음 입력에서 제외합니다. 이력 누락은 과거가 없다는 뜻이 아닙니다.
- 버전 차이, 본인/타인, 부위와 정정/행동변화 구분의 나머지 대조 사례는 기존24가 담당합니다.

4. 드러난 한계 — 팀원에게 넘길 raw
- ctx-sim-0002/0017: 제품·회차별 불편 답은 예인데 flat 현재 슬롯은 ordinary인 경우가 있습니다.
- ctx-sim-0005: 불편 답 exception이어도 원본 AFA mode=solution입니다. 해당 교사는 사용 권고 없이 사실/한계만 설명합니다.
- skipped/conflicting/not_applicable이 원본 API에서 state=known인 경우가 있습니다. 선택 토큰을 실제 행동이나 증상 없음으로 바꾸지 않습니다.
- 일부 검색 문헌이 마찰/도포 질문과 맞지 않습니다. 현재 CPU 기본 검색을 Qwen embedding/reranker의 운영 품질로 해석하면 안 됩니다.
- 잘못된 근거를 억지로 인용하지 않았고 AFA 모드를 임의 변경하지 않았습니다. 관련 행의 review_flags를 검수해야 합니다.
- 새 solution 8턴은 이런 문맥 경계를 확인하는 보수적 예제이며 8턴 모두 유용한 새 루틴을 추천한다는 뜻이 아닙니다.
- 위 raw 불일치를 AFA 담당자와 확인하고 의미 검수까지 끝내기 전에는 이 합본을 학습 승인 데이터로 쓰지 않습니다.

5. Qwen3.5-9B 한도와 실측
- 48턴은 서로 독립적인 예제 수이지 한 요청에 들어가는 과거 대화 48턴이 아닙니다.
- 공식 config의 text_config.max_position_embeddings=262144입니다. native 문맥의 입력+출력 합계 기준입니다.
  https://huggingface.co/Qwen/Qwen3.5-9B/raw/c202236235762e1c871ad0ccb60c8ee5ba337b9a/config.json
- 실제 서버 max_model_len/GPU 메모리/모델 template에 따라 운용 한도는 훨씬 작을 수 있습니다. 현재 호스트를 켜거나 설정을 검사하지 않았습니다.
- 캐시된 native tokenizer, revision c202236235762e1c871ad0ccb60c8ee5ba337b9a, thinking=false, CPU 측정입니다.
- 입력(system+user+생성 prefix): 최소1525 / 중앙2197.5 / p95 5354 / 최대5632토큰.
- 교사 답변 포함: 최소1594 / 중앙2314 / p95 5491 / 최대5767토큰.
- 실제 입력 이력은 1~7개 이벤트입니다. 이벤트는 전체 대화 턴이나 전체 DB 기록 수와 다릅니다.
- 2048 초과38행 / 4096 초과10행 / 6144 초과0행 / 8192 초과0행. 입력+출력 여유1024가 8192를 넘는 행도0입니다.
- 이 파일럿에 한해 SFT max_seq_length=6144 이상이면 잘림0입니다. 실제 학습 VRAM과 속도는 별도 시험이 필요합니다.
- 서빙을 8192로 구성한다면 입력7168 + 출력1024의 예산을 쓸 수 있습니다. 8192가 현재 서버의 확인된 값이라는 뜻은 아닙니다.
- 모든 48행에서 실제 labels의 system/user=-100, assistant만 target인 것을 확인했습니다. validation/mask_example.json에 최장 행 전체 labels가 있습니다.
- 고정 '최대 N턴'을 보장하지 않습니다. 문헌·제품 수와 이력 크기가 달라 총 토큰을 재야 합니다.
- 새 CLI는 이력 상한12이벤트/6000UTF8바이트를 기본으로 노출합니다. 이는 토큰 수와 같지 않습니다.
- --tokenizer-path로 로컬 tokenizer를 지정하면 정확히 센 입력이 --max-prompt-tokens(기본7168)를 넘기기 전에 HTTP 호출을 차단합니다.
- 초과 시 현재 facts/문헌을 잘라내지 않으며 기존 개발 API는 invalid_turn_state(400)로 거절합니다. 자동 요약/재시도는 구현하지 않았습니다.
- tokenizer가 없으면 token_budget_checked=false입니다. 이력 바이트 제한만으로 토큰 예산 준수를 보장하지 않습니다.
- 측정과 서버의 모델 revision, native template/thinking, 출력 max_tokens를 맞춰야 합니다. 이 작업으로 운영 정답률·장문 추론 정확도를 검증한 것은 아닙니다.

6. 재현 (저장소 루트, project venv를 사용)
python -m tools.slm_context_pilot_simulator --out outputs/새로운-캡처-폴더 --seed 20261202
계정 DB는 outputs 아래 로컬 전용으로 두세요. raw에 공유할 파일은 captures.jsonl과 capture_summary.json만입니다.

cos-agent 디렉터리:
python scripts/build_user_context_pilot_48.py
python scripts/validate_user_context_pilot.py --input data/qlora/v3/user_context_pilot_24_20261201/pilot_24.jsonl --report data/qlora/v3/user_context_pilot_24_20261201/validation/structure.json
python scripts/validate_user_context_pilot_48.py
python scripts/measure_user_context_tokens.py --input data/qlora/v3/user_context_pilot_48_20261202/pilot_48.jsonl --output data/qlora/v3/user_context_pilot_48_20261202/validation --tokenizer-path <이미 내려받은 Qwen3.5-9B snapshot 경로>

유의: uv가 이 PC PATH에 없어 실제 확인은 기존 프로젝트 .venv/Scripts/python.exe로 실행했습니다. 모델 측정은 별도 CPU Transformers 환경입니다.
검증 명령 결과/제약은 validation/code_checks.json, 원본 manifest 검증은 checked27/failed[]입니다.
이전 팀원 검수 원문은 변경하지 않았고 현재 48행 전체의 content_sha256로 critic_requests.jsonl을 새로 만들었습니다.

7. 공유와 다음 단계
- 브랜치: feat/slm-context-pilot48, 기준 origin/data/qlora-v4-rag-free 3eb1d75. main 직접 커밋/푸시 없음.
- 현재 기존24의 이전 18 PASS를 변경 행에 이월하지 않았습니다. 이전 해시/변경후 해시는 revision_manifest.json에 있습니다.
- 팀원48행 의미 검수 → 위 AFA/검색 경계 합의 → 수정 후 새 해시 재검수 → 그 뒤 별도 학습 여부 결정 순서입니다.
- 이번 작업은 48행까지만이며 400~600행 또는 기존2200/2290 전체 이력 이관을 완료했다고 주장하지 않습니다.

8. 교사 답변 5행 수정 후속 (2026-12-02)
- 작성자의 직접 재검토에서 발견한 FAIL3 / REVIEW2를 반영했습니다. 실제 9B가 생성한 실패가 아니라 교사 작성 오류였습니다.
- ctx-sim-0002: 입력에서 빠진 아침 아니오를 삭제하고 실제 저녁 변경만 사용합니다.
- ctx-sim-0003: 입력에 없는 이전 저녁 불편을 삭제합니다.
- ctx-sim-0012: 모델에게 보이지 않는 재방문 stage/이전 unknown을 삭제합니다.
- ctx-pilot-0008: 현재 용기를 현재 제품으로 좁히고, ctx-sim-0009: 여전히와 불필요한 과거 참조를 제거합니다.
- 전체48행 system/user 입력과 mode/split은 불변입니다. 나머지43행 전체도 그대로입니다.
- 수정 전후 전체 messages/해시/사유와 변경5행 전용 재검수 요청은 reviews/corrections_5_20261202/에 있습니다.
- 이번 검증은 두 데이터 구조 검사/기존 정적 guardrail/입력 불변/실제 tokenizer와 labels/원본 manifest입니다.
- 코드 회귀35통과/Windows권한3실패 리포트는 3832032 때의 보존 결과이며 이 답변 수정 때문에 다시 실행한 것이 아닙니다.
- 5행의 구체 지적을 작성자가 재대조했지만 전건을 독립 PASS로 승격하지 않습니다. 기존 AFA 입력경계와 검색 관련성 문제는 별도 남습니다.
- human_review/critic_status=unreviewed, training_ready=false 유지. 모델 호출·학습·호스팅 미실행입니다.
