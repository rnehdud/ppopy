# Recommendation Plan 없는 팀 호환 미리보기

## 단일 서버 E2E / iOS 사실 브리지 (PR #51 이후)

```powershell
uv run --project courses/ai-applications/experiments/cos-agent --with tzdata python tools/control_plane_preview.py
```

<http://127.0.0.1:4188> 한 곳에서 카탈로그 상담, Proactive Daily, 출력 전용 미러,
합성 iOS 브리지 테스트를 실행합니다. 상단 `/health` 배지는 **설정 상태**이고 원격 준비
완료를 보증하지 않습니다. 실제 답변에는 SLM/RuleBaselineFallback을 별도로 표시합니다.
미러는 GET `/proactive/mirror/latest`만 읽으며 HOLD에서 추천/타임라인을 숨깁니다.

`GET /preview/ios-bridge/sample`은 서버 카탈로그 ID와 합성 사실/3일 전 이력을 제공합니다.
`POST /preview/ios-bridge/turn`의 입력은 `request_id`, `context_as_of`, `field_context`,
선택적 `draft`/`turn`입니다. AFA가 필요한 사실을 추가로 물으면 같은 `request_id`로 기존
`POST /v3/turns` 버튼 계약을 이어 씁니다. Plan/KB 판단은 SLM에 전달하지 않습니다.
원본 `app-integration/overlay/`는 변경하지 않습니다. 과거 사실은 current 관찰로 덮어쓰지
않으며, 미응답은 known으로 변환하지 않습니다. 세션 시각은 명시적으로 받아 KST로 처리합니다.

### 로컬 기준 루틴 승인 (AWS 저장 아님)

완료된 상담에서만 승인 편집기를 엽니다. 변경은 사용자가 직접 선택하며 모델 문장을
루틴 JSON 패치로 추측하지 않습니다. 서버가 Before/After Diff를 계산한 뒤 별도의
명시적 승인 버튼으로 `POST /preview/routine/approve`를 호출합니다.
`expected_revision` 충돌/HOLD/미완료 세션은 409, 잘못된 입력은 422입니다.
실제 변경 전 전체 패치를 검증하므로 부분 적용하지 않습니다.

기준 루틴은 해당 세션의 **별도 인메모리 `preview_routine_baseline`**에만 반영합니다.
기존 문진·추천 원본은 감사용으로 보존하며, 이 변경이 기존 추천을 다시 검증하거나
Daily 추천을 재생성한 것으로 취급하지 않습니다. AWS/DB/iOS로 자동 전송하지 않고,
정규화된 `aws_handoff_payload`만 화면에 표시합니다. 이 구조를 운영 인증/저장 API로
간주하면 안 됩니다. 서버 재시작 시 인메모리 승인 내역은 사라집니다.
모든 응답은 `saved=false`, `persisted_to_db=false`입니다. 추후 AWS 수신 측의 인증,
실제 portfolio revision/제품 버전 검증 및 DB 트랜잭션은 별도 구현 범위입니다.

### 모델 연결과 재현

[Modal 설정 예제](../courses/ai-applications/experiments/cos-agent/deploy/control-plane-modal.env.example)를
참고합니다. `PPOPY_INFERENCE_BACKEND=offline`은 네트워크 SLM 호출을 막는 스위치이고,
URL/키 설정 후 `openai`로 한 줄 변경하면 vLLM 경로를 씁니다. 두 모드 모두 로컬
Tier 1/Tier 2 검색과 HardSafetyGuardrail을 유지합니다. 기본 로컬 RAG는 HashFallback
진단용입니다. Qwen embedding/reranker의 의미 검색 품질 검증으로 해석하지 마세요.
Tier 2의 로딩과 실제 문헌 선택은 다릅니다. 기존 명시적 출처 범위 계약을 유지합니다.

