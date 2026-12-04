# iOS / Lambda 내부 런타임

앱의 외부 주소는 기존 AWS API Gateway/Lambda다. Modal OpenAI 호환 주소는 서버의 모델 연결값이며 iOS에 API 키를 넣지 않는다. `tools/ios_lambda_runtime.py`는 공개 HTTP 핸들러가 아니라 인증된 호스트가 JSON stdin/stdout으로 호출하는 내부 작업자다.

호스트는 완료된 상담의 원래 `field_context`, `context_as_of`, 서버 카탈로그 및 revision으로 첫 `turn`을 생성한다. 후속 문진은 같은 `request_id`와 직전 서버 `state`, 명시적 `selection`을 사용한다. `daily`는 완료된 세션의 원본 state를 요구한다. 작업자는 Plan/KB 판단을 SLM 요청에 넣지 않으며 두 모델의 응답을 기존 HardSafetyGuardrail로 검사한다. 날씨·위치·캘린더 연결이 없으면 unknown으로 전달한다.

호스트가 담당하는 계약:

- 사용자 인증·소유권·유효 동의와 기존 HOLD를 외부 호출 전에 확인한다.
- state는 클라이언트 입력으로 받지 않고, 원결과의 보관기한을 넘기지 않는 암호화 서버 기록으로 저장한다.
- 외부 호출 뒤 동의·원본·루틴 revision·세션 step을 다시 확인한 뒤 저장한다.
- 루틴 승인은 현재 서버 baseline의 정확한 diff와 카탈로그 version을 확인하고 revision CAS·갱신·감사를 단일 DB 거래로 수행한다. 이 작업자는 DB에 쓰지 않는다.

환경 변수는 기존 `control-plane-modal.env.example`의 `PPOPY_INFERENCE_BACKEND=openai`, `PPOPY_SLM_*`, `PPOPY_DAILY_SLM_*`를 사용한다. 키는 서버 비공개 설정으로만 주입한다. 모델은 epoch1-checkpoint-280 / base를 별도로 고정한다. 입력 2 MiB, 작업자 전체 20초 제한이 있으며 호출 호스트는 별도 전체 제한을 적용해야 한다. Lambda의 남은 시간뿐 아니라 API Gateway까지 포함한 실제 응답 시간을 검증해야 한다.

소스 패키지 생성:

```sh
python3 tools/package_ios_lambda_runtime.py --output /tmp/ppopy-ios-runtime-source.zip
```

이 ZIP은 소스·KB·RAG와 hash manifest만 포함한다. 대상 Linux/Python/아키텍처에 맞게 `app-integration/ios-runtime-requirements.txt`를 패키지 루트의 `vendor/`에 설치한다. `vendor`는 서버 CPU 의존성만 포함하며 vLLM·Torch·GPU는 필요 없다. 같은 이름의 호스트 `skin_engine`과 섞이지 않도록 독립 경로/프로세스를 사용하고, 호스트의 `PYTHONPATH`를 상속하지 않는다. 런타임을 HTTP 인터넷에 직접 노출하지 않는다.

`tests/control_plane_preview/test_ios_lambda_runtime.py`는 새 hub에 JSON state를 복원하고 선택 문진·Daily를 재개하는 합성 회귀다. 운영 DB·AWS 네트워크·실제 회원 기기의 완료 증거를 대신하지 않는다. 기존 `app-integration/overlay`와 source manifest는 변경하지 않았다.


## 요청형 서빙과 비동기 복구 (2026-12-03)

사용자 선택은 요청 때만 GPU를 시작하는 운영 방식이다. Modal 배포는 `PPOPY_VLLM_MIN_CONTAINERS=0`, `PPOPY_VLLM_SCALEDOWN_SECONDS=60`으로 설정한다. 앱은 기존 AWS 주소에 접수하며 Modal 키·주소를 앱에 저장하지 않는다.

호스트 `member_agent_jobs`는 기존 암호화 기록 저장소에 원상담의 보관기한을 상속한 queued/claimed/failed 기록을 남긴다. HTTP는 접수 상태를 즉시 반환하고 같은 고정 버전 Lambda를 비동기로 호출한다. 내부 이벤트에는 짧은 기존 회원 세션 토큰과 명령 식별자만 포함되며, 상담 사실은 서버에서 다시 인증·복호화한다. 비동기 큐는 최대 보관 60초, 함수 오류 재시도 0회다. 동일 작업은 DB 잠금 아래 한 번만 점유한다.

백그라운드 작업자는 인증된 `/models`로 모델 준비를 최대 600초 기다린다. Modal의 303 결과 URL은 동일 origin/path만 허용하고 전체 시간 제한을 유지한다. 이후 비동기 모드에서는 요청 생성 60초, 전체 작업자 65초, 호스트 프로세스 70초 제한이 적용된다. 동기 모드 기본값 15/20/22초는 유지하며 클라이언트가 시간 제한을 지정할 수 없다. 공개 HTTP에서 내부 실행 명령을 호출할 수 없다. 저장 직전에 회원·동의·원상담·루틴 revision·세션 step을 재검증한다. Lambda의 최장 실행은 900초, 점유 유효기간은 960초다. 실패 또는 미실행이 확인되면 사용자 버튼으로 최대 3회 시도하고 자동 재생성하지 않는다.

앱은 `agent_result`를 조회해 준비 중/완료/실패 상태를 복원하고, 준비 중에는 5초 간격으로 조회한다. 화면이 사라지면 조회를 취소하며 서버 작업은 계속된다. 생성 중 루틴 승인 UI는 비활성화된다. 이 설명은 구현 계약이며 운영 배포 및 실제 iPhone E2E 완료 여부는 별도 증거로 판단한다.
