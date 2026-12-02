# 건일 → 도영 / 서버 담당 Codex: AWS 사용자 API·CLI·파이프라인 인계

## 요청의 핵심

건일은 iOS 앱이 없으므로 **PC CLI로 실제 AWS 앱 백엔드에 본인 계정으로 로그인하고, iOS에서 가능한 루틴 관련 작업을 같은 서버 API로 수행**하려고 합니다. 로컬 가상 계정·SQLite만으로는 이 목적을 충족하지 않습니다. AWS IAM 로그인(`aws configure`), SSH 셸, DB 직접 접속이나 복호화 키를 요청하는 것이 아닙니다.

QR 연결 방식은 괜찮습니다. 단, QR 인증을 완료하려면 반드시 iOS 앱이 필요하다면 목적을 충족하지 못합니다. PC 브라우저 로그인·일회성 코드 등 기존 인증 체계가 허용하는 앱 비의존 경로를 제공해 주세요. **사용자 로그인과 미러 기기 연결(pairing)은 별개 권한 절차**로 구분해 주세요.

### 팀원에게 바로 전달할 내용

> 라즈베리파이 원격 설치보다 우선, 제 PC CLI에서 실제 AWS 사용자 API에 로그인하고 iOS와 같은 데이터·동작을 검증할 수 있게 해 주세요. QR 방식도 좋지만 iOS 설치 없이 인증을 마칠 수 있어야 해요.
>
> 필요한 기능은 로그인·본인 확인·로그아웃, 제품 검색/추가/수정/삭제, 루틴 조회/편집, 서버 질문 조회/답변/정정/재개, 추천 결과 및 이력 조회, 앱과 동일한 명시적 승인·저장이에요. 지원 범위는 iOS의 실제 기능·API 목록과 대조해 누락 없이 표로 남겨 주세요. 지원하지 않는 항목은 구현 완료로 표시하지 말아 주세요.
>
> 서버가 권한을 확인한 뒤 반환하는 읽을 수 있는 JSON이 필요해요. 서버의 기존 복호화·사용자 격리를 재사용하고 키나 DB 접속을 CLI에 넣지는 말아 주세요. 기존 로컬 CLI 모드는 유지하고, AWS 모드를 별도로 연결해 주세요.
>
> 테스트 계정으로 실제 AWS 개발 환경에서 로그인→내 제품/루틴 조회→제품 추가→서버 문진 답변→결과 확인→명시적 저장→재접속 후 재조회→추가한 제품 삭제→로그아웃을 검증해 주세요. 다른 계정 접근 차단, 만료·갱신, 중복 제출·오래된 revision, 실패·재시도도 확인해 주세요. 인증 방식과 토큰 무효화 범위는 실제 서버 동작대로 기록해 주세요.
>
> 미러는 우선 연결된 본인 루틴/결과 표시를 확인하고 싶어요. 쓰기·문진·제품 선택은 CLI에서 앱과 동일한 기능으로 검증해 주세요. 미러 쓰기 권한을 임의로 추가하거나 공용 화면에 원문 이력을 전부 노출하지는 말아 주세요.

## 라즈베리파이·접근 환경

| 항목 | 현재 전달 가능한 상태 |
|---|---|
| Raspberry Pi 모델 / RAM / OS / 아키텍처 | 이 세션에서 미확인. 추정하지 않음 |
| Pi의 실행 저장소·브랜치·시작 명령 | 미확인. 현재 PC의 Windows 명령을 Pi 명령으로 전달하지 않음 |
| Pi 원격 접속·설치 권한/방식 | 미확인. 비밀번호·토큰·SSH 키를 공개 채팅/Git에 넣지 않음 |
| 우선 개발 클라이언트 | Windows PC, PowerShell/Python CLI |
| Pi가 필요한 시점 | AWS CLI/API 경로를 먼저 검증한 뒤 미러 연결·표시 검증 단계 |

위 Pi 정보는 소유자가 별도 확인해야 하며, AWS CLI 구현 전체를 Pi 사양 확인까지 막아 둘 필요는 없습니다. GPU 모델을 Pi에 올리라는 요청도 아닙니다.

## 현재 확인한 사실: 이미 되는 것 / 아직 아닌 것