vLLM 0.18의 [서버 CLI](https://docs.vllm.ai/en/v0.18.0/cli/serve/)에 맞춰
`--default-chat-template-kwargs`로 thinking을 끄고 요청에도 같은 옵션을 보냅니다.
서빙은 기존 PPO-51 Epoch 1 BF16 export를 우선 사용하며, 신규 학습/모델 승인을 의미하지 않습니다.

검증 (루트와 cos-agent 경로를 구분합니다):

```powershell
# cos-agent 디렉터리
uv run --locked pytest -q
# 저장소 루트
uv run --project courses/ai-applications/experiments/cos-agent --locked python -m pytest -q tests/control_plane_preview tests/proactive
node --test app-preview/client.test.mjs
python tools/verify_source_manifest.py
python app-integration/checks/verify_overlay.py
python tools/smoke_e2e_preview.py
```

스모크는 로컬 API에 합성 상담/안전 보류/브리지/프리셋/명시적 로컬 승인을 실행하고
결과를 Git 제외 `outputs/e2e-web-ios-bridge/smoke.json`에 기록합니다. 개인 Calendar 제목이나
토큰은 리포트에 저장하지 않습니다. 기본 offline 결과는 모델 추론이 아닌 규칙 대체 결과입니다.

`rnehdud/ppopy`의 `feat/v3-control-plane-afa-v5` **96eb610d9f0861602de02d4949025aeb52925771**에서 만든 별도 작업 버전이다. 공유 브랜치는 `codex/afa-v5-preview-with-catalog`이며 기존 SkinAnalysis 작업 디렉터리, 공개 서버, 아이폰 설치본과 분리되어 있다.

## 실행

저장소 루트에서:

```sh
(cd courses/ai-applications/experiments/cos-agent && uv sync --locked)
courses/ai-applications/experiments/cos-agent/.venv/bin/python -m tools.control_plane_preview \
  --port 4188
```

브라우저에서 <http://127.0.0.1:4188>을 연다. 기본 바인딩은 로컬 Mac이며 인증 없는 이 테스트 서버를 공개 서버로 사용하지 않는다. Node 빌드나 별도 npm 의존성은 없다. V3 API와 UI가 같은 origin이므로 별도 CORS 설정도 없다.

기본값은 저장소에 함께 들어 있는 [2,929개 제품 카탈로그](catalog/README.md)입니다. SkinAnalysis 경로나 개인 파일 없이 실행됩니다. 다른 스냅샷을 쓰려면 `--catalog-root /path/to/catalog-root`로 두 JSON을 포함하는 루트를 지정합니다. 카탈로그와 카테고리 해시가 다르면 시작하지 않습니다. 첫 화면에서 제품·사용 시간·순서를 구성한 뒤 **다음 · 점검 목적 선택**으로 넘어갑니다. 목적을 선택하면 점검이 시작되며, 목적 화면의 **루틴 수정**으로 돌아와도 입력한 제품과 순서는 유지됩니다. 연결 실패나 제품 미선택을 예시 제품으로 대체하지 않습니다.

### 제품을 하나씩 입력하지 않고 테스트 루틴 만들기

```sh
python3 -m tools.generate_preview_routines --count 100 --size 4 --seed 42 \
  --output outputs/synthetic-routines.jsonl
```

실제 카탈로그에서 루틴마다 중복 없이 제품 4개를 뽑고, 목록 순서·아침/저녁·점검 목적을 임의로 지정한 100개 입력을 만듭니다. 같은 카탈로그·seed·size는 같은 입력을 만듭니다. 단순 무작위 샘플이므로 실제 사용자 분포나 적절한 사용 순서를 재현한 데이터가 아닙니다. 피부 상태·증상·사용 경험·정답 라벨은 만들지 않습니다. 확인 상태가 미흡한 제품도 원래 상태 그대로 포함될 수 있습니다.

JSONL의 각 행은 `POST /preview/start` 요청 본문으로 바로 사용할 수 있습니다. 예를 들어 서버를 실행한 뒤 첫 행으로 시작하려면:

```sh
head -n 1 outputs/synthetic-routines.jsonl | curl --fail-with-body \
  -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:4188/preview/start
```

응답 질문에는 `/v3/turns`로 `request_id`, `question_id`, `turn_index`, `choice_id`를 보내 이어갑니다. 동일 서버에서 같은 `request_id`를 다시 시작하면 409이며, 새 실험은 다른 seed 또는 새 세션 ID를 사용합니다. 생성 파일과 별도 manifest는 `outputs/`에 저장되어 Git에서 제외됩니다. 이 명령은 브라우저에 루틴을 가져오는 기능이나 점검 결과 일괄 생성 기능은 아닙니다.

팀의 기존 합성 루틴은 자동 회귀 테스트 또는 별도 CLI `python -m tools.afa_preview --interactive`에서 계속 사용할 수 있다.

SLM 연결은 기존 서버의 `PPOPY_SLM_BASE_URL`, `PPOPY_SLM_MODEL`, `PPOPY_SLM_API_KEY` 설정을 그대로 따른다. 미설정이면 네트워크 모델 호출 없이 팀 fallback을 실행하며, 미리보기 결과 어댑터가 AFA에서 이미 확인한 행동과 미확인 범위를 표시한다. 비밀은 프론트에 전달하거나 저장하지 않는다. 이번 검증은 오프라인 결과 및 기존 팀의 mock SLM 테스트 범위다.

## 연결 경계

```text
app-preview → POST /v3/turns → ControlPlaneV3 → AFA v5
                                               ├ 질문: quick reply 반환
                                               └ 종료: RAG(해당 시) → SLM/기본 안내 → guardrail
                                                     → 미리보기 결과 표시(확인한 AFA 행동·미확인 범위)
```

- `create_control_plane_app()`의 기존 API를 그대로 제공한다. 기존 OpenAPI 경로·스키마는 팀 기준과 동일하며, 루틴·목적 시작용 `/preview/start`와 읽기 전용 `/preview/catalog`를 추가한다.
- 루틴 구성 다음에 선택하는 4개 목적(review/comfort/combination/detail)은 `/preview/start`로 받아 첫 AFA 실행 전에 `context.goal`에 반영한다. 목적별 어댑터가 점검 대상·후속 질문·결과 범위를 선택하며 v5의 순위·중단 알고리즘은 재사용한다. 목적을 고르지 않으면 시작하지 않는다. 기존 세션 ID로 목적을 덮어쓰는 요청은 409로 거절한다. 목적 변경은 새 점검을 시작하며 이전 답을 무작정 재사용하지 않는다.
- 후속 요청은 `RuntimeTurnRequestV3`, 응답은 `RuntimeTurnResponseV3`다. `request_id`는 팀 구현상 세션 키이며 매 버튼 응답마다 새로 만들지 않는다.
- 질문은 서버의 scoped `question_id`, `choice_id`, `turn_index`로 응답한다. 현재 답으로 마치기는 팀 CLI와 동일하게 `afa.stop/stop`을 보낸다.
- 핵심 답변만 큰 버튼으로 표시한다. 모름·건너뛰기는 보조 동작, 거절·해당 없음·정보 충돌은 접힌 ‘다른 답변’, 점검 종료는 분리된 하단 동작이다. 선택지 ID를 삭제하거나 의미를 합치지 않는다.
- 따가움 문항의 `ordinary/exception` 표시를 질문과 결과에서 `아니오/예`로 맞췄다. 전송값·미상/건너뛰기의 의미는 변경하지 않는다.
- 결과는 `message`, `hold_reason`, `evidence_refs`를 표시한다. 모델 텍스트를 HTML로 삽입하지 않는다. 제목 서식만 안전한 DOM 텍스트로 표현한다.
- Recommendation Plan/별도 explanation slots/운영 앱의 plan 저장 모듈은 가져오지 않는다. AFA v5 내부의 실행 대안 탐색은 팀 알고리즘이므로 유지한다.
- 한 번에 요청 하나만 보낸다. HTTP/통신/계약 오류는 예전 선택지를 비활성화하고 같은 요청을 자동 재전송하지 않는다. 서버 결과를 모르는 상태에서 중복 응답을 만들지 않는다.

## 팀 계약에 아직 없는 기능

현재 팀 구현은 `development_preview`, `production_enabled=false`, `saved=false`, `requires_approval=true`, 메모리 세션이다. 별도 웹 화면이 운영 앱과 같은 데이터·기능을 갖는 것은 아니다.

운영 로그인/동의/DB 저장/이전 점검 재조회는 이 버전에 연결하지 않았다. 실제 카탈로그는 아래의 읽기 전용 로컬 어댑터로 연결했다. 요청 스키마의 `message`, `profile`, `products`가 존재해도 현재 hub에서는 목적·자유서술·제품 변경을 실제 처리하지 않는다. 목적은 무시되는 message/profile 필드에 넣지 않고 별도 시작 어댑터에서 기존 AFA 문맥으로 연결한다. 자유서술은 처리된 것으로 표시하지 않는다. 제품 선택은 별도 시작 어댑터가 ID·버전을 검증한 뒤 AFA의 실제 catalog와 rows를 구성한다. 질문은 팀 정책에 아래의 명시적 미리보기 제외 정책을 적용하며 운영 auth43 전체를 이식하지 않았다.

팀 hub는 `turn_index`를 받지만 현재 서버에서 오래된 턴을 거절하는 검사는 없다. 이 클라이언트는 동시 전송/실패 재전송을 막지만 서버 멱등성·영속 복구를 구현한 것은 아니다. 앱 새로고침은 새 점검이며 이전 답이 복구된다고 안내하지 않는다. 운영 연결은 이 계약들을 팀과 추가하는 별도 작업이다.

## 검증

루트에서 실행한다. 브라우저 클라이언트 테스트의 마지막 항목은 Python 테스트가 생성한 실제 HTTP 응답 3개 궤적을 읽으므로 아래 순서를 따른다.

```sh
courses/ai-applications/experiments/cos-agent/.venv/bin/python -m pytest -q tests/control_plane_preview
node --test app-preview/client.test.mjs
(cd courses/ai-applications/experiments/cos-agent && uv run --locked pytest -q \
  tests/test_control_plane_api.py tests/test_control_plane_v3.py tests/test_v3_contracts.py)
```

2026-11-30: 새 HTTP 연결 5 passed, 클라이언트 7 passed, 기존 팀 17 passed. 테스트 환경 Python 3.13.12, `uv.lock` 사용. Starlette의 기존 httpx TestClient deprecation 경고 1종을 관측했다. 원본 엄격 KB 검사의 과거 5개 불일치를 고치거나 성공으로 바꾸지 않았다.

가상 사용자 3명은 각각 13/23/25 HTTP 턴에서 held/held/completed로 종료됐다. 선택 정책은 ordinary가 있으면 ordinary, 그 외 unknown이며 예제 파일명이 암시하는 기대 상태를 강제로 맞추지 않았다. 질문 턴의 모델 호출 0, 최종 1회 기본 안내, SLMRequest에 plan/KB judgment 없음, 기존 공개 스키마 일치를 검증했다. 임상 효과·모델 품질·실제 회원 저장 검증은 아니다.

실제 Chrome 360/390/430px 질문 화면에서 가로 넘침 없음·버튼 높이 약56px, 모름 선택 후 다음 질문, 현재 답으로 마치기 후 보류, 기본 안내 표시를 확인했다. 로컬 서버 종료 후 연결 오류와 새 점검 복구 화면도 확인했다. 축소 360×640px는 키보드 실기기 검증이 아니다. iPhone 업데이트·공개 배포는 이 별도 버전에서 수행하지 않았다.

재현 가능한 원본 응답/로그는 `outputs/control-plane-compatible/`(Git 제외), 요약 해시는 [검증 기록](../docs/control-plane-app-compatible-20261130.json)에 둔다.

## 2026-11-30 후속 수정: 목적 선택 및 답변 표시

사용자가 지적한 목적 선택 누락과 모든 예외 응답의 큰 버튼 나열을 수정했다. 팀 API의 변경 없이 구현할 수 없다는 이유로 목적 기능을 빠뜨렸던 이전 범위를 정정한다. `/preview/start`를 부가 경로로 추가하고 `/v3/turns`·v3 모델·팀 코드는 그대로 유지했다. Recommendation Plan은 추가하지 않았다.

새 HTTP/목적 회귀 13 passed, 클라이언트 9 passed. 네 목적이 첫 `_environment`와 다음 답변 턴까지 실제로 전달됨을 확인했다. 잘못된 목적/목적 없는 시작은 422, 기존 세션 덮어쓰기는 409이며 피부 상태를 목적에서 추정하지 않는다. 버튼 분리 전후 선택지 ID 집합은 동일하다.

Chrome의 실제 API 흐름에서 첫 목적 선택, 현재 루틴 확인/함께 쓰는 방법 확인 시작, 목적 변경, 종료 후 재선택을 검증했다. 세안 후 물기 질문의 360/390/430px 화면은 핵심 답변 두 개·모름/건너뛰기·접힌 기타 답변으로 구성되고 가로 넘침이 없다. 다른 답변을 펼치면 원래 거절/해당 없음/충돌 응답에 접근할 수 있고 다음 문항에서는 다시 접힌다. 사용량 문항의 동일 그룹 규칙은 클라이언트 테스트로 확인했다.

로컬 운영 주소는 계속 <http://127.0.0.1:4188>이며 기존 페이지는 새로고침해야 새 첫 화면이 반영된다.

## 2026-11-30 후속 수정: 준수 여부 질문 제거 및 구체적인 결과

표시 사용법을 잘 지키는지를 사용자 스스로 판정하게 하던 `dose.proxy_amount`와 같은 의미의 `sun.reapplication`을 새 세션의 질문 후보에서 제외했다. `skin_engine/config/team_preview_review.json`이 이 미리보기의 제외 정책이며 세션의 정책 스냅샷·해시에 포함된다. 질문만 화면에서 숨기거나 자동으로 ‘정상’ 답을 넣지 않는다. 제거한 조건이 필요한 판단은 미확인으로 유지하며 결과에서도 사용량·덧바름의 미판단 범위를 표시한다.

의미 없는 결과의 원인은 모델 미연결 시 팀 fallback이 AFA의 `reduce_rubbing`·`pat_dry` 같은 이미 계산된 행동을 표시하지 않고 항상 일반 문구를 반환한 데 있었다. `tools/control_plane_review.py`는 기존 팀 Hub를 감싸서 결과 표시 단계에서 제품·시간대별 행동, 유지할 점, 보류 범위, 실제 답변을 구성한다. 동작 규칙 자체나 Recommendation Plan을 생성하지 않는다. KB 판단을 SLMRequest에 주입하지 않으며 팀의 v3 wire 모델과 모델 인용 근거 계약도 유지한다. 전역 안전 중단은 부분 행동보다 우선하고 기존 안전 문구를 보존한다.

HTTP·결과 회귀 **19 passed**, 클라이언트 **9 passed**, 기존 팀 **17 passed**. 강한/부드러운 세안 답변의 행동 차이, 모름 답변의 보류, 아침·저녁 분리, 복수 제품 범위, 전역 안전 중단, 제거 문항 미출현과 답변 이력에 임의 사실이 들어가지 않음을 확인했다. 세 가상 루틴의 팀 스키마/SLM 입력 경계 검사도 통과했다. 모델 품질·임상 효과·실제 회원 데이터 검증으로 해석하지 않는다.

Chrome에서 목적 선택부터 가상 루틴을 끝까지 진행해 표시 사용법 준수 질문 없이 세안 행동 두 가지가 결과 상단에 나오는 것을 확인했다. 확인한 답변을 펼칠 수 있으며 360/390/430px에서 가로 넘침이 없다. 이전 합성 trace 경로는 테스트 실행 시 재생성되므로 검증 기록의 초기 해시는 그 당시 실행 기록이고 최신 결과는 후속 기록의 해시를 따른다.

## 2026-11-30 후속 수정: 개별 지시 질문 제거와 목적별 실제 분기

앞 수정은 목적을 문맥에 전달하는 것까지만 검증했고, v5의 질문 후보가 목적에 따라 달라지는지 검증하지 못했다. 이를 `team-preview-purpose-review-v2`로 수정했다.

| 목적 | 질문과 결과의 범위 |
| --- | --- |
| 현재 루틴 확인 | 세안 마찰·물기 닦기, 보습 시점, 선크림 도포 부위의 기본 습관 |
| 불편한 사용 살피기 | 제품·회차를 선택한 뒤 그 대상의 불편과 해당 사용 습관만 확인 |
| 함께 쓰는 방법 확인 | 같은 회차의 두 제품을 직접 선택하고 실제 도포 방식·밀림을 확인. 성분 궁합/안정성 전체 판정은 아님 |
| 선택적 상세 점검 | 기본 항목에 물 온도·보습감을 더하고, 답이 유지 안내를 확정할 수 있을 때만 세안 도구 확인 |

`context.product_instructions` 질문과 전역 안전 질문의 개별 지시 선택지를 제거했다. 새 제품별 확인은 현재 불편만 뜻하며 개별 지시 부재를 뜻하지 않는다. 질문을 빼면서 ‘지시 없음’을 답변·관찰값에 넣지 않는다. 등록된 개별 지시·자료 충돌·불편과 전역 악화 신호는 목적과 무관하게 계속 우선한다. 과거 위험 이력은 자동 해소하지 않는다. 개인 지시/표시용법에 따른 특수 조정은 이 제한된 미리보기에서 새로 추론하지 않는다.

`tools/control_plane_acquisition.py`가 목적 범위를 구성하고 기존 KB 평가·행동 투영 결과만 사용한다. 조합은 실제로 선택한 두 제품과 답변으로만 평가용 사본을 구성하며 등록 루틴에 쓰지 않는다. 두 제품의 동일 안내는 대상 범위를 합쳐 한 번 표시한다. `member_afa_clarity_v5.walk/edit`에는 선택적 어댑터 인자만 추가했으며, 기본 v12 경로와 기존 팀 HTTP/SLM 코드는 보존했다. 목적·정책·어댑터 해시를 고정하므로 옛 세션의 답변 의미를 새 정책으로 재해석하지 않는다.

HTTP·목적·결과 **30 passed**, 기존 v5 정책/제거 규칙/CLI 세션 **59 passed**(합계 89), 기존 팀 API/SLM 계약 **17 passed**, 클라이언트 **9 passed**. 같은 합성 루틴의 목적별 질문 집합이 모두 다름, 관련 없는 제품 질문 제외, 미선택/모름 시 전체 점검으로 되돌리지 않음, 혼합/개별 도포 답변에 따른 결과 차이, 알려진 지시 보존, 모든 목적에서 악화 중단 우선을 검증했다. 문항 수를 다르게 보이게 하기 위한 고정 개수 제한은 없다.

Chrome에서 제품 선택→해당 제품 질문→결과와 조합 선택→실제 도포 방식→혼합 안내를 확인했다. 최종 서버를 다시 시작한 뒤 상세 점검을 끝까지 진행해 물 온도에 ‘뜨겁게 느껴져요’라고 답하면 미온수 변경 안내가 나오고, 부드러운 세안과 편안한 보습은 유지할 점으로 구분됨을 확인했다. 목적별 설명과 조합 질문·결과는 360/390/430px에서 가로 넘침이 없다. 합성 입력·오프라인 모델 대체 경로 검증이며 실회원/아이폰 검증은 아니다. 재현 궤적은 `outputs/control-plane-compatible/purpose-*.json`, 로그·해시는 검증 기록의 `purpose_scope_followup`을 따른다.

## 2026-11-30 후속: 실제 카탈로그와 조건부 사용 조정

현재 미리보기는 원본의 활성 sheet 카탈로그 **2,929건**을 읽는다. 이것은 원본 전체 3,093건 중 해당 projection의 개수이며, 기존 수작업 164건이나 과거 버전을 합쳐 부풀리지 않는다. 원본 XLSX/JSON·운영 DB는 변경하지 않고 카탈로그 파일도 공개 저장소에 복사하지 않는다. 카테고리는 토너·세럼·크림·로션·썬케어·클렌저의 실제 등록값을 사용한다. 제품별 `usable/shared_label/unconfirmed/conflict/missing`과 버전을 보존하며 제품명을 보고 기능성이나 무향료 여부를 추정하지 않는다.

`/preview/start`는 제품 ID·버전·사용 회차·목록 순서를 검증한다. 선택한 항목만 세션 catalog와 AFA 입력에 들어가며 등록되지 않은 ID, 바뀐 버전, 중복 제품, 카탈로그 모드의 제품 없는 시작은 거절한다. 일반적인 첫 상태는 미상이며 목적에서 트러블/불편 없음으로 추정하지 않는다. 테스트 상태 질문과 답변은 AFA 이력으로 전달하고 사용 지시 질문은 다시 추가하지 않았다.

| 안내 | 구현 조건 및 경계 |
| --- | --- |
| 잠시 사용 쉬기 | 선택한 화장품 사용 시 따가움·통증을 직접 답한 경우 해당 제품에 한정. 미백/주름 개선 분류 또는 트러블만으로 전체 중단하지 않음. 선크림은 모자·그늘 등 보호 연속성 안내 |
| 향료 | 사용 가능한 버전의 검증된 `product.fragrance=declared_present`일 때 표시 사실과 다음 선택의 무향료 우선 기준 안내. 원인/알레르기 판정, 표시 부재→무향료 추정 금지 |
| 보습 단계 줄이기 | 현재/상세 목적, 같은 회차의 토너·세럼과 정확히 하나의 크림/로션, 관련 제품의 불편 없음, 알려진 개별 지시/충돌 없음. 줄여 써도 건조·불편하지 않았던 보습제 단독 또는 세럼＋보습제 조합을 명시적으로 선택했을 때만 제안 |
| 모름·미경험·악화 | 보습 충분성을 만들지 않음. 악화/심한 통증은 제품 조정보다 먼저 중단. 세안·보습·자외선 보호를 전체 제거하지 않음 |

연결한 catalog projection에는 검증된 미백/주름 개선 기능성 분류가 없다. 관련 성분의 존재를 제품의 기능성 인증으로 승격하지 않는다. `team_preview_catalog_care.json`과 `control_plane_care.py`의 문구·조건은 이번 로컬 개발 설계이며 임상 검증이나 전문가 승인 기록이 아니다. Recommendation Plan/자동 루틴 변경은 추가하지 않았다.

근거(2026-11-30 확인): 미국피부과학회 [제품 반응과 향료](https://www.aad.org/public/everyday-care/skin-care-secrets/prevent-skin-problems/test-skin-care-products), [단순한 세안·보습·자외선 보호](https://www.aad.org/public/everyday-care/skin-care-basics/care/skin-care-budget). 공개 열람 자료의 링크와 독립적인 요약만 사용하며 본문/이미지를 재배포하지 않는다. 보습제 단독/세럼＋보습제에 대한 정확한 분기 조건은 위 일반 지침과 사용자의 확인된 경험을 조합한 개발 설계다. 해당 조합의 임상 효과가 입증됐다는 뜻이 아니다.

검증: 관련 Python 105건(미리보기46＋기존 정책/CLI59), 팀 계약17건, 클라이언트10건 통과. 실제 카탈로그의 독도 토너·웰라쥬 앰플·독도 로션·센카 페이셜 워시로 보습제 단독/앰플＋보습제/모름/불편 제품만 중단/악화 중단의 5가지 HTTP 시나리오를 별도 검증했다. 피부 상태·경험 답변은 테스트 입력이며 실제 사용자 이력·효과 검증이 아니다. Chrome에서 실제 제품 검색·추가·카테고리·상태 표시→질문→단순화 결과와 근거 링크를 확인했고 360/390/430px 제품 목록의 가로 넘침이 없다. 공개 배포/아이폰 설치는 하지 않았다.

## 2026-11-30 정정: 예방적 향료 회피

이전 안내가 향료를 다음 구매의 선택 기준으로만 제한한 점을 수정했다. 트러블을 보고했고 해당 제품 버전에서 향료 표시가 확인되면, 현재 노출을 줄이고 같은 역할의 무향료 제품을 우선하도록 안내한다. 이미 따가움을 보고해야만 이 안내가 나오는 것은 아니다. 향료를 트러블의 확정 원인으로 판정하지 않으며 필요한 세안·보습·자외선 보호는 유지한다. 향료 회피 대상 제품에 유지 안내를 동시에 내거나 향료가 확인된 보습제만 남기도록 제안하지 않는다.

`catalog-care-precaution-v2`의 예방적 기본값은 로컬 개발 정책이다. FDA의 [향료 성분과 민감·알레르기 반응 가능성](https://www.fda.gov/cosmetics/cosmetic-ingredients/fragrances-cosmetics), AAD의 기존 단순 관리 지침을 근거로 한다. 미백·주름 개선 목적의 추가 관리를 예방적으로 검토하는 취지와 제품 전체의 일괄 중단은 구분한다. [AAD의 레티노이드 안내](https://www.aad.org/public/everyday-care/skin-care-secrets/anti-aging/retinoid-retinol)는 붉어짐·염증이 많은 상태의 회피를 지지하지만 모든 트러블과 모든 기능성 제품의 일괄 중단 근거로 확대하지 않는다. 카탈로그에 없는 기능성·성분 형태·농도를 만들지 않는다.

### KB 연결 후속 (2026-11-30)
원본 B-G01/B-G07의 예방적 추가 관리 축소를 동일 문구로 연결했다. 실제 카탈로그 제품 선택 뒤 트러블·안전 확인을 거쳐 안내하며, 기능성 분류/함량은 추정하지 않는다. 향료 확인 제품은 제품별 표시, 미백·주름 추가 관리 안내는 일반 원칙으로 구분한다. Recommendation Plan 및 계정 저장은 추가하지 않았다.

## 공유 브랜치 검증 (2026-11-30)

미리보기 49개·클라이언트 10개·팀 API 회귀 17개 테스트 통과. 원본 27파일 해시와 KB 구조 95개 검사 통과. Git archive를 별도 임시 폴더에 풀고 묶인 카탈로그만으로 서버 실행, 2,929개 검색, 합성 루틴 생성 및 첫 상태 질문까지 확인했습니다. 의존성은 기존 잠금 파일 환경을 사용했습니다. Chrome에서 루틴 입력→목적 선택→점검 질문, 돌아가기 시 제품/시간 유지, 360·390·430px 가로 넘침 없음을 확인했습니다. [검증 기록](../docs/shared-preview-catalog-20261130.json).

팀 API 기준은 위에 명시한 `96eb610`입니다. 공유 시점 원격 작업 브랜치의 이후 변경을 자동 병합하지 않았으며, 기존 팀 작업 브랜치와 main은 수정하지 않습니다.

## 오늘의 아침 추천 미리보기

루틴 점검 결과에서 **오늘의 아침 추천 미리보기**를 누르거나 `http://127.0.0.1:4188/?mode=daily`에서 합성 프리셋으로 바로 실행한다. 날씨·일정 위젯, 확인한 기존 루틴, 오늘의 참고 추천, 근거와 새로고침을 표시한다. 안전 확인이 남아 있으면 보류 안내를 표시한다. 루틴을 자동 변경하거나 저장하지 않는다. 스마트미러 전용 화면은 후속 작업이며 같은 HTTP API를 사용할 수 있다.

### 로컬 실행

저장소 루트의 PowerShell에서 실행한다. Google 키가 없으면 실제 Open-Meteo 날씨와 **합성 예시 일정**을 사용한다. 네트워크 실패 시 날씨는 미확인으로 남는다. 기본 서버는 SLM 호출 없이 규칙 기반 대체 안내를 표시한다.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path (Get-Location).Path 'outputs/proactive-py312'
uv run --python 3.12 --project courses/ai-applications/experiments/cos-agent --locked --group modal --with tzdata python -m tools.control_plane_preview --port 4188
```

`http://127.0.0.1:4188`에서 합성 루틴을 구성하고 점검을 마친다. 종료는 `Ctrl+C`다. Qwen 모델을 연결하려면 위의 **Qwen 3.5 9B Base로 실행하기** 명령을 사용한다. 해당 명령은 A100 40GB이며, `--serve-port 4188`로 바꾸면 아래 OAuth 기본 URI와 일치한다. 4190을 사용하면 Google Console과 환경 변수의 리디렉션 URI도 모두 4190으로 맞춘다. `PPOPY_INFERENCE_BACKEND=modal`은 별도 배포 앱(기본 `ppopy-rag-slm`)을 선택하는 기존 경로이므로 Qwen A100 실행 명령과 구분한다.

### Google Calendar 연결 설정

1. Google Cloud Console에서 프로젝트를 선택하고 **Google Calendar API**를 사용 설정한다.
2. Google Auth Platform의 동의 화면/브랜딩을 구성한다. 외부·테스트 모드라면 테스트 사용자에 본인 계정을 추가한다.
3. OAuth 클라이언트를 **웹 애플리케이션**으로 생성한다. 승인된 리디렉션 URI에 `http://127.0.0.1:4188/preview/auth/google/callback`을 정확히 등록한다.
4. 루트 `.env`(Git 제외) 또는 같은 PowerShell에서 아래 값을 설정하고 서버를 실행한다. `.env.example`은 빈 슬롯 안내이며, `tools.control_plane_preview` 및 `modal_qwen35_preview --serve-port` 시작 시 루트 `.env`가 있으면 비어 있는 환경 변수만 자동으로 채운다(이미 설정된 PowerShell 환경 변수가 우선). 실제 값은 로컬 환경에만 둔다.

```powershell
$env:PPOPY_GOOGLE_CLIENT_ID = '발급받은 Client ID'
$env:PPOPY_GOOGLE_CLIENT_SECRET = '발급받은 Client Secret'
$env:PPOPY_GOOGLE_REDIRECT_URI = 'http://127.0.0.1:4188/preview/auth/google/callback'
$env:PPOPY_GOOGLE_TOKEN_PATH = Join-Path (Get-Location).Path 'outputs/google_oauth_token.json'
$env:PPOPY_DAILY_CACHE_PATH = Join-Path (Get-Location).Path 'outputs/daily_cache.sqlite3'
$env:PPOPY_WEATHER_LAT = '37.5665'
$env:PPOPY_WEATHER_LON = '126.9780'
```

5. 일일 추천 화면에서 **Google Calendar 연결**을 누르고 본인 계정으로 동의한다. 읽기 전용 `https://www.googleapis.com/auth/calendar.readonly` 범위만 요청하며 기본 캘린더의 당일 일정을 표시한다. 연결 해제는 로컬 토큰·관련 캐시를 즉시 삭제하고 Google 토큰 폐기도 시도한다. 네트워크 오류로 원격 폐기가 실패하면 Google 계정의 연결된 앱 설정에서도 권한을 제거할 수 있다.

토큰과 캐시는 Git 무시 경로인 `outputs/`에 둔다. 이 서버는 루프백 개발용 단일 사용자 미리보기이며 계정별 인증·격리가 구현된 공개 서비스가 아니다. 실제 Google 계정 동의는 개발자가 키를 입력한 뒤 확인해야 한다. 자동 검사는 합성 OAuth 서버 응답을 사용한다.

### 컨텍스트와 저장 경계

#### 1단계 상담 안내와 2단계 일일 브리핑

일반 상담(`handle_turn`)이 끝나면 가드레일을 통과한 안내·완료/보류 상태·인용 ref를 세션의 `last_solution_*` 필드에 보관한다. 일일 추천은 세션 복사본을 읽고 이 값을 덮어쓰지 않는다. 1단계가 completed이며 안내가 있는 경우만 `routine.prior_solution_guidance` 슬롯으로 전달하며, 출처는 `automated_extraction`, 사용자 확인은 false다. 이 모델 출력은 RAG 검색어·과학적 근거·사용자 발화로 사용하지 않는다.

2단계는 이 안내와 `routine.current_use_sequence`를 기준으로 오늘의 날씨·일정 힌트를 결합한 실행 참고 브리핑을 생성한다. 제품 교체·루틴 변경·저장은 허용하지 않는다. 1단계 안내나 상태가 바뀌면 같은 날씨에서도 캐시를 재사용하지 않으며, 외부 조회·생성 도중 바뀌면 이전 결과를 반환하지 않는다.

PR #48의 날씨 제외 문맥 생성기와 함께 쓸 때는 생성기를 분리해 주입한다.

```python
hub = ControlPlaneV3(
    slm_client=context_generator,       # 1단계: weather.*를 받지 않는 문맥 생성기
    daily_slm_client=daily_generator,    # 2단계: 날씨·비식별 일정 신호를 받는 생성기
)
```

`daily_slm_client`를 생략하면 기존 `slm_client`를 재사용한다. 캐시의 생성 백엔드 구분도 실제 일일 생성기를 따른다. 이 연결 지점은 PR #48이나 QLoRA 가중치를 자동 병합·배포하지 않는다. 자동 검사는 날씨 입력을 거부하는 1단계 생성기와 별도 2단계 생성기를 사용하며 실제 모델 품질 평가는 별도다.

`beauty_agent/proactive/`는 계약·날씨·캘린더·캐시·서비스·HTTP 경로를 분리한다. Python/FastAPI/Pydantic, 비동기 httpx, 표준 SQLite, HTML/CSS/JavaScript 모듈을 사용한다. 기존 ControlPlane의 로컬 Reference RAG, 교체 가능한 SLM, HardSafetyGuardrail을 재사용한다. Qwen 연결 옵션은 Modal CLI/A100 40GB/PyTorch/Transformers의 Qwen3.5-9B-Base다.

- 루틴 원본: 제품 ID·버전·시간대·순서와 사용자 응답을 서버 메모리 세션에 보관한다. 서버를 재시작하면 사라진다. 영구 승인 루틴 DB는 구현하지 않는다.
- 일정: 제목·정확한 시작/종료 시각은 위젯 응답과 일시적 메모리에만 있다. SLM과 SQLite에는 전달하지 않는다. 제목에서 정해진 키워드로 얻은 `outdoor_window`·`activity_hint` 열거값만 `calendar_hint` 출처와 함께 전달한다. 이 값은 사용자가 확인한 활동이 아니다.
- 날씨: 현재 기온·습도, 당일 최고 UV·강수 확률과 출처를 전달한다. 예보 데이터이며 실제 개인 노출 측정값이 아니다.
- 추천: 가드레일을 통과한 완료 응답만 `(routine_hash, 서울 날짜, context_fingerprint)` 키로 임시 저장한다. 기본 TTL은 30분이며 서울 자정을 넘지 않는다. 매 요청마다 위젯을 다시 조회하고 값이 바뀌면 새 추천을 생성한다. 수동 새로고침은 캐시를 우회한다.
- 안전 보류: 캐시를 사용하지 않고 기존 캐시도 무효화한다. 일반적인 유지 안내만 선택적으로 solution 경로를 사용한다. 기존 질문 흐름의 종료 정책은 유지한다.
- 응답은 항상 `development_preview`, `production_enabled=false`, `requires_approval=true`, `saved=false`, `ephemeral_cache=true`, `persisted_to_routine=false`다. 모델 입력의 기존 6개 필드와 KB 판단 비전달 경계를 유지한다.

| 경로 | 용도 |
| --- | --- |
| `GET /preview/auth/google/status` | configured/connected만 반환 |
| `GET /preview/auth/google/login` | state·PKCE와 브라우저 쿠키를 묶어 동의 화면으로 이동 |
| `GET /preview/auth/google/callback` | state 확인·토큰 교환 후 화면 복귀 |
| `POST /preview/auth/google/disconnect` | 토큰·일일 캐시 삭제 |
| `POST /preview/daily/recommendation` | `{request_id, latitude?, longitude?, force_refresh?}`로 일일 응답 조회 |
| `DELETE /preview/daily/cache` | 로컬 일일 캐시 무효화 |

OAuth 복귀 때는 HttpOnly 세션 쿠키로 점검한 루틴을 다시 찾는다. 점검 세션이 없으면 409로 새 점검을 요구한다. 기본 좌표는 서울이며 환경 변수 또는 요청 좌표로 바꾼다. 모든 시간대 표시는 현재 서울 기준이다.

출처: [Google 웹 서버 OAuth 공식 문서](https://developers.google.com/identity/protocols/oauth2/web-server), [Calendar events.list](https://developers.google.com/workspace/calendar/api/v3/reference/events/list), [Open-Meteo API](https://open-meteo.com/en/docs). 외부 문서 원문·전체 캡처는 저장소에 복제하지 않았다. 날씨 데이터 제공자는 Open-Meteo이며 [CC BY 4.0 및 무료 비상업 API 이용 조건](https://open-meteo.com/en/terms)을 따른다. 화면에 제공자 링크를 표시하며 데이터를 한국어 위젯과 비식별 모델 입력으로 변환한다.

### 회귀 검사

```powershell
# cos-agent 디렉터리에서
uv run --locked --group modal pytest -q
# 저장소 루트에서
uv run --project courses/ai-applications/experiments/cos-agent --with tzdata pytest -q tests/control_plane_preview/ tests/proactive/
node --test app-preview/client.test.mjs
python tools/verify_source_manifest.py
```

Windows에서는 위의 독립 Python 3.12 환경을 지정해 실행할 수 있다. Windows용 `tzdata`는 잠금 의존성에 포함하며 `--with tzdata`도 사용할 수 있다. 동결 AFA 입력 두 파일의 원래 CRLF 바이트는 cos-agent `.gitattributes`로 보존한다. E59 검사에서 course 633개, 미리보기·신규 기능 96개, JavaScript 12개가 통과했고 원본 해시는 27/27 일치했다. 통과 여부만으로 실제 Google 연결이나 모델 추천의 임상 타당성을 주장하지 않는다.
