# 건일이용 SLM 개발 연결 — iOS 없이 실행

2026-12-01. 가상 개발 계정으로 가입·로그인하고, 팀 AFA → RAG → SLM 점검을 진행하고, 문진/추천 이력과 실제 모델 입력을 JSON으로 읽는다. 기존 본인 계정이나 운영 DB에 접속하지 않는다. 사용자 확인에 따라 **개발용 가상 계정·이력**으로 구현했다.

## 1. 설치하고 서버 실행

이 브랜치가 포함된 ppopy 저장소 루트에서 실행한다. 기존 `uv.lock`을 사용하며 새 서버 의존성은 없다. Python 3.10+와 uv가 필요하다.

```sh
git fetch origin
git switch codex/slm-developer-access-20261201
uv sync --locked --project courses/ai-applications/experiments/cos-agent
uv run --locked --project courses/ai-applications/experiments/cos-agent python -m tools.slm_dev_server
```

서버 주소는 `http://127.0.0.1:4190`. 이 터미널은 켜 둔다. 저장소 루트에서 두 번째 터미널을 열어 아래 CLI를 사용한다. CLI 자체는 Python 표준 라이브러리만 사용하므로 `python3`로 실행할 수 있다(Windows에서는 `python`). 다른 작업 PC에도 같은 저장소와 명령으로 설치한다. iPhone, Apple 로그인, AWS 자격증명, DB 복호화 키는 필요하지 않다.

서버는 `outputs/slm-development/synthetic.sqlite3`에 가상 자료를 저장한다. 한 디렉터리는 서버 한 개만 사용한다. 다른 인스턴스는 `--port 4191 --directory outputs/slm-development-2`로 분리하고 CLI에도 `--url http://127.0.0.1:4191 --session-file outputs/slm-client-2.json`을 준다. 기본 서버를 중지한 뒤 같은 명령으로 재시작하면 계정·진행 중 문진·완료 결과가 복원된다.

## 2. 가입·로그인하고 첫 이력 만들기

```sh
python3 -m tools.slm_dev health
python3 -m tools.slm_dev register dev-geonil
python3 -m tools.slm_dev login dev-geonil
python3 -m tools.slm_dev me
python3 -m tools.slm_dev fixtures
python3 -m tools.slm_dev demo --request-key geonil-first-demo
python3 -m tools.slm_dev history
python3 -m tools.slm_dev --output outputs/first-context.json context
python3 -m tools.slm_dev --output outputs/all-history.json export
```

가입과 로그인은 12자 이상의 **개발용 비밀번호**를 터미널에서 숨김 입력한다. 스크립트에서는 `--password-env PPOPY_DEV_PASSWORD`로 환경변수 이름만 전달할 수 있다. 비밀번호를 명령행 인자로 직접 넣는 옵션은 없다. 로그인 세션은 `outputs/slm-development-client/session.json`에 권한 0600으로 저장하며 토큰은 터미널에 출력하지 않는다.

`demo`는 가상 응답으로 한 점검을 끝까지 진행한다. 실제 사람 답변이나 모델의 학습 정답이 아니다. 기본 예제 외에 `--fixture virtual_user_01_cleansing_sun`, `virtual_user_02_moisturizing_dry`, `virtual_user_03_recent_breakout_hold`를 선택할 수 있다. 서버에 등록되지 않은 경로는 받지 않는다.

`history`는 로그인한 계정의 점검을 최신순으로 반환한다. `--limit`과 `--offset`, 응답의 `next_offset`으로 페이지를 넘긴다. `export`는 모든 페이지의 점검 상세를 한 JSON에 모은다. 점검을 수정하지 않는 동안 export하면 일관된 실험 묶음을 얻는다. 기존 파일을 덮어쓰지 않으므로 새 이름을 사용한다.

## 3. 직접 문진 답변하기

```sh
python3 -m tools.slm_dev start --request-key manual-review-1
python3 -m tools.slm_dev show
python3 -m tools.slm_dev answer unknown --request-key manual-answer-1
python3 -m tools.slm_dev show
python3 -m tools.slm_dev stop --request-key manual-stop-1
```

