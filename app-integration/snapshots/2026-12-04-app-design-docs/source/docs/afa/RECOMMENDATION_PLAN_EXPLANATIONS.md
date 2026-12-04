# 확정 안내 계획과 항목별 설명 계약

2026-11-30 · 구현 정본: `skin_engine/kb_preview/recommendation_plan.py`, `recommendation_explanations.py`, `recommendation_slots.py`. 실행값은 `skin_engine/config/recommendation_explanation.json`, 설명 자료는 `recommendation_explanation_content.json`이다. 이전 구현 (`../launch_evidence/ledger/P3-A05-recommendation-plan-20261130/REPORT.md`, 원본 작업 경로 참조) · SLM 우선 개선 실험 (`../launch_evidence/ledger/P3-A05-slm-first-20261130/REPORT.md`, 원본 작업 경로 참조).

서버 평가기와 기존 AFA가 안내를 결정하고, SLM은 확정된 항목의 설명 후보만 만든다. 질문 선택, 질문 비용, 종료 정책, 임상 판단을 생성 모델로 옮기지 않았다. 기본 설정은 **새 점검의 계획 계약 ON / 생성 OFF / 연구 OFF**다. 로컬 구현 상태이며 이 변경의 Lambda 배포·아이폰 설치는 수행하지 않았다.

## 실제 연결

`member_http` → `member_rounds.start/answer` → `member_afa.assess` → 기존 v9/v11 또는 v10/v12 평가 → `recommendation_plan.build` → `render_core` → `generate/assemble` → 기존 잠금 아래 최신 점검/루틴/근거 검사 → 보호된 turn/admission/result 저장 → `member_afa_public` → `MemberKbPanel` → `RecommendationGuidance`.

새 점검의 서버 문서에 `recommendation_contract`를 고정한다. 필드가 없는 과거 점검의 직렬화는 그대로다. 새 계약을 고정한 진행 중 점검에서 구현·근거가 바뀌면 명시적인 재시작이 필요하다. 완료된 기록은 원래 암호화 결과로 재열람하며 현 규칙으로 덮어쓰지 않는다. 저장된 설명은 원래 plan ID/revision과 결과 digest에 묶인 overlay로 재생한다. 재열람·복구가 모델을 재호출하지 않는다.

보호 저장 schema는 `poppy-kb-choice-plan-result-v1`로 구분하고, 새 reader는 이전/새 schema를 모두 읽는다. 공개 응답은 기존 outer display에 버전 있는 `recommendation`을 더한다. **지원하는 rollback은 새 reader/공개 투영을 유지하고 신규 계획·생성 플래그를 끄는 방식**이다. 변경 이전 바이너리를 통째로 되돌리면 새 기록을 읽을 수 없지만, 알 수 없는 내부 계획을 legacy 응답으로 누출하지 않고 거절한다. 이 reader 호환조건을 포함하지 않은 배포 롤백을 승인한 것으로 간주하지 않는다.

현재 운영 조립의 `CodePolicyChoice`는 계속 모델 호출 없이 기존 단일 트랜잭션 경로를 사용한다. 생성 연결을 시험할 서버는 `compose_candidate_app` 또는 `compose_kb_member_routes`에 `ExplanationChoice(provider)`를 명시적으로 주입한다. 이 경우 기존 claim → 연결 해제 → 추론 → 새 권한 확인/publish 경로를 사용한다. `OpenAICompatibleExplanation`은 HTTPS 또는 명시적 localhost, 응답 64KiB, 비스트리밍, 재시도 없음, 리다이렉트 거절이다. I/O timeout은 config의 15초이며 로컬 MLX의 제한은 토큰 사이에서 확인하는 협력적 제한이다. 모델 선택·활성화·계획을 HTTP 사용자 입력으로 받을 수 없다.

## 계획과 핵심 표시

기존 행동의 검토된 전체 문구를 **원자적인 핵심 템플릿**으로 유지한다. 문장을 LLM이나 문자열 휴리스틱으로 쪼개 필수성·조건·예외를 추론하지 않는다. 기본 규칙의 `when`, 확정 사실, 부위/회차, 원래 source, 실제 결정 status/obligation, 실행 배치와 검토된 관계를 별도로 연결한다. 아직 구조적으로 세분하지 않은 예외는 `exceptions.location=core`, 선택성은 `AS_STATED_IN_CORE`로 명시한다. 이를 완전한 의미 분석이라고 부르지 않는다.

