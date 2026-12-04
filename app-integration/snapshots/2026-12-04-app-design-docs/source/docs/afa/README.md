> 2026-12-03 사용자 일시정지: 기본 모델 250/1000건, step32 162/1000건 생성 결과를 보존했다. 로컬 생성·평가 대기 프로세스 종료 확인. 이번 최종 평가의 Modal GPU 호출은 0회이며 최종 비교는 미완료다. GitHub 게시 없음.

2026-12-04: 기본 앱·회원 점검의 실행 KB를 **0.6.2-draft**로 연결했다. 로컬 코드·패키지 검증이며 운영/아이폰 적용은 아직이다. 연결 경로·검증·한계 (`../launch_evidence/ledger/P3-A05-kb-v062-app-20261204/REPORT.md`, 원본 작업 경로 참조).

> 2026-12-03 사용자 Goal 재개: SFT256 최종 step32와 기본 모델의 독립 1,000건 생성·Modal v14 채점 진행 중. 평가 입력·후보·채점기 고정, 총 $30 내 예산 재배정, GitHub 게시 없음. 실행 기록 (`../launch_evidence/ledger/P3-A05-slm-evaluation1000-20261203/REPORT.md`, 원본 작업 경로 참조)

> 2026-12-03 Modal 의미 채점기 별도 작업: 비공개 배포·회귀 검증 완료. 정상51/52, 오류52/52; 실제 개발 답변48건과 GPU 없는152건 재조회 확인. 합성 반복 교정이며 독립 임상 성능이 아니다. 전체 학습 Goal 일시정지·최종1,000건 미사용·GitHub 미게시 유지. 검증 보고서 (`../launch_evidence/ledger/P3-A05-modal-judge-20261203/REPORT.md`, 원본 작업 경로 참조)

> 2026-12-03 뽀피 SLM 첫 학습 실행: 256건 1epoch·32업데이트, 359.7초 완료. 중간·최종 MLX 어댑터 변환 수치 검증 통과. 개발셋 비교와 독립 1,000건 평가 준비 진행 중이며 품질 개선·앱 적용은 미확정. 계정 한도 $30, GitHub 게시 없음. 실행 기록 (`../launch_evidence/ledger/P3-A05-slm-training-20261202/REPORT.md`, 원본 작업 경로 참조)

2026-12-02 · 총예산 $30, 첫 학습 256건, 독립 평가 1,000건의 [SLM 연구계획서](QWEN35_9B_TRAINING_PLAN_20261202.md). 데이터·GPU 학습·로컬 생성과 의미 채점, 비용 중단 기준을 포함한다.

2026-12-02 · 건조함의 시점·실제 사용 경험에 따른 조건부 질문, 전체 루틴 합성 1,000세션과 분할·SLM 전달 검증. 사용법 (`../../data/afa/routine_sessions_v1/README.md`, 원본 작업 경로 참조) · 검증 원장 (`../launch_evidence/ledger/P3-A05-routine-synthetic-20261202/REPORT.md`, 원본 작업 경로 참조)

2026-11-30: SLM 우선 개선 라운드 보고서 (`../launch_evidence/ledger/P3-A05-slm-first-20261130/REPORT.md`, 원본 작업 경로 참조) · [v2 설명 계약](RECOMMENDATION_PLAN_EXPLANATIONS.md)

# 뽀피 개발 앱 세정·보습·자외선차단 점검

2026-11-30: [확정 안내 계획·항목별 설명 계약](RECOMMENDATION_PLAN_EXPLANATIONS.md)을 실제 회원 저장/공개/화면 경로에 연결했다. 생성 문구는 의미 검수 승인 전 OFF다.

2026-11-29 · candidate-3: 관찰 가능한 얼굴 불편과 버전 고정 관리 역할·실사용 부위에 따른 일시 제한, 보습 기능 보존, 보유 보습 제품 2단계↔1단계 OPTIONAL 비교를 연결했다. G0/G1·기본안 불가 시 REQUIRED 전환·답 수정 철회를 실제 제품의 비개인 사례로 검증했다. 기본 v9·연구 OFF·운영 미배포를 유지한다. [구현 범위](AFA_V5_IMPLEMENTATION.md) · 검증 원장 (`../launch_evidence/ledger/P3-A05-afa-v5-state-plans-20261129/status.json`, 원본 작업 경로 참조).