`show`의 `response.questions[0]`에 질문과 선택지 ID가 나온다. `answer`에는 그 ID를 넣는다. 현재 질문의 답에 없는 토큰은 거절한다. 기본 대상은 마지막 시작한 점검이며 모든 조회·답변 명령에 `--review <점검ID>`로 과거 점검을 지정할 수 있다.

이미 답한 내용을 고치려면 `context`의 `controls`에서 정확한 `path`와 `labels`의 키를 선택하고 `answer <선택지ID> --question '<path>' --review <점검ID>`를 실행한다. 원래 턴과 당시 결과는 이력에 남고, 수정한 결과가 새 턴으로 추가된다. 과거 추천을 사용자의 실제 수행·효과로 바꾸지 않는다.

쓰기 요청은 `--request-key`로 중복을 식별한다. 같은 입력과 같은 키의 재전송은 저장한 응답을 돌려주며 모델을 다시 호출하지 않는다. 답변 요청의 응답을 잃었으면 원 요청의 `--request-key`와 `--revision <원래 revision>` 및 `--question '<원래 질문ID>'`를 모두 유지해 재시도한다. 다른 입력에 같은 키를 재사용하거나 오래된 revision으로 새 요청을 보내면 409다. 자동 네트워크 재시도는 하지 않는다.

## 4. 실제 카탈로그 제품으로 가상 루틴 구성

```sh
python3 -m tools.slm_dev catalog 센카 --category cleanser
```

검색 결과의 정확한 `product_id`·`version`과 `schedule`을 JSON 배열로 저장한다. `schedule`은 `morning`, `evening`, `both` 중 하나다. 예시 구조의 대괄호 문자열은 실제 검색값으로 바꾼다.

```json
[{"product_id":"[검색한 product_id]","version":"[검색한 64자리 version]","schedule":"evening"}]
```

```sh
python3 -m tools.slm_dev start --products outputs/products.json --goal review
```

제품 사실은 묶인 공개 카탈로그에서 읽고 피부 상태·사용 응답은 가상 입력으로 따로 받는다. 제품 버전 불일치·중복·등록되지 않은 ID는 거절한다. `review`, `comfort`, `combination`, `detail`은 기존 팀 미리보기 범위이며 새 추천 정책을 만든 것이 아니다.

## 5. 내 SLM 연결

기존 팀 모델 서버 환경변수를 그대로 사용한다. 서버를 끄고 모델 주소·모델명을 설정한 터미널에서 다시 실행한다.

```sh
export PPOPY_SLM_BASE_URL=http://127.0.0.1:8000/v1
export PPOPY_SLM_MODEL=YOUR_SERVED_MODEL_NAME
uv run --locked --project courses/ai-applications/experiments/cos-agent python -m tools.slm_dev_server
```

키가 필요한 서버라면 기존 `PPOPY_SLM_API_KEY` 환경변수를 사용한다. 연결하지 않으면 팀의 `rule_baseline_fallback`으로 동작한다. 결과의 `response.trace.slm_fallback_used`, `turns[].slm_calls[].response_before_guardrail.provider/model/fallback_reason`으로 실제 모델과 fallback을 구분한다. 이번 연결 기능의 소프트웨어 검증은 실제 Qwen 품질 평가가 아니다.

현재 서버는 **기존 팀 ControlPlaneV3와 ReviewHub**를 호출한다. 질문 턴에는 모델을 부르지 않고 종료 턴에서 기존 RAG·SLM·guardrail을 실행한다. 원래 `/v3/turns`·SLMRequest 계약이나 AFA 정책은 수정하지 않았다. 이 개발 API에는 인증 없는 `/v3/turns` 우회 경로가 없다.

## 6. context JSON에 들어가는 것

| 필드 | 의미 |
|---|---|
| `routine_input` | 현재 루틴·문진 원본 구조. 범위와 모름/건너뜀 토큰 유지 |
| `questionnaire_history` | 현재 적용되는 제품/회차별 문진 응답 |
| `product_catalog` | 해당 점검에서 사용한 정확한 제품 사실 |
| `controls` | 답변 수정용 원래 질문·선택지 ID |
| `turns[].input` / `response` | 당시 요청과 guardrail 이후 표시 결과·지연·fallback 상태 |
| `turns[].slm_calls[].request` | 모델에 **실제로 전달한** SLMRequest. AFA 관찰·제품 근거·RAG 문단 포함 |
| `turns[].slm_calls[].response_before_guardrail` | 모델/fallback 원응답. guardrail 이후 결과와 구분 |
| `runtime_fingerprint` | 사용한 코드·정책 지문. 바뀌면 옛 점검 재열람은 허용하고 이어가기는 차단 |