- 기준 팀 코드: `2441941d8d1b9c12314e806c31515001bbe4a4db`의 main 스냅샷. 이 브랜치에는 해당 기준의 팀 코드가 그대로 들어 있습니다.
- koody 원본 CLI는 `f31e2a6`에서 추가됐습니다. `tools/slm_dev.py`는 loopback HTTP만 허용하며, `tools/slm_dev_server.py`와 `tools/slm_dev_store.py`의 **로컬 가상 계정/SQLite**에 연결합니다.
- AWS 형식의 예시 URL로 CLI를 실행하면 네트워크 요청 전에 `Use a loopback HTTP URL; remote servers require an SSH local port forward.`로 거절됐습니다. 실제 AWS 로그인 시험이 아닙니다.
- 로컬 실제 HTTP 왕복에서 register/login/me/history/export/logout과 로그아웃 후 me 거절을 확인했습니다. 읽은 것은 가상 계정의 빈 이력과 synthetic JSON입니다. 시험 서버는 종료했습니다.
- 기존 `tests/slm_dev/test_cli.py`는 Windows에서 세션 파일 POSIX `0600` 단언에 실패했습니다. 로그인 이후 그 테스트가 중단됐고, 별도 CLI 흐름으로 기능을 확인했습니다. Windows ACL 보장이나 기존 전체 테스트 통과로 오해하면 안 됩니다.
- 서버 health는 `real_member_db_connected=false`이고, 저장 파일은 `synthetic.sqlite3`입니다. SSH 터널로 원격 **개발 서버**에 붙일 수 있다는 사실이 AWS 운영 사용자 API/DB 연결을 뜻하지는 않습니다.
- 이 인계에서는 AWS 접속·운영 DB 읽기/쓰기·배포·Modal GPU 실행·모델 다운로드를 하지 않았습니다. 실제 AWS API 주소·로그인 계약·권한은 담당자가 확인해야 합니다.

## 파이프라인 실행 책임과 읽을 코드

현재 개발 경로는 CLI의 HTTP 요청을 Python API 서버가 받아 ReviewHub/ControlPlane을 호출하고, AFA·RAG·SLM·guardrail 결과를 개발 저장소에 보존합니다. 운영 연동 목표는 **인증된 백엔드가 사용자·제품·루틴·이력을 읽고 파이프라인을 조정하며, 설정된 추론 호스트를 호출하는 것**입니다. AWS의 어느 실행 서비스에 Python 파이프라인을 배치할지는 담당자와 확정해야 하며 Lambda 배포 완료를 뜻하지 않습니다.

코드 경로의 `COS`는 `courses/ai-applications/experiments/cos-agent`입니다.

| 읽기 순서 | 코드 | 확인할 책임 |
|---|---|---|
| 1 | `tools/slm_dev.py`, `tools/slm_dev_server.py`, `tools/slm_dev_store.py`, `skin_engine/config/slm_development.json` | 기존 CLI·가상 인증·읽기/쓰기·저장·세션 경계. AWS 인증으로 이미 연결됐다고 간주하지 않음 |
| 2 | `tools/control_plane_preview.py`, `tools/control_plane_review.py`, `tools/control_plane_catalog.py` | 제품/회차·질문·정정·저장된 턴·카탈로그 식별자 |
| 3 | `COS/beauty_agent/control_plane_api.py`, `control_plane.py`, `v3_contracts.py` | API→AFA→RAG→SLM 경계, mode·출력·승인 불변식 |
| 4 | `skin_engine/dev_afa/`, `skin_engine/kb_preview/` | 팀 AFA/KB 알고리즘과 관찰·선택 처리. 소유자의 정책을 임의로 변경하지 않음 |
| 5 | `COS/beauty_agent/rag/`, `COS/data/rag/` | Tier 1/2 코퍼스·검색·리랭킹·근거 전달·스코프 |
| 6 | `COS/beauty_agent/slm/openai_compat_client.py`, `prompt_builder.py`, `COS/beauty_agent/guardrail/` | 모델 입력·출력 형식, 허용 근거, 안전 검증, fallback |
| 7 | `docs/development/SLM_DEVELOPER_ACCESS.md`, `tests/slm_dev/`, `tests/control_plane_preview/` | 기존 로컬 API의 명령·테스트·제약 |
| 8 | `app-integration/README.md`, `app-integration/source-manifest.json`, `docs/afa/` | 선택 공개된 Lambda/프론트엔드 overlay의 범위와 호환 조건 |