판단 상태, 실행 시점, 설명 상태를 분리했다. 모델 실패는 판단을 UNRESOLVED로 만들지 않는다. LATER도 판단 미완료가 아니다. OPTIONAL인 대안 판별과 이미 결정된 안내의 `must_display`는 다른 필드다. AM/PM·부위가 다른 행동은 합치지 않으며 정확한 행동+회차만 중복 제거한다. AND 보습 기본안과 OR 단일 제품 대안은 기존 구성 결과를 사용한다. 필요한 안내를 부담 점수로 삭제하지 않는다.

같은 유효 계획에 대해 `assemble(...).core == render_core(plan)`을 자동 검증한다. 여기에는 핵심 문구와 조건 바인딩도 포함된다. 설명은 별도 접힘 영역이며 React가 핵심 문장을 모델 문장으로 대체하지 않는다.

## 근거와 최소 입력

질문 중에는 설명 모델 호출이 없다. 완료/중단된 계획의 CONNECTED 단위에만 입력을 만든다. 현재 실제 연결은 **항목에 이미 붙은 근거 ID의 직접 조회**다. 일반 안내의 설명 허용 주장은 해당 서비스 정책의 확정 문구이며, 문헌 제목만으로 임상 설명을 생성하지 않는다. 검증된 제품 표시 경로는 `product_label`과 `label_information_only`로 구분한다. 분류되지 않은 자료는 추가 생성 주장을 허용하지 않는다.

추가 벡터 검색과 Tier2 문서 설명은 이번 실제 앱 경로에서 활성화하지 않았다. 공개 저장소의 관할·판본·노출·농도 제한을 완화하거나 전역 citation allowlist로 바꾸지 않는다. 향후 연결 시 같은 단위별 계약을 지켜야 한다. KB와 RAG의 동일 원문은 독립 검증 자료가 아니다.

v1 입력은 contract/prompt version, plan ID/revision, unit ID, 핵심 행동·대상·시점·조건·예외·관계, 필요한 사실, 허용 주장과 그 항목의 근거뿐이다. v2는 긴 계획·단위 ID를 신뢰된 서버 문맥에 남기고 모델에는 호출별 `U1`·`U2`만 보낸다. 전체 원장, 질문 비용/순위, audit, 개인 문서 전체를 보내지 않는다. 최대 단위 수/입력 크기를 넘는 설명은 기본 문구로 유지한다. 입력 데이터 안의 명령은 권한이 아니다.

설명용 조회 실패와 실제 판단 근거 철회를 구분한다. `withdrawn_evidence_refs` 또는 `reviewed_basis_conflicts`는 서버가 검토한 실제 근거 변경 등록부다. 해당 범위만 UNSUPPORTED로 재평가하고 오래된 핵심 행동을 철회하며 독립 안내는 유지한다. 모델의 충돌 주장은 이 등록부를 변경할 수 없다. 모델 대기 중 등록부·출처·입력·제품이 바뀌면 이전 결과의 publish를 거절한다.

## 설명 응답 및 표시 승인

기존 v1 응답은 `{plan_id, plan_revision, explanations:[{unit_id,status,text,used_fact_ids,used_evidence_ids}]}`다. unavailable 항목만 text 대신 고정 reason을 사용한다. 새 행동/우선순위/판단 필드는 허용하지 않는다. envelope/버전 불일치는 전체 설명 fallback, 누락·중복 단위·다른 항목의 인용·단위의 추가 필드는 해당 단위만 fallback이다. 불명 ID로 행동을 만들 수 없다. v1의 틀린 계획 ID를 유사도·순서로 고치지 않는다.

v2 응답은 `{"items":[{"slot":"U1","text":"설명"}]}`이며 설명 기권은 JSON `null`이다. 불변 서버 envelope가 요청 nonce, 전체 계획 ID/revision, 문맥 hash, 정확한 slot 대응, 입력, 공동 deadline을 묶는다. 모델 밖의 transport receipt가 이 요청의 hash와 완료 시각을 돌려주므로 다른 요청의 U1·늦은 응답이 붙지 않는다. 이 receipt는 모델이 생성하는 필드가 아니다. 외부 HTTP v2 transport는 아직 구현·배포하지 않았으며 현재는 명시적으로 주입한 로컬 provider에서 검증했다. [응답 schema](recommendation_explanation_v2.schema.json).

v2에서 기존 overlay의 `used_fact_ids`·`used_evidence_ids`는 서버가 해당 단위에 연결한 근거다. 모델이 실제로 활용했음을 입증하는 인용 점수가 아니다. 누락·중복·추가 필드·빈 설명은 항목별 실패, 잘못된 JSON은 호출별 실패다. 출력 뒷부분을 잘라 JSON으로 복구하지 않는다. 설명 기권이나 실패는 core·판단·질문을 바꾸지 않는다.