원문 문진이 모델 입력으로 변환되면서 누락·병합되는지는 `routine_input`과 `slm_calls[].request`를 비교하면 된다. 이 연결 기능은 그 변환을 몰래 변경하지 않는다. 과거 이력은 읽고 내보낼 수 있지만 **모델 입력에 자동 주입하지 않는다**. 팀 SLMRequest에 없는 history 필드를 추가하거나 KB 권고를 다른 이름으로 숨겨 넣지 않는다. 건일이가 별도 실험에서 이력 유무를 비교하고 학습용으로 검토할 수 있는 입력 자료다.

`response.saved=false`는 기존 팀 계약을 보존한 값이다. 바깥의 `persisted_in=local_synthetic_database`가 이번 개발 저장을 나타낸다. 운영 앱 저장 성공으로 해석하지 않는다. `training_label_status=unreviewed_synthetic_not_ground_truth`는 모든 내보내기에 유지한다.

## 7. API를 직접 호출하거나 Python에서 읽기

서버의 `/docs`에서 API 스키마를 볼 수 있다. 문서 열람은 가능하지만 브라우저 Origin을 가진 API 요청은 차단하므로 실행은 CLI/Python을 사용한다.

```python
from tools.slm_dev import Client

client = Client("http://127.0.0.1:4190", "outputs/slm-development-client/session.json")
page = client.call("GET", "/dev/v1/reviews?limit=20&offset=0")
for review in page["reviews"]:
    context = client.call("GET", f"/dev/v1/reviews/{review['id']}/context")
    for turn in context["turns"]:
        for call in turn["slm_calls"]:
            model_input = call["request"]
            candidate_output = call["response_before_guardrail"]
            # 별도 검토/실험용 입력. candidate_output을 정답으로 간주하지 않는다.
```

API 인증은 `/dev/v1/sessions`가 발급하는 Bearer 세션이다. 계정명은 `dev-` 접두사만 허용하고 비밀번호는 scrypt, 세션은 해시로 저장한다. 세션은 설정된 24시간 뒤 만료하며 `logout`으로 즉시 폐기할 수 있다. 계정·DB·세션·내보내기는 Git에서 제외된 `outputs/`에만 둔다. API는 loopback에만 바인딩하고, CLI도 외부 URL·프록시·리다이렉트로 토큰을 보내지 않는다. 원격 개발 서버가 필요하면 SSH 로컬 포트 포워딩으로 접속한다.

## 8. 검증 재현

```sh
uv run --locked --project courses/ai-applications/experiments/cos-agent python -m pytest -q tests/slm_dev tests/control_plane_preview
python3 tools/verify_source_manifest.py
python3 KB/Poppy_KB_v0.6/validate_poppy_kb_v0_6.py --report outputs/slm-dev-kb-structure.json
```

계정 격리·세션 만료·서버 재시작·이력 순서·정정 전후 보존·중복 요청·잘못된 입력·원래 SLM 계약을 검사한다. 원래 동결 acceptance audit의 다섯 불일치를 변경하거나 이 작업의 통과 수로 덮지 않는다. 실제 사용자 자료 접근·운영 배포·모델 학습은 이 기능에 포함하지 않는다.

2026-12-01 검증: 신규 연결·CLI 및 기존 미리보기/팀 API·SLM 계약 합계 **114 passed**. KB 구조 **95/95**, 동결 원본 파일 해시 **27/27** 일치. [검증 기록](SLM_DEVELOPER_ACCESS_VERIFICATION.json). HTTP 모의 모델 연결이며 실제 Qwen 품질·학습은 미실행이다. 테스트 클라이언트의 기존 Starlette/httpx 사용 중단 예정 경고 1개는 남아 있다.
