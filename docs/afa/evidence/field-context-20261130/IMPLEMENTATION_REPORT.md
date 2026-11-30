# AFA → SLM 필드 보존 구현 결과

2026-11-30 · 자동 검증 · 관련 이슈 [PPO-40](https://linear.app/ppopy/issue/PPO-40)

[필드 변경안 v2](../../../afa/AFA_SLM_FIELD_CONTRACT_CHANGE_V2.md)의 F01~F07을 **기존 Plan 설명 경로**에 구현했다. AFA 질문 정책과 판정, 기존 보호 저장·복구 경로는 유지했다. 새 솔루션 생성 경로, 사용자 제안 수락 API, 실제 Lambda/아이폰 적용 또는 모델 품질 검증의 완료 보고서는 아니다.

브랜치는 `codex/afa-slm-field-contract-v2-20261130`이다. 원래 작업 디렉터리의 미커밋 변경을 덮어쓰지 않도록 별도 worktree에서 작업했다. 문서 브랜치가 11/14 코드에 기반하여 현재 AFA/Plan 구현이 없었으므로, 이미 개발된 필수 소스를 `ae72def8`(AFA·Plan)과 `f4b6bec3`(현재 인증·DB·UI 의존성)으로 먼저 보존했다. 두 커밋의 기존 최적화를 이번 필드 변경의 새로운 성과로 계산하지 않는다.

## 실제 데이터 흐름

기존 시작 요청에서 읽은 portfolio → 보호된 `routine_source` → 기존 AFA 평가 → 종료 시 `recommendation_plan.context` → 버전 있는 설명 요청 → 기존 생성 응답 검증/템플릿 fallback → 보호 저장과 공개 화면 투영이다.

| 항목 | 구현과 보존 경계 |
|---|---|
| F01 원래 빈도 | `context.routine[].frequency.raw_value`에 `0/1/6/7` 등의 원래 토큰을 보존한다. AFA의 `regular/occasional/unknown`은 `derived_category`로 유지한다. `value_kind=routine_configuration`이며 실제 수행 관찰이 아니다. 원값이 없거나 편집으로 무효화되면 null이며 역추정하지 않는다. |
| F02 미응답 | 원래 `unknown/user_does_not_remember/user_refused`를 유지하고 `nonresponse_reason`으로 구별한다. AFA 응답의 unknown/skipped/declined/conflicting도 원값과 상태를 유지한다. |
| F03 provenance | 사실의 `observed_at/source/reference/validity`를 보존하고 `reused`를 추가한다. 과거 답의 날짜를 오늘로 재작성하지 않으며 누락 메타데이터는 null이다. 정정한 현재 답은 재사용으로 표시하지 않는다. |
| F04 전체 맥락 | 현재 점검의 `routine/uses/facts`를 한 snapshot으로 구성한다. 제품·사용 회차·시간·부위·순서·주간 설정을 보존하고 항목별 사실은 ID로 참조한다. 전체 DB나 과거 대화 원문은 전송하지 않는다. |
| F05 실행 부담 | 전체 `execution`과 항목별 `execution_binding`을 전달한다. UNKNOWN 부담·제약·시작 조건 참조를 보존하고 임의 금액·날짜를 만들지 않는다. |
| F06 종료 상태 | `termination/judgment/unresolved`를 설명 맥락으로 보존한다. 사용자 중단/부분 판정을 충분함으로 변환하지 않는다. 문진 중 생성 호출은 0회다. |
| F07 화면 관계 | 검토된 보유 보습 제품 관계의 ALTERNATIVE/COMPLEMENT·선택 상태를 표시한다. 공개 객체에는 전체 facts/provenance를 넣지 않는다. 생성 당시 `context_display`를 저장하므로 재열람 시 새 표시 config로 재해석하지 않는다. |

화면의 시작 조건은 `afa_context.trigger_labels`에 등록된 정확한 참조만 표시한다. 현재 레지스트리는 비어 있어 모르는 조건을 새로 만들어 표시하지 않는다. 기존 user_report에 따른 BLOCKED/DECLINED 사유는 사용자용 문구로 표시한다. 검토되지 않은 관계·제품 간 임의 대체 가능성은 추가하지 않았다.

## 계약과 호환성

- 설정: `skin_engine/config/afa_context.json`. 내부 snapshot `poppy-context-v2`, 화면 `poppy-context-display-v2`, 설명 wire `poppy-explanation-context-v3`, prompt `poppy-context-explanation-p1`이다. 변경안 v2와 기존 모델 wire v2의 번호를 혼동하지 않는다.
- 기존 `recommendation_plan.py`, `recommendation_slots.py`, `recommendation_explanations.py` 및 AFA v5 정책/판정 소스는 필드 변경 커밋에서 수정하지 않았다. 기존 pin 없는 점검은 원래 경로를 사용한다.
- 신규 점검에는 코드/정책 바인딩을 저장한다. 진행 중 pin이 달라지면 임의 재해석하지 않고 기존 fail-closed 계약을 따른다. 생성 후 publish에서도 바인딩·최신 권한·입력 버전을 확인한다.
- 기존 v1/v2 모델에 새 필드를 몰래 추가하지 않는다. 새 경로는 명시적인 `ContextHTTPProvider(endpoint, model, revision=...)`와 `ExplanationChoice` 주입을 필요로 하며 불일치 provider에서는 템플릿으로 복귀한다.
- HTTP 전송은 기존 OpenAI-compatible 형식, 비스트리밍, 재시도·리다이렉트 없음, 전체 배치 공통 deadline, 응답 바이트 제한, 요청/plan/revision receipt 검증을 적용한다. 실제 모델 대신 로컬 합성 HTTP 서버로 wire를 검사했다.
- 모델 출력은 기존 설명 slots 계약이다. 임의 DB 패치·새 필드·수락 상태를 받을 수 없다. 의미 검증 allowlist와 generation은 기존 OFF를 유지한다. 텍스트가 구조 검사를 통과하는 것만으로 새로운 사실/행동의 의미적 안전을 증명하지 않는다.
- DB 컬럼/SQL 마이그레이션은 없다. 기존 암호화된 입력/결과 저장을 재사용한다. 재열람은 저장 결과를 읽으며 모델을 다시 호출하지 않는다. 생성 결과를 사용자 실제 수행 이력으로 쓰지 않는다.

## 처리 비용

기존 portfolio 읽기와 준비된 AFA environment를 재사용한다. snapshot은 문진 종료 시 구성하며 질문마다 전체 context를 복사하지 않는다. 정적 코드 hash는 캐시하고 항목별 중복 facts 대신 참조를 전송한다. 구 설명 봉투를 만든 뒤 새 봉투로 재직렬화하는 중간 처리를 없앴다. 추가 DB 왕복·추가 모델 호출·재시도는 없다.

`performance.json`은 합성 3제품의 완료 평가를 구/신 경로 번갈아 30회씩 측정한 로컬 결과다. 중앙값은 **17.988 → 18.387ms**, p95는 **19.597 → 19.667ms**였다. 작은 표본의 기기 내 CPU 비교이며 Lambda·네트워크·SLM 추론 시간이나 2초 목표 달성으로 해석하지 않는다.

보호된 결과 JSON은 **46,963 → 61,444바이트**, 설명 packet은 배치당 **16,165바이트(2배치)**였다. 맥락 추가로 저장량·모델 입력은 증가한다. 요청 packet 상한은 **49,152바이트**이며 초과 시 `CONTEXT_INPUT_LIMIT`으로 생성을 보류하고 잘라내지 않는다. 상한은 토큰 예산/실제 모델 품질 검증을 대체하지 않는다. 전체 context는 각 독립 모델 요청에 한 번씩 필요하며 배치 간 전송 중복까지 제거한 것은 아니다.

## 실행 검증

- Python 회귀 **197 passed, 3 skipped**: AFA 기존 분기·질문 순서, 0/1/6/7/미응답, 원래 provenance·재사용/정정, 전체 맥락·부담·중단, 크기 제한, 홀수 항목 한도, stale/추가 필드 거절, 실제 PostgreSQL 보호 저장·재열람·타임아웃/취소/입력 변경 복구를 포함한다. `python-tests.log`에 원결과를 보존한다.
- 3 skip은 명시적 PostgreSQL 17이 필요한 MAINTAIN lock 검증이다. 이번 환경은 임시 PostgreSQL 16.2이며 PG17 통과로 계산하지 않는다. 나머지 PG 거래 테스트는 실제 임시 DB에서 실행했다.
- React **29 passed**(안내 5, 회원 패널 24). TypeScript와 Vite build 통과. 기존 비동기 테스트의 React act 경고는 로그에 남겨 두었으며 경고 0이라고 주장하지 않는다.
- 실제 React 회원 컴포넌트의 합성 화면 **18회**: 360/390/430px × 변경 전 관계/변경 후 관계/긴 문구/빈 상태/로딩/오류. pageerror·가로 넘침 0. 대표 전후 이미지를 동봉한다. 합성 관계·조건은 렌더링 확인용이며 임상 관계 검증·실제 아이폰 검증이 아니다.
- 출시 보드 validator 110 tasks 통과. 이력 보드가 참조하는 기존 로컬 증거는 원 작업 디렉터리 파일을 읽기 전용 링크로 확인했으며 누락 증거를 새로 만들거나 이번 Git에 혼입하지 않았다. 새 checkout에 과거 로컬 증거까지 모두 포함됨을 뜻하지 않는다.
- 검토 중 현재 답의 reused 판별에서 변수 이름 충돌과 홀수 max_units의 마지막 batch 초과를 수정하고 전용 회귀를 추가했다. 초기 구 브랜치의 인증 의존성·낡은 질문 기대값은 현재 기존 소스와 맞춘 뒤 재검증했으며 권한 기준을 완화하지 않았다.

재현 명령은 `status.json`에 기록한다. 성능/화면 도구는 `tools/review_tests/field_context_performance.py`, `field_context_preview.cjs`다. 화면 도구는 로컬 Vite 5187을 사용한다.

## 남은 작업과 롤백 범위

1. 실제 SLM에 새 wire/prompt를 연결한 품질·토큰·지연 검증, 필요 시 학습/평가 데이터 직렬화 갱신. 현재 모델 활성화·훈련·GPU 호출 0이다.
2. 실제 Lambda와 아이폰에 적용한 저장/재시작/재열람 및 지연 검증. 이번 요청 범위의 Git 공유와 배포는 구분한다.
3. 변경안 3.3의 **Plan 없는 RAG+솔루션 경로**는 별도 팀 `v3_contracts.py`/PPO-40 계약으로 남는다. 이번 설명용 context에는 Plan 판정/실행 결과가 있으므로 팀 SLMRequest에 그대로 연결하면 안 된다. `kb_judgments` 금지 계약을 변경하거나 우회하지 않았다.
4. 구조화된 제안의 부분 수락·실행 계획 쓰기·후속 실제 수행 관찰은 별도 단계다. 변경안 수용 사례 13/16/17 및 새 솔루션 통합까지 모두 완료했다고 처리하지 않는다.

`new_reviews_enabled`를 false로 돌려 신규 진입을 중지할 수 있지만, 이미 시작한 새 점검의 pin/reader를 제거하면 안 된다. 정책 변경으로 기존 pin이 달라진 진행 점검을 완료하려면 해당 원 버전이 필요하다. 저장 결과는 고정된 공개 표시와 기존 reader를 유지한다. 모델 generation/research/운영 공개 플래그는 이번에 켜지 않았다. 보드 P3-A05는 verifying를 유지한다.
