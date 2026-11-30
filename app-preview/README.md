# Recommendation Plan 없는 팀 호환 미리보기

`rnehdud/ppopy`의 `feat/v3-control-plane-afa-v5` **96eb610d9f0861602de02d4949025aeb52925771**에서 만든 별도 작업 버전이다. 로컬 브랜치는 `codex/afa-v5-no-recommendation-plan`이며 기존 SkinAnalysis 작업 디렉터리, 공개 서버, 아이폰 설치본과 분리되어 있다.

## 실행

저장소 루트에서:

```sh
(cd courses/ai-applications/experiments/cos-agent && uv sync --locked)
courses/ai-applications/experiments/cos-agent/.venv/bin/python -m tools.control_plane_preview
```

브라우저에서 <http://127.0.0.1:4188>을 연다. 기본 바인딩은 로컬 Mac이며 인증 없는 이 합성 서버를 공개 서버로 사용하지 않는다. Node 빌드나 별도 npm 의존성은 없다. V3 API와 UI가 같은 origin이므로 별도 CORS 설정도 없다.

다른 팀 가상 루틴을 쓰려면 서버를 종료한 후:

```sh
courses/ai-applications/experiments/cos-agent/.venv/bin/python -m tools.control_plane_preview \
  --fixture courses/ai-applications/experiments/cos-agent/data/fixtures/virtual_users/virtual_user_02_moisturizing_dry.json
```

SLM 연결은 기존 서버의 `PPOPY_SLM_BASE_URL`, `PPOPY_SLM_MODEL`, `PPOPY_SLM_API_KEY` 설정을 그대로 따른다. 미설정이면 네트워크 모델 호출 없이 팀 기본 안내를 사용한다. 비밀은 프론트에 전달하거나 저장하지 않는다. 이번 검증은 오프라인 기본 안내 및 기존 팀의 mock SLM 테스트 범위다.

## 연결 경계

```text
app-preview → POST /v3/turns → ControlPlaneV3 → AFA v5
                                               ├ 질문: quick reply 반환
                                               └ 종료: RAG(해당 시) → SLM/기본 안내 → guardrail
```

- `create_control_plane_app()`의 기존 API를 그대로 제공한다. OpenAPI는 팀 기준과 동일하다.
- 요청은 `RuntimeTurnRequestV3`, 응답은 `RuntimeTurnResponseV3`다. `request_id`는 팀 구현상 세션 키이며 매 버튼 응답마다 새로 만들지 않는다.
- 질문은 서버의 scoped `question_id`, `choice_id`, `turn_index`로 응답한다. 현재 답으로 마치기는 팀 CLI와 동일하게 `afa.stop/stop`을 보낸다.
- 따가움 문항의 `ordinary/exception` 표시만 `아니오/예`로 맞췄다. 전송값·질문 정책·미상/건너뛰기의 의미는 변경하지 않는다.
- 결과는 `message`, `hold_reason`, `evidence_refs`를 표시한다. 모델 텍스트를 HTML로 삽입하지 않는다. 제목 서식만 안전한 DOM 텍스트로 표현한다.
- Recommendation Plan/별도 explanation slots/운영 앱의 plan 저장 모듈은 가져오지 않는다. AFA v5 내부의 실행 대안 탐색은 팀 알고리즘이므로 유지한다.
- 한 번에 요청 하나만 보낸다. HTTP/통신/계약 오류는 예전 선택지를 비활성화하고 같은 요청을 자동 재전송하지 않는다. 서버 결과를 모르는 상태에서 중복 응답을 만들지 않는다.

## 팀 계약에 아직 없는 기능

현재 팀 구현은 `development_preview`, `production_enabled=false`, `saved=false`, `requires_approval=true`, 메모리 세션이다. 별도 웹 화면이 운영 앱과 같은 데이터·기능을 갖는 것은 아니다.

운영 로그인/동의/카탈로그 조회/DB 저장/이전 점검 재조회/목적 선택은 이 버전에 연결하지 않았다. 요청 스키마의 `message`, `profile`, `products`가 존재해도 현재 hub에서는 목적·자유서술·제품 변경을 실제 처리하지 않는다. 그래서 그런 입력 UI를 만들거나 처리된 것으로 표시하지 않는다. 질문 내용은 팀 브랜치 정책이며 운영 auth43의 질문 제거 정책을 덮어씌우지 않았다.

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