**중요:** main의 기본 검색기는 `HashFallback`/`NoOpReranker`인 오프라인 개발 경로입니다. 모델 URL만 설정했다고 Qwen Embedding/Reranker가 자동 연결되는 것은 아닙니다. 담당자는 실제 검색기 주입과 원격 모델 호출을 별도 검증해야 합니다. Tier 2는 팀의 `source_question`/`source_scope`와 허용 조건을 보존하고, 모든 일반 질문에 임의로 합치지 마세요.

`PPOPY_SLM_BASE_URL`/`PPOPY_SLM_MODEL`은 모델 추론 서버 설정이지 사용자 로그인 주소가 아닙니다. QR 로그인·AWS 사용자 API 주소와 혼용하지 마세요. GPU 모델 호스트와 사용자 데이터 API는 별도 역할입니다.

### 사용자 문맥 추가분

**최신 로컬 캡처/실험 경로를 읽으려면 `current-context-runtime.review.patch`부터 확인해 주세요.** `slm-context-pilot48` 작업 공간에서 읽은 37개 Python 파일의 스냅샷(팀 기준과 다른 27파일)을 검토용 패치로 제공합니다. `context_runtime.py` / `context_retriever.py` / `vllm_backend.py`, 제품·회차별 `observation_projection.py`, 사용자 문맥 어댑터·compact serializer, opt-in API, 가상 사용자 CLI/API 시뮬레이터와 관련 테스트가 포함됩니다. Git 커밋 `06279d6` 자체의 내용이 아니라 그 작업 공간의 **로컬 미커밋 스냅샷**이며 각 원본 바이트·정규화 바이트의 SHA-256을 기록했습니다. 사용자 AFA 알고리즘을 AWS에 새로 배포했다는 뜻은 아닙니다.

현재 스냅샷의 RAG 설정은 vLLM GPU HTTP 백엔드, 기본 embedding `127.0.0.1:8011`, reranker `127.0.0.1:8012`, threshold `0.90`입니다. CPU Qwen 경로를 이 프로필에서 거절하며 HashFallback으로 자동 강등하지 않도록 합니다. 사용자 문맥은 인증된 계정의 이력에서 제품·회차별로 선별하고 `authenticated-user-context-v3` compact 표현을 지원합니다. `PPOPY_CONTEXT_EMBEDDING_URL` / `PPOPY_CONTEXT_RERANKER_URL` / `PPOPY_SLM_BASE_URL` 등은 실제 서비스 구성에 맞춰 별도로 연결해야 합니다. 두 HTTP RAG 서비스·GPU 호스트·인덱스·토크나이저·모델 가중치는 패치에 포함하지 않고 이번에 시작하지도 않았습니다.

이 최신 경로도 **합성 개발 환경** 코드입니다. 실제 AWS 계정·DB·QR 권한을 제공하지 않습니다. main 코퍼스는 기존 경로에 포함돼 있지만 로컬 실험에서 추가한 코퍼스와 실행 인덱스까지 같은 버전이라고 가정하면 안 됩니다. 실제 적용 전에 승인된 코퍼스의 refs/해시·인덱스 서명·검색기 backend 및 모델 revision을 맞춰 주세요. 현재 학습 입력과 서버에서 실제 생성하는 입력은 별도로 필드 단위 대조가 필요합니다. 이 인계 작업은 새 추론/의미 품질 검증이 아닙니다.

`context-addon.review.patch`는 **3697da3의 선택된 문맥 추가분**을 위 팀 기준에 대조한 검토용 소스입니다. 원래 운영 코드를 변경하지 않고 파일로 제공합니다. 추가 계약·어댑터·메시지 빌더·opt-in 서버와 관련 테스트가 포함됩니다. 원래 AFA/KB 알고리즘의 변경 패치는 아닙니다.

이는 검토 대상인 이전 opt-in 구현이며 **최신 학습 데이터의 authenticated-user-context-v3 계약이나 AWS 배포 계약으로 자동 승인된 것이 아닙니다.** 운영 API의 소유자 식별·이력 조회·이벤트 의미·제품/회차/시간 범위·용량 제한에 맞춰 검토해야 합니다. main의 기본 개발 서버는 이력을 SLM에 자동 주입하지 않습니다. 패치 추가 계약과 현재 학습 메시지 계약을 필드별로 대조한 후 적용 여부를 결정해 주세요.

