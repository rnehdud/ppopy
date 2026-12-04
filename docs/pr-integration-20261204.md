# PR 통합 검증 — 2026-12-04

사용자 요청에 따라 준비된 공개 저장소 PR을 검토했다. 원래 SkinAnalysis와 기존 작업 폴더의 미커밋 작업은 수정하지 않고 별도 워크트리에서 충돌을 해소했다. 원격 main에 직접 push하지 않고 각 PR의 작업 브랜치를 갱신한 뒤 GitHub PR 병합을 사용한다.

## 통합 범위

- #56은 #53·#55의 커밋을 모두 포함한다. #55의 base를 main으로 바꾼 뒤 #56을 merge commit으로 병합하여 두 선행 PR도 병합 상태로 보존했다.
- #54 사진 갤러리는 최신 최종 제출물 탐색 구조와 함께 유지한다. 이미지 52개의 바이트 수·SHA-256·갤러리 참조를 확인했다.
- #14는 11월 9일의 비활성 iOS 소스 스냅샷으로 표시하고 현재 앱 소스 링크와 구분했다. 안내 README 외 스냅샷은 원래 PR 바이트를 보존한다.
- #46은 지역 날씨를 최신 사용자 문맥·Daily·승인/미러 경로와 함께 보존한다. weather_context는 확인된 사용자 피부 관찰과 분리하며, 위치가 없으면 기본 지역을 만들지 않는다.
- #16·#19·#49는 작성자가 Draft로 남긴 평가·런타임 체크포인트·실제 인증 클라이언트 후보다. 이 작업은 사람 평가나 Windows/실제 회원 검증을 대신하지 않으며 Draft를 임의로 완료 처리하지 않는다.

## 날씨 통합에서 보완한 부분

최신 SLM 입력의 user_context·Daily 모드·원격 RAG 경로와 날씨 입력을 모두 보존했다. 초기 날씨 회귀 중 안전 hold 시험의 대역 함수가 새 proactive_maintain 인자를 받지 못해 1 failed / 189 passed였다. 현재 서명에 맞게 대역만 수정했으며 hold에서 날씨를 호출하지 않는 검사는 유지한다.

새 weather 모듈이 읽는 정책 JSON을 내부 작업자 소스 ZIP에 명시적으로 포함했다. 원본 checkout을 참조하지 않는 격리 프로세스에서 ZIP만 풀어 worker import를 검증한다. 과거 v1 저장 세션에서 선택적 weather_region이 없으면 unknown(None)으로 복구하며, 다른 필수 필드 누락과 세션 식별자 불일치는 계속 거절한다. 새 지역 값의 JSON 저장/복구, 날씨와 사용자 문맥/Daily 입력의 공존도 검사했다.

기존 9개 runtime의 원본 manifest는 그대로 보존한다. 변경한 worker와 packager 두 파일은 [별도 후속 해시 기록](../app-integration/ios-runtime-weather-20261204.json)에 이전·현재 해시를 연결했다. verify_runtime은 이 명시적 후속 기록을 확인하고 현재 바이트를 검증한다. 과거 원본·KB·overlay의 해시나 acceptance 기대값은 변경하지 않았다.

## 실행한 검사

| 대상 | 결과 |
| --- | --- |
| #56 공개 런타임: control_plane_preview / proactive / slm_dev | 174 passed |
| #56 클라이언트 JavaScript | 15 passed |
| #46 통합 후 같은 런타임 + 날씨 및 패키지/복구 회귀 | 200 passed |
| #46 v3 계약·SLM·ControlPlane·iOS bridge·문맥 투영 회귀 | 78 passed |
| #46 클라이언트 및 위치 JavaScript | 21 passed |
| KB 구조 | 95/95 |
| 최종 공개 앱 KB 실행 | 0.6.2 기본값·60카드·명시적 과거0.6·시간 단독 보류·현재 정책5/5 |
| 원본 / overlay / runtime | 27 / 40 / 9개 해시 일치, runtime 후속2개를 명시 |
| 날짜별 소스 스냅샷 | 310 / 8 / 2 / 44개 해시·문법 검사 통과 |
| #14 iOS 웹 소스 | npm ci 및 TypeScript/Vite build 통과 |
| 새 변경 diff | 최신 main 대비 whitespace 검사 통과 |

174개와 200개, 15개와 21개 검사는 겹치는 회귀를 포함하므로 별도 독립 표본으로 합산하지 않는다. GitHub CI는 등록되지 않아 위 수치는 로컬 검사다. Starlette/httpx 경고와 과거 iOS 웹 스냅샷의 큰 번들 경고는 남는다. 초기 KB 보고서 저장은 outputs 디렉터리가 없어 실패했고 디렉터리 생성 후 같은 검사를 재실행했다. 이미 main에 있던 IEEEtran.cls의 공백은 배포 원본 바이트를 보존했다.

## 재현

저장소 루트에서 실행한다.

```sh
uv run --locked --python 3.12 --project courses/ai-applications/experiments/cos-agent python -m pytest -q tests/control_plane_preview tests/proactive tests/slm_dev courses/ai-applications/experiments/cos-agent/tests/test_weather_context.py
uv run --locked --python 3.12 --project courses/ai-applications/experiments/cos-agent python -m pytest -q courses/ai-applications/experiments/cos-agent/tests/test_v3_contracts.py courses/ai-applications/experiments/cos-agent/tests/test_slm_client.py courses/ai-applications/experiments/cos-agent/tests/test_control_plane_api.py courses/ai-applications/experiments/cos-agent/tests/test_control_plane_v3.py courses/ai-applications/experiments/cos-agent/tests/test_ios_bridge.py courses/ai-applications/experiments/cos-agent/tests/test_slm_context_projection.py
node --test app-preview/client.test.mjs app-preview/weather-location.test.mjs
python3 tools/verify_source_manifest.py
python3 app-integration/checks/verify_overlay.py
python3 app-integration/checks/verify_runtime.py
python3 app-integration/checks/check_final_app.py
```

Python 검사를 먼저 실행하면 클라이언트 검사가 사용하는 합성 궤적이 outputs에 생성된다. 원본 명령·실패/성공 로그는 작업자의 로컬 PR 검토 디렉터리에 보존했으며 outputs·가상 환경·인증정보는 커밋하지 않았다.

원래 엄격 acceptance의 다섯 불일치와 최종 앱의 미러 동시 조회 55P03은 이 병합의 해결 범위가 아니다. 전체 원본 acceptance, iOS 실기기, Windows 보관소, 실제 Google/AWS 회원 흐름, 클라우드 배포·DB migration·모델 실행을 이번에 다시 수행한 것으로 해석하지 않는다. production_enabled=false 경계와 기존 사람 승인 이력을 유지한다.
