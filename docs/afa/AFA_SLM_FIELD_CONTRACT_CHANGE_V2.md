# AFA → SLM 필드 변경안 v2

작성: 2026-11-30 (Asia/Seoul)
상태: F01~F07을 기존 Plan 설명 경로에 구현·로컬 검증했다. [최초 구현 보고서](evidence/field-context-20261130/IMPLEMENTATION_REPORT.md). 이후 Lambda 46 / iPhone build 24에 배포했으며 [최신 검증 원장](evidence/field-context-20261130/DEPLOYMENT_REPORT.md)을 따른다. 새 Plan 없는 RAG+솔루션 경로·제안 수락 쓰기·모델 활성화는 별도 미완료다.
기준: 사용자가 제시한 7개 변환·누락 항목과 사실/제안/수락한 계획 구분.
연계: [PPO-40 공통 계약](https://linear.app/ppopy/issue/PPO-40)

## 1. 목적과 변경 범위

사용자 입력과 저장된 루틴의 의미를 AFA, SLM, 화면, 후속 컨텍스트 갱신까지 보존한다.
물리적인 Aurora 컬럼명을 모델에 그대로 노출하거나 DB 전체를 전달하는 방식은 요구하지 않는다.
같은 논리 필드 ID·제품/사용 회차 범위·값·단위·출처·관찰 시점을 유지하고, 경계별 직렬화는 명시적인 버전 매핑으로 관리한다.

기존 AFA의 질문 선택·비용·중요도·생략·종료 알고리즘은 유지한다.
AFA 내부 파생 점수는 사용자 사실로 저장하거나 SLM의 사실 입력으로 승격하지 않는다.
DB/회원 저장·최신 권한·멱등성·만료·복구 경로를 재사용하며, 이 문서 자체로 운영 플래그를 변경하지 않는다.

변경안 v1은 대화에 제시된 누락 표를 가리킨다. 기존 저장소에 같은 이름의 v1 문서가 있었음을 의미하지 않는다.

## 2. 재확인한 현황과 수정안

아래는 2026-11-30 SkinAnalysis 작업 디렉터리 코드 관찰이다.
작업 디렉터리에는 미커밋 구현이 있어, 이 문서의 브랜치 기준 커밋에 해당 구현이 모두 포함된 것은 아니다.
검토한 파일의 SHA-256은 동봉 원장에 기록한다. 필드 누락은 원본 DB 값의 삭제와 구분한다.

| ID | 구간과 현재 상태 | 변경안 | 보존/검증 기준 |
|---|---|---|---|
| F01 | app_bridge.from_portfolio: 빈도 문자열 7 → regular, 1~6 → occasional | 원본 빈도 토큰을 맥락에 별도 보존. 기존 분류는 AFA용 파생값으로 유지 | 주 1회/6회/7회와 0, 미응답을 구별. 기존 AFA 분기 회귀 유지 |
| F02 | 같은 빈도 변환에서 unknown/user_does_not_remember/user_refused가 unknown으로 합쳐짐 | 원본 토큰과 미응답 사유 보존. 상태와 사유를 분리 | 모름·기억 안 남·거절·건너뜀을 상호 변환하거나 부정 답으로 만들지 않음 |
| F03 | 설명 v2의 facts는 field/value/state/scope만 전달 | 존재하는 observed_at/source/reference/validity와 재사용 여부를 버전 계약으로 전달 | 원래 관찰일 유지. 없는 출처·날짜는 null/unknown. 조회·재확인 시각으로 덮어쓰지 않음 |
| F04 | Plan은 안내별 관련 사실만 선별하고 v2도 그 부분집합을 사용 | 솔루션 경로는 Plan과 독립적으로 이번 범위의 맥락 스냅샷 생성 | 전체 현재 루틴의 제품/회차 관계와 관련 응답·제약 포함. 실제 사용 확인 여부 구분 |
| F05 | 설명 v2는 execution_stage만 유지하고 execution_binding·전체 부담 정보를 제외 | 실행 이유·시작 조건·선행조건·제약·부담 근거를 분리해 보존 | LATER에서 임의 시작일 생성 금지. UNKNOWN 부담을 0으로 계산하지 않음 |
| F06 | Plan의 전체 unresolved/judgment/termination은 설명 v2에 없음 | 서버 전체 상태와 모델용 허용 범위·미확인 사실·종료 맥락을 구분해 전달 | 부분/중단 상태를 전체 완료로 해석하지 않음. 모델이 AFA 문진을 다시 열지 않음 |
| F07 | 공개 응답·TS 타입에는 relations가 있지만 안내 컴포넌트에 명시적인 관계 표현 없음 | 대안 묶음·보완 관계·현재 선택·실행 조건을 버전 있는 표시 계약으로 연결 | 대안 전체를 모두 수행할 일로 표시하지 않음. 서로 다른 제품/AM·PM은 합치지 않음 |

### 경로별 정정

- 위 F03/F05의 누락은 **recommendation_slots.py의 설명 v2** 기준이다.
- recommendation_explanations.py의 설명 v1은 facts 전체 복사와 execution_binding 전달을 이미 수행한다. 모든 SLM 경로에서 동일하게 누락된다고 쓰지 않는다.
- recommendation_plan.py 내부에는 전체 judgment/termination/unresolved와 실행계획이 존재한다. 내부 보존과 모델 전달, 공개 응답 전달을 구분한다.
- member_afa_public.py는 의도적으로 facts·내부 provenance·audit를 화면에서 제외한다. 내부 정보를 화면에 전부 노출하는 것으로 해결하지 않는다.
- 현재 보유 루틴의 빈도/주간 계획은 설정 정보일 수 있다. 이를 곧바로 실제 사용 관찰로 승격하지 않는다.

## 3. 책임과 두 생성 경로

### 3.1 공통 맥락

DB 원래 값 + 현재 점검의 확인 응답 → ContextSnapshot → AFA 및 SLM 입력 투영.

ContextSnapshot은 아래 제안의 논리 명칭이다. 아직 존재하는 Aurora 테이블·배포된 DTO의 이름이 아니다.
AFA의 regular/occasional 같은 파생 분류는 내부 계산에 남기고 원래 값과 나란히 보존한다.
기존 저장 데이터에 원래 값이 남아 있으면 그 정본에서 읽는다. 사라진 값을 파생 분류로 역추정하지 않는다.

### 3.2 기존 설명 경로

확정 Plan → 항목별 설명 생성. 행동·조건을 바꾸지 않는 기존 책임을 유지한다.
필드를 추가하면 request validator·스키마·prompt·학습/평가 입력 버전도 함께 변경한다.
엄격한 기존 v1/v2 계약에 필드를 조용히 추가하지 않는다.

### 3.3 새 솔루션 경로

AFA가 허용한 범위의 ContextSnapshot → RAG → SLM 솔루션 → 서버 검증 → 표시/저장.

- AFA는 질문 선택과 정보 수집 종료를 결정한다.
- SLM은 허용 범위에서 사실과 RAG를 조합한다. 사용자 정보 충분성을 재판정해 문진을 재개하거나 새 필드명을 생성하지 않는다.
- 모델은 근거 부족에 대해 해당 주장을 보류할 수 있다. 이는 사용자 추가 문진과 구분한다.
- 기존 Plan/KB 최종 권고를 솔루션 입력의 다른 이름으로 숨겨 전달하지 않는다.
- 전체 judgment와 내부 decision trace는 서버에 보존한다. 모델에는 허용 범위, 미확인 사실, 종료 맥락 등 최소 상태를 명시적으로 투영한다.
- 사용자 중단·예산 종료를 sufficient로 바꾸지 않는다. 전체 HOLD에서는 기존 hold 계약을 지킨다. 부분 생성은 별도 버전 계약이 구현된 범위에서만 허용한다.
- 기존 팀 SLMRequest는 kb_judgments를 금지한다. 이 변경안은 그 계약을 이미 변경한 것이 아니다. 구현 시 PPO-40, 계약 코드·테스트, 프롬프트·데이터 직렬화를 함께 갱신해야 한다.

## 4. 제안 필드 사전

다음은 버전 계약의 설계 필드다. 실제 DB 컬럼 또는 현행 API 필드라고 주장하지 않는다.
필드 매핑 레지스트리는 한 곳에서 관리하며 미등록 필드를 모델 출력으로 추가하지 않는다.

| 묶음 | 필수 의미/제안 필드 | 전달 범위 |
|---|---|---|
| 식별 | schema_version, context_id, context_revision, portfolio_revision, mapping_version | 원본 전체는 서버 보관. 모델에는 필요한 논리 식별자만 |
| 관찰/설정 | fact_id, field_id, value, raw_value, unit, state, nonresponse_reason, value_kind | AFA/SLM 공통 의미. value_kind로 루틴 설정과 실제 사용 자기보고 구분 |
| 범위 | product_id, product_version, use_id, period, body_site | 제품·버전·회차별로 사실 연결. 이름이나 문장 일치로 병합 금지 |
| provenance | observed_at, source, reference, validity, reused, confirmed_at | 원본 없는 값은 null. 모델 reference는 서버에서 원본으로 매핑되는 불투명 fact 참조 |
| 전체 루틴 | routine_uses, routine_relations | 이번 범위의 현재 루틴과 순서/회차. 보유만 함과 실제 사용 확인을 구분 |
| 수집 상태 | termination, unresolved_fields, eligible_scopes, excluded_scopes | 내부 judgment는 서버 유지. 모델은 허용 범위와 미확인 상태만 사용 |
| 사용자 실행 제약 | constraints, constraint_fact_refs | 구매/일정/준비/반복 수행 관련 확인된 사용자 응답 |
| 실행 계획 | execution_stage, execution_binding, burden, burden_basis_refs | 기존 계획은 별도 보존. 솔루션 입력에는 사용자 제약과 독립 검토된 조건만 전달 |
| 결과 관계 | group_id, kind, member_action_ids, selected_action_ids, conditions | 대안/보완·선택 상태의 검증 및 화면 표시 |
| 출력 추적 | result_id, basis_context_revision, model_revision, prompt_version, evidence_refs, fallback_used | 서버 결과와 근거 재현. 사용자에게 내부 처리 설명으로 전부 표시하지 않음 |

관찰의 원래 시각과 사용자 재확인 시각은 별도다. 날짜만 존재하는 데이터에 시·분·초를 만들어 넣지 않는다.
raw_value는 기존 열거형 토큰 보존을 위한 값이다. 이 항목을 이유로 자유문·개인 자료 전체를 전송하지 않는다.
과거 기록의 메타데이터 부재는 missing_metadata로 표시하고 현재 provenance를 소급 생성하지 않는다.

### 전체 맥락과 크기 제한

현재 루틴과 의존 관계를 포함하되 과거 모든 대화·전체 DB를 모델에 넣지 않는다.
한 번 만든 snapshot을 여러 안내가 참조하고, 같은 제품·근거·사실을 항목마다 복제하지 않는다.
범위 밖 자료는 명시적으로 제외하고 전달 한도 초과로 필수 조건이 빠지면 조용히 잘라 생성하지 않는다.
제외 범위·사유를 서버에 기록하고 해당 범위 생성을 보류한다. 한도 값은 config와 평가 결과로 정한다.

## 5. 생성 뒤 컨텍스트 업데이트

| 사건 | 저장 대상 | 갱신하지 않는 것 |
|---|---|---|
| 사용자가 AFA 질문에 답함 | 기존 응답 저장 경로에 사실/설정과 출처·시각·범위 저장 | 미확인 값, 모델 추정 |
| SLM이 솔루션 생성 | 제안 결과와 입력 맥락 버전·근거 | 사용자 실제 사용 빈도·증상·수행 여부 |
| 사용자가 제안 일부 수락 | 해당 항목의 수락 상태와 실행 계획 | 실제 수행했다고 간주한 사실값 |
| 사용자가 나중에 수행했다고 응답 | 새 사용 관찰과 관찰 시각 추가 | 과거 이력 소거·과거 날짜 재작성 |

구조화된 제안은 등록된 제품/사용 범위와 허용된 행동·필드·값만 참조한다.
SLM은 임의 DB 패치·SQL·새 필드명을 출력하지 않는다. 자연어 결과에서 서버가 DB 수정값을 다시 추측하지 않는다.
서버가 proposal_id와 기준 context_revision을 바인딩하고, 사용자가 선택한 항목에 대해서만 최신 권한/맥락 버전/멱등성 검사를 수행해 원래 저장 트랜잭션으로 반영한다.
오래된 결과 수락은 자동 덮어쓰기 대신 재검토를 요구한다. 실행 제약 수정은 관련 계획을 재검증한다.

합성 예: 설정된 A 제품 빈도 '7' → 일시 중단 제안 → 사용자가 수락.
수락 직후 계획은 변경되지만 실제 사용 관찰을 '0'으로 덮어쓰지 않는다.
이후 사용자의 수행 응답이 있으면 그 시점의 관찰을 추가한다. 계획 수락 여부를 다음 AFA에서 참고하되 수행 사실로 취급하지 않는다.

현재 팀 SLMResponse는 content/cited_evidence_refs 등 텍스트 결과 계약이며 구조화된 변경안 계약은 없다.
12/4 기본 범위는 맥락 보존·생성 결과 저장·재열람이다. 제안 수락/실행 계획 쓰기는 별도 단계이며 이 문서로 구현 완료 처리하지 않는다.

## 6. 화면 계약

- 대안은 '둘 중 하나 선택'과 선택 상태를 표시하고, 보완은 함께 필요한 관계로 표현한다.
- 실행 시점과 판단 완료 상태를 분리한다. LATER는 판단 미완료와 같지 않다.
- 확인된 시작 조건·연기 이유만 보여 준다. 조건이 없으면 미확인으로 남긴다.
- 원자적인 핵심 조건·예외를 생성 요약이 덮어쓰지 않게 한다.
- 내부 원장 reference·질문 점수·전체 provenance는 공개 투영에서 제외한다.
- 관계 데이터가 없는 과거 결과는 원래 문구로 재열람하며 새 관계를 추측하지 않는다.
- 관계·조건의 추가는 공개 projector와 TypeScript 검증기 및 컴포넌트를 함께 버전 갱신한다.

## 7. 최소 변경 로드맵

| 단계 | 작업 | 완료 증거 |
|---|---|---|
| 1 | 원래 값/미응답/범위/provenance의 단일 snapshot adapter | F01~F04 보존 비교, 기존 AFA 분기 회귀 |
| 2 | 전체 수집 상태·실행 제약·관계 투영 | F05~F07 검증, 부분/중단/모름 사례 |
| 3 | 솔루션용 버전 계약과 기존 RAG·SLM 연결 | 동일 사실로 생성·근거·의미 비교, 구 설명 경로 호환 |
| 4 | 결과 표시·기존 보호 저장·재열람 연결 | 아이폰 정정/저장/재시작, 재열람 모델 호출 0 |
| 후속 | 구조화된 제안 수락과 실행 계획 갱신 | 최신 권한·버전 충돌·부분 수락·중복 요청·실제 수행 구분 |

스냅샷 생성은 요청당 한 번, 정형 질문 중 생성 호출은 0회로 유지한다.
추론 중 DB 연결·잠금을 유지하지 않고, publish 시 최신 권한과 입력 버전을 재확인한다.
재열람은 저장된 결과를 사용하며 최신 모델로 다시 생성하지 않는다.
기존 기록 reader를 유지하는 플래그 복귀를 설계하고, 신규 저장 포맷을 읽지 못하는 구 바이너리로 무조건 복귀하지 않는다.

## 8. 구현 수용 사례 (전체 목표; 실제 검증 범위는 구현 보고서 참조)

1. 빈도 1/6/7/0이 서로 다른 원래 값으로 SLM 입력까지 유지된다.
2. unknown/user_does_not_remember/user_refused/skipped가 구분된다.
3. 루틴 설정을 실제 수행 관찰로 승격하지 않는다.
4. 재사용 답의 observed_at/source/reference/validity를 보존한다.
5. 누락된 시각·출처는 생성하지 않는다.
6. 같은 제품의 AM/PM·부위가 다른 사실을 병합하지 않는다.
7. 다른 제품의 관련 응답과 현재 루틴 순서를 함께 참조할 수 있다.
8. 용량 초과로 필수 맥락이 빠지면 해당 범위 생성을 보류한다.
9. LATER의 알려진 시작 조건을 보존하고 모르는 날짜를 만들지 않는다.
10. UNKNOWN 부담을 0으로 취급하지 않는다.
11. 중단/부분/전체 HOLD를 전체 충분으로 바꾸지 않는다.
12. SLM이 새 질문·새 필드·확인하지 않은 사용자 사실을 만들면 거절한다.
13. 솔루션 입력에 KB 권고를 다른 이름으로 숨겨 넣지 않는다.
14. 대안 관계를 모두 수행하는 안내로 표시하지 않는다.
15. 생성만으로 사실 또는 수락 상태를 업데이트하지 않는다.
16. 일부 수락은 그 항목의 계획만 변경한다.
17. 계획 수락과 실제 수행을 구별해 다음 점검에서 읽는다.
18. 루틴 수정 뒤 도착한 오래된 생성/수락을 거절한다.
19. 중복 저장·ACK 불확실·권한 철회에 기존 복구 계약을 유지한다.
20. 과거 결과 재열람 시 내용 보존·모델 호출 0을 확인한다.

## 9. 최초 제안 문서 작성 시점의 검증과 출처

이번에 수행한 것은 현행 코드 대조, 7개 항목의 매핑·후속 수용 기준 문서화다.
상기 20개는 후속 구현의 수용 기준이며 통과한 테스트 수가 아니다.
기존 출시 보드 validator는 통과했고 문서 내용·개행·동봉 원장의 소스 해시를 검사한다.
모델 호출·DB 변경·실기기 검증·배포·공통 계약 코드 변경은 이번 문서 작업에 포함되지 않는다.

검토 파일: app_bridge.py, recommendation_plan.py, recommendation_explanations.py,
recommendation_slots.py, member_afa_public.py (skin_engine/kb_preview);
recommendationPlan.ts, RecommendationGuidance.tsx, MemberKbPanel.tsx (frontend/src).
구현 기준 경로가 브랜치에 없으면 이를 현재 배포된 기능의 증거로 사용하지 말고 동봉 원장의 workspace_source 관찰로 해석한다.

[팀 공통 계약](https://github.com/rnehdud/ppopy/blob/main/courses/ai-applications/experiments/cos-agent/beauty_agent/v3_contracts.py)
· [검색 연결](https://github.com/rnehdud/ppopy/blob/main/courses/ai-applications/experiments/cos-agent/beauty_agent/rag/handoff.py)