설명 자료는 정확한 core hash와 원문 버전이 일치한 `B-C02:reduce_rubbing`·`B-C02:pat_dry` 두 종류에 연결했다. 검토된 이유를 기본 템플릿에도 동일하게 제공한다. 이 기본 설명을 약한 대조군으로 낮춰 SLM 우위를 만들지 않는다. `CONTENT_GAP`·`NOT_NEEDED`는 서버가 먼저 제외하여 모델 호출을 만들지 않는다. 추가 RAG 검색·DB 왕복은 없다. 자료 버전은 계획 바인딩에 포함되며 과거 저장 결과를 다시 만들지 않는다.

설명은 1개 또는 2개 단위로 유한하게 분할한다. 모든 호출이 같은 세션 15초 deadline을 사용하고, 남은 시간이 없으면 후속 호출을 시작하지 않는다. 모든 core는 설명 호출 수와 무관하게 유지한다. 로컬 provider는 대기열 진입도 잔여 deadline으로 제한하지만 생성 중 시간 제한은 토큰 사이에서 확인하는 협력적 제한이다. 별도 프로세스 hard timeout이나 실제 동시 사용자 처리량을 검증한 것은 아니다.

구조 검증은 의미 검증이 아니다. `display_allowlist`는 계약·모델 revision·adapter·prompt·mapping·정확한 평가 범위·의미 검토와 evaluation ref를 요구한다. 현재 목록은 비어 있다. 이는 생성 기능을 영구 금지하는 설정이 아니라 이번 평가에서 의미 안전성과 설명 유용성을 운영 범위로 승인하지 않았다는 뜻이다. 실제 Qwen 후보를 얻었으며 mock 성공으로 대체하지 않았다.

보호 DB에서 최신 turn/claim/portfolio를 원래 account/history lock 아래 확인하고, 원래 최신 권한 검사를 유지한다. 모델 미호출 경로에도 같은 근거 검사가 적용된다. UI는 AbortSignal과 요청 직렬화에 더해 operation별 step 및 plan revision을 비교해 역순 응답을 거절한다.

## 이전 공개 실험 계약과의 차이

[ppopy 고정 커밋](https://github.com/rnehdud/ppopy/tree/2ee3e631d6e6a3daaa94ae6289a8cbbc1eb524e4)과 [PPO-40](https://linear.app/ppopy/issue/PPO-40)을 읽었다. 그 `SLMRequest`는 `kb_judgments`를 금지하고 전역 hold에서 루틴 지시를 금지한다. **새 계약 `poppy-explanation-v1`은 확정 계획의 제한된 투영을 허용하는 명시적 계약 변경**이다. 구 계약에 KB를 다른 필드명으로 끼워 넣지 않는다. 부분 안내를 구 hold로 보내지도 않는다.

SkinAnalysis와 공개 실험 저장소는 다른 호출 경로다. 이번에 PPO-40, 공개 `v3_contracts.py`, 기존 SFT 데이터 계약을 수정/게시하지 않았다. 아래 변경안은 후속 공유 PR에서 함께 적용해야 한다: 새 request/response 타입과 tests 추가, Runtime에서 판단 후 새 explanation port로 라우팅, 구 solution/hold 학습 자료와 신계약 자료의 분리, RAG 단위별 허용 주장 연결. 이 문서는 그 검토 가능한 계약 변경안이며 외부 공유 완료 기록이 아니다.

## 보관과 후속

내부 계획·출처 해시·설명 overlay는 기존 민감 서비스 기록의 만료/삭제를 따른다. 운영 로그에 payload를 추가하지 않았으며 연구 목적 저장소도 만들지 않았다. 실제 모델 비교 파일은 공개 제품과 고정 합성 입력만 사용한 개발 자료다.

SLM 우선 개선 라운드에서 프롬프트·decoding·기존 QLoRA·추가 과제 학습·대체 7B를 실제 비교했다. 범위와 실패·잠금 평가·자원 결과는 새 실험 원장이 정본이다. AI 검토를 사람 검토로 기록하지 않으며 생성 표시·연구 OFF를 유지한다. 다음 적용에는 설명 자료 범위 보강, 사람 검토, 공유 계약 정합성 및 실제 서빙·Lambda·아이폰 검증이 필요하다. 현재 로컬 결과를 전체 사용자 정확도, 피부 개선 효과 또는 2초 응답 달성의 증거로 사용하지 않는다.