두 패치는 같은 main 기준의 **대안 버전**입니다. 이어서 둘 다 적용하지 마세요. 최신 경로를 검토할 때는 `current-context-runtime.review.patch`만 별도 깨끗한 작업 브랜치에서 검토하고, 과거 패치는 차이·이력 참고용으로 사용해 주세요. 이 인계 브랜치 자체의 런타임 소스에는 어느 패치도 적용하지 않았습니다.

```powershell
# 이 브랜치의 깨끗한 checkout에서 패치 적용 가능 여부만 확인 (적용/배포하지 않음)
git apply --check docs/development/aws-cli-backend-handoff/context-addon.review.patch
git apply --check docs/development/aws-cli-backend-handoff/current-context-runtime.review.patch
python docs/development/aws-cli-backend-handoff/verify_handoff.py
```

`CODE_INDEX.json`은 팀 기준의 파이프라인 소스·계약·의존성과 선택 문맥 소스의 경로/원본 Git blob SHA-256을 기록합니다. 전체 팀 소스는 이 브랜치의 원래 경로에서 읽고, 문맥 추가분은 패치에서 읽을 수 있습니다. 전체 AWS 서버 패키지·네이티브 인증 바인딩·실사용자 DB·모델 가중치는 포함하지 않습니다. 다른 로컬 미추적 실험 파일도 업로드하지 않았습니다.

## 기능 대응·검증 완료 기준

`FUNCTIONAL_PARITY.csv`를 iOS 및 실제 AWS API 명세와 대조해 채워 주세요. HTTP method/route를 이 문서에서 임의로 만들지 않았습니다. 서버 담당자가 실제 endpoint, 인증 방식, 요청/응답, 검증 결과를 제공해야 합니다. 현재 표의 AWS 기능은 모두 미검증이며 추가 기능 목록은 iOS 코드에서 보충해야 합니다.

1. **인증:** QR/브라우저/코드 교환에서 사용자 승인·유효기간·재사용 차단·세션 바인딩을 검증합니다. 로그아웃의 서버 세션/refresh/access 토큰에 대한 효력을 구분하고, CLI가 토큰을 지우기만 한 것을 서버 무효화 증명으로 사용하지 않습니다.
2. **본인 데이터:** 사용자 ID를 CLI 입력만으로 신뢰하지 않습니다. 서버 인증 주체로 소유자를 정하고 다른 계정의 제품/루틴/문진/이력 요청은 거절해야 합니다.
3. **iOS 기능 동등성:** 검색/선택과 실제 사용을 구분하고 제품 ID·version, 회차·순서·시간대를 보존합니다. 삭제 영향과 취소·정정·재개·중복 요청 동작도 앱과 같아야 합니다.
4. **저장:** 명시적 승인 이전의 SLM 안내는 승인 루틴을 덮어쓰지 않습니다. 기존 `saved=false`/`requires_approval=true` 및 output-only mirror 경계를 보존하고, 앱의 실제 저장 API 성공과 모델 응답을 구분합니다.
5. **문맥:** 현재 보고와 과거 보고, 기록 시각과 실제 사용 시각, 제품별/회차별 범위, 미상·거절·정정을 보존합니다. 과거 데이터로 현재 관찰이나 개선/악화를 발명하지 않습니다. KB 결론을 다른 필드명으로 몰래 주입하거나 이번 범위에 날씨 API를 추가하지 않습니다.
6. **추론 검증:** 실제 SLMRequest 및 원출력·guardrail 이후 출력·근거 refs·모델 식별자·지연·fallback 여부를 구분합니다. HashFallback/모의 HTTP가 통과한 것을 실제 Qwen/GPU/RAG 품질 검증으로 보고하지 않습니다.
7. **자료 공유:** 합성 AWS 테스트 계정부터 검증하며 개인 데이터·비밀번호·토큰·키는 Git/공개 대화에 올리지 않습니다. 권한에 따라 서버가 반환하는 JSON만 사용합니다. QR 세션·인증 헤더도 raw 증빙에서 제거합니다.

완료 시 전달해 주실 것: AWS 개발 환경 주소/버전(비밀 제외), 재현 가능한 CLI 명령, 실제 iOS 기능↔API↔CLI 대응표, 합성 raw 요청/응답, 저장 전후 재조회 및 실패/격리 시험 결과, 미지원/미검증 기능 목록. 미러 설치 방법은 Pi 모델·OS·접속 방식이 확인된 후 별도로 정리합니다.