2026-11-28 · v5 후보를 실제 앱에서 쓰기 위한 10개 작업의 선행 조건·완료 기준·수행 주체를 [앱 적용 로드맵](AFA_V5_APP_ROADMAP.md)에 정리했다. 실제 관계 매핑, 결과 화면, 긴 회차/버전/롤백, Lambda·아이폰 검증과 제한 적용 순서다. 이번 후속은 문서 작성이며 운영 설정을 변경하지 않았다.

2026-11-28 · v5 작업지시서의 복수 결정·질문/행동 부담·P0/P1·G0/G1·유한 계획·보호 저장을 **회원 v10 개발 후보**로 연결했다. 기존 기본 v9 유지, 운영 미배포. 실제 OPTIONAL 대안과 상태별 제한 매핑·Lambda 실측은 남는다. [구현·실제 매핑·검증·후속](AFA_V5_IMPLEMENTATION.md) · 실행 원장 (`../launch_evidence/ledger/P3-A05-afa-v5-20261128/status.json`, 원본 작업 경로 참조)

2026-11-27 · [재점검 사용자 맥락과 목적 선택 삭제](ROUTINE_AGENT_ARCHITECTURE.md#e8--재점검의-사용자-맥락--2026년-11월-27일)를 공개 auth34/AFA v9와 iPhone build7에 반영했다. 목적·고민 선택 없이 미확인 영역을 점검하고, 습관 5개 필드는 범위·유효기간에 따라 재사용한다. 현재 상태·안전은 재확인한다. 실제 앱 저장·새 점검·한 답 수정·앱 완전 재실행 뒤 복원을 확인했다. 배포·실기기 검증 (`../launch_evidence/ledger/P3-A05-context-reuse-release-20261127/status.json`, 원본 작업 경로 참조). `goal=review`와 `concern=unknown`은 기존 입력 계약의 호환값이고 사용자 목적이나 건강 사실이 아니다.

뽀피 전체 서비스 설계는 팀원 v3의 1~6번 영역과 5A·5B·5C를 같은 위치에서 비교할 수 있다. 수정 도면에서 상자를 누르면 기존 설계, 변경 이유, 구현 상태가 열린다. 부가 질문·요청 전환, 공통 확인 후보, 모델 배치와 저장 기준은 [실행 계약 보완](blueprint/index.html#execution)에 있다. [전체 도면과 변경 대조표](blueprint/index.html) · [확대용 SVG](blueprint/ppopy-agent-blueprint.svg)

회원 앱과 팀 CLI를 연결할 때 사용할 입력·출력, 행동별 API·저장소, 정정 및 재열람 경로, B-P03·B-C04 사례를 정리했다. [루틴 에이전트 상세 설계](ROUTINE_AGENT_ARCHITECTURE.md)

회원용 카탈로그 제품을 사용한 점검 10회에서 질문·답과 최종 안내를 차례로 읽을 수 있다. 실제 제품 루틴 점검 사례 (`../launch_evidence/ledger/afa-real-catalog-dialogues-20261119/실제_제품_루틴점검_10가지.md`, 원본 작업 경로 참조)

합성 제품 19종으로 구성한 보유 목록 10개에서 고민별 안내와 실제 사용·보관 안내를 함께 평가했다. 아침·저녁·보유만 하는 제품과 4문항 비교 (`../launch_evidence/ledger/afa-varied-portfolios-20261119/REPORT.md`, 원본 작업 경로 참조)

질문 트리·범주형 응답 모형·PPO·직접 모방·혼합 정책 비교 (`../launch_evidence/ledger/afa-five-methods-20261119/REPORT.md`, 원본 작업 경로 참조)에서 같은 고민과 예산의 결과를 확인할 수 있다.

고민별 질문 선택 실험 (`../launch_evidence/ledger/afa-concern-20261119/REPORT.md`, 원본 작업 경로 참조)에서 같은 합성 루틴의 반복 세안·건조함·덧바르기 안내 도달과 질문 수를 비교했다.

세정·보습·자외선차단의 공통 관찰이 다음 질문과 안내에 미치는 영향을 같은 4문항 예산에서 비교했다. 오프라인 연구용 규칙·PPO 비교와 재현 (`../launch_evidence/ledger/afa-joint-routine-20261119/REPORT.md`, 원본 작업 경로 참조)

개발 앱의 동일 루틴에서 실제 사용·조합·빈도·보관을 고정 순서와 AFA로 비교할 수 있다. 화면 열기·사례 15개·재현 방법 (`../launch_evidence/ledger/P3-A05-afa-use-context-20261118/REPORT.md`, 원본 작업 경로 참조).


11월 18일 검증 당시 공개 auth27의 루틴 전체 AFA는 **v2**였다. 당시 후속 개발 후보 **v3**는 미확인 빈도의 실제 사용 확인·복수 변화·제품별 행동 선택을 보완했다. 주간 일정·상태 질문·저장 이력 연결과 검증 (`../launch_evidence/ledger/P3-A05-ui-ux-overnight-20261118/REPORT.md`, 원본 작업 경로 참조). 질문 선별·실제 화면 비교 (`../launch_evidence/ledger/P3-A05-afa-guidance-contrast/REPORT.md`, 원본 작업 경로 참조).


현재 개발 기본 진입은 루틴 전체 AFA (`../launch_evidence/ledger/P3-A05-whole-routine-afa-20261117/REPORT.md`, 원본 작업 경로 참조)다. 제품·회차나 점검 주제를 먼저 고르지 않는다. [로컬 검토 화면](http://127.0.0.1:62110/kb-app-development.html). 아래는 보존된 다섯 개별 점검과 이전 검증 결과다.


확인된 얼굴 루틴에서 제품과 아침·저녁 회차를 정하고 세정, 보습 또는 자외선차단 방법을 점검한다. 제품 교체, 성분·함량 평가, 다른 회차의 루틴은 이 점검의 범위 밖이다. 기존 전체 루틴 점검과 별도로 열 수 있다. 성인 합성 계정과 공개 카탈로그를 쓰는 로컬 개발 기능이다.

## 실행과 복귀

저장소 루트에서 API를 실행한다.

```sh
python3 -m skin_engine.kb_preview.app_server --afa --directory build/cleansing-afa/app
```

별도 터미널에서 기존 개발 프런트엔드를 실행한다.

```sh
cd frontend
VITE_APP_MODE=kb_app_development VITE_KB_APP_PREVIEW=true VITE_CARE_API_PROXY_TARGET=http://127.0.0.1:62009 ./node_modules/.bin/vite --host 127.0.0.1 --port 62010 --strictPort
```

[개발 앱 열기](http://127.0.0.1:62010/kb-app-development.html). 개발 계정 A를 선택한다. 빈 계정은 ‘빈 계정에 실제 제품 3종 검토 목록 불러오기’를 한 번 누른다. ‘테스트 화면 보기’ → ‘현재 상태로 루틴 점검’ → 제품·부위·회차 확인 → ‘점검할 사용 방법’에서 원하는 항목을 선택하고 해당 회차의 점검을 연다. 선택 목록은 보유 제품의 카탈로그 역할과 확인된 아침·저녁 사용을 따른다.

‘강하게’와 ‘둘 다 없어요’를 차례로 선택하면 문지르는 힘을 줄이는 안내가 나온다. ‘세안 답변 수정’에서 답을 ‘부드럽게’로 바꾸면 물기 닦는 방법을 확인한다. 중간에 마쳐도 같은 날 같은 개발 계정·회차에서 이어갈 수 있다. ‘개발 계정 B’로 전환하면 B의 자료만 열린다. API 실행 옵션에서 `--afa`를 빼고 재시작하면 기존 질문 화면으로 돌아간다. 한 저장 디렉터리는 개발 서버 한 개가 사용한다.

## 세 영역의 적용 범위

| 영역 | 점검할 사용 방법 | 필요한 근거와 결과 |
|---|---|---|
| 세정 | 세안 방법 | B-C02에서 문지르는 힘·물기 닦기·확인된 손 사용을 근거로 조정 또는 유지를 안내한다. |
| 보습 | 세안 후 보습 시점 | B-M01에서 촉촉할 때 바르는 습관을 유지하거나, 피부가 완전히 마를 때까지 기다리며 건조함이 지속된 경우 도포 시점을 조정한다. 건조한 피부에 바르라는 지시는 우선한다. |
| 보습 | 보습감과 사용량 | B-M02에서 건조 불편이 없고 편안하면 현재 방식을 유지한다. 건조한데 제품 사용량을 일괄 줄였다면 표시 방법에 따라 다시 살핀다. 지속되는 통증·따가움은 보류한다. |
| 자외선차단 | 선크림 도포 부위와 양 | B-P02에서 의도적으로 빠뜨린 노출 부위, 장시간 야외에서의 극소량 사용, 또는 빠짐없이 표시량에 맞춘 사용을 확인한다. |
| 자외선차단 | 선크림 덧바르기 | B-P03에서 장시간 야외 활동, 물·땀·수건 접촉과 실제 덧바른 방식을 함께 확인한다. 반복되거나 심하게 지속되는 눈시림, 개별 지시는 일반 안내를 보류한다. |

같은 회차의 보습 시점과 보습감 점검은 건조함·예외 답을 공유한다. 같은 회차의 선크림 점검은 야외 노출과 예외 답을 공유한다. 새로 답한 항목만 해당 점검 예산에서 차감하며, 수정한 답은 다른 점검을 다시 열 때도 반영된다. 제품·회차·영역이 달라지면 범위를 분리한다. 제품별 SPF·실제 차단 효과, 정확한 도포량(g), 치료·제품 교체는 평가 범위 밖이다.

[보습·자외선차단 질문 설정](../../skin_engine/config/dev_routine_afa.json) · 세 영역 검증 결과 (`../launch_evidence/ledger/P3-A05-routine-afa-20261117/REPORT.md`, 원본 작업 경로 참조)

## 코드와 자료

| 조사한 경로 | 현재 상태와 적용 |
|---|---|
| 제품·루틴 인입과 프로필 | 재사용 가능. `AppKbDevelopment.tsx`의 계정별 portfolio와 `AppBridge.from_portfolio`, 기존 회차·부위 확인, 현재 불편감, 개인 지시와 관측 근거를 읽는다. |
| KB와 판단기 | 재사용 가능. `kb_preview/engine.py`의 컴파일된 B-C02와 `behavior_guidance_v1.json`의 행동·관측·출처를 사용한다. 앱 전체의 예외도 먼저 반영한다. |
| 질문 선택과 답변 수정 | 보완 필요. 기존 유한 선택 정책과 선택기 포트는 전체 루틴용이다. 영역과 회차에 따른 충분성·보류·질문 비용과 수정 이력을 `skin_engine/dev_afa/`에서 다룬다. 기존 선택기는 그대로 호출할 수 있다. |
| 회차별 저장과 재열람 | 보완 필요. `kb_preview/app_store.py`의 계정·토큰·잠금·원자적 파일 교체를 재사용한다. AFA는 진행 중 답과 종료 결과를 별도 키에 저장한다. |
| 자연어 표현·파싱 | 기존 대화 모드 및 로컬 모델 포트가 있다. 이번 개발 모드는 고정된 질문·선택지·KB 문구만 사용한다. 자유응답 해석 및 실제 LLM 검증은 범위 밖이다. |
| 정책 평가 | 이 개발 앱에는 다섯 정책의 공통 종료·비용 비교가 없었다. `tools/evaluate_cleansing_afa.py --topic`으로 `tests/fixtures/afa/`의 다섯 점검을 실행한다. 독립 연구 저장소·운영 회원 기록은 평가에 사용하지 않는다. |

카탈로그는 제품의 역할·식별·확인된 사실을 제공한다. 시나리오 33건(세정 13, 보습 8, 자외선차단 12)은 개발 기대를 기재한 합성 자료다. 전문가 판정이나 이용자 응답 확률 자료는 이번 평가에 없다.

## 세정의 결정 조건과 공통 관측 계약

세정 안내에는 같은 회차의 얼굴 클렌저, 현재 불편감·개별 지시·특수 처치 관련 예외 점검, KB 상태와 근거 S03이 필요하다. 이미 알려진 예외는 먼저 보류한다. 확인된 행동이 생겼을 때만 예외 확인 질문을 열고, 여러 행동이 각각 근거를 충족하면 함께 반환한다.

| 기존 결정 ID | 같은 회차에서 필요한 관측 | 판단 |
|---|---|---|
| `reduce_rubbing` | 강하게 문지름 | 해당 힘 줄이기 |
| `pat_dry` | 물기를 강하게 비벼 닦음 | 물기 가볍게 눌러 닦기 |
| `keep_gentle_cleanse` | 손 사용·부드럽게 세안·가볍게 눌러 닦기 모두 확인 | 확인한 방식 유지 |

손 사용은 출처가 있는 기존 관측만 쓴다. 도구가 미확인인데 나머지 두 답이 부드럽다면 전체 유지 판단을 보류한다. 한 행동의 충분성은 확정된 전제와 KB 결정 상태로 검사한다. 가상 답 분포를 바꿔도 이 검사는 같다.

질문 ID `friction`, `drying`, `context`는 각각 단일 범주형 관측이다. 마지막 항목은 현재 안내의 적용 가능 여부 한 값만 얻으며 어떤 예외였는지는 추정하지 않는다. [레지스트리와 비용 설정](../../skin_engine/config/dev_cleansing_afa.json)에 경로·기본 우선순위·비용·선택지가 있다. 비응답의 모름·거절·건너뜀·해당 없음·충돌을 보존한다. 이미 답한 질문은 자발적 수정으로 바꿀 수 있다. 시각 없는 과거 행동은 오래된 관측으로 취급한다. 같은 서울 날짜, 확인 초안, 회차, 제품 및 KB·판단기·정책 버전이 일치하는 저장본을 재개한다. 문맥이 바뀌면 새 근거로 재평가한다.

질문을 표시한 횟수와 응답에 부과한 비용을 구분한다. 선택·비응답 모두 최초 제출에 1단위, 자발적 수정·중복 제출·새로고침은 0단위다. 기술 오류는 재시도 가능한 오류로 표시하며 보류 지표에 넣지 않는다. 각 영역의 선택형 질문은 모두 1단위이며 이는 개발 가정이다.

## 평가와 검증

```sh
for topic in cleansing moisture_timing moisture_comfort sun_coverage sun_reapply; do
  python3 -m tools.evaluate_cleansing_afa --topic "$topic" --output "build/routine-afa/evaluation/$topic" || exit
done
build/p3_a05_portfolio_test_venv/bin/python -m pytest -q tests/test_dev_routine_afa.py tests/test_dev_cleansing_afa.py tests/test_consumer_api.py tests/test_kb_preview_app.py tests/test_kb_consumer_cleansing_questions.py tests/test_kb_routine_friction_context.py tests/test_kb_preview_onboarding.py tests/test_kb_preview_completion_boundaries.py tests/test_kb_member_rounds.py
cd frontend
./node_modules/.bin/tsc -b
./node_modules/.bin/vitest run src/KbAppIntegration.test.tsx src/AppKbDevelopment.test.tsx src/MemberKbConversation.test.tsx src/MemberKbPanel.test.tsx
```

브라우저 재현은 API에 별도의 빈 `--directory`를 지정하고 위 Vite 서버를 실행한 상태에서 `cd frontend` 후 `node e2e/cleansing-afa.mjs`를 실행한다. 테스트 계정의 실제 상호작용과 저장을 확인하므로 기존 검토용 디렉터리와 분리한다. 브라우저·API를 대체하는 mock을 사용하지 않으며 마지막 검사에서만 네트워크 실패를 주입한다.

11월 15일 첫 세안 점검 검증 이력 (`../launch_evidence/ledger/P3-A05-cleansing-afa-20261115/REPORT.md`, 원본 작업 경로 참조)

- 2026-11-29 MATERIAL·공개 응답·성능 후속 원장 (`../launch_evidence/ledger/P3-A05-afa-v5-followup-20261129/status.json`, 원본 작업 경로 참조), 55개 수용 항목별 상태 (`../launch_evidence/ledger/P3-A05-afa-v5-followup-20261129/acceptance-status.md`, 원본 작업 경로 참조).

- 2026-12-02 SLM 요일·사용 순서 입력 및 실제 생성 (`../../docs/launch_evidence/ledger/P3-A05-slm-schedule-20261202/REPORT.md`, 원본 작업 경로 참조): 시간대별 정렬, 요일/빈도 단위, 보유만 구분. 의미 정확도 개선은 별도 평가.
