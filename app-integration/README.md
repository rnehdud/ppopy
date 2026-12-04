# AFA → SLM 필드 보존: 실제 앱 통합 소스

**추가 공유:** [앱 구현·카탈로그·도구·설계 파일 인덱스](APP_SOURCE_INDEX.md).

**최신 진입점:** [최종 앱 통합 소스·KB 0.6.2·확인 범위](FINAL_APP.md). 이전 날짜별 원본과 해시는 그대로 보존한다.

[스마트미러 단품명 정본 연결](../docs/mirror-canonical-2026-12-04.md)의 운영 반영과 기기 확인 상태를 기록했다.

2026-12-04의 [카탈로그·점검 DB 개선 및 실기기 측정](../docs/review-latency-2026-12-04.md)과 [후속 선별 소스](snapshots/2026-12-04-review-latency/README.md)를 추가했다.

**2026-12-04 후속:** [최신 작업 인계와 검증](../docs/project-progress-2026-12-04.md), [iOS/Lambda 내부 작업자](IOS_LAMBDA_RUNTIME.md), [선별 앱 소스 스냅샷](snapshots/2026-12-04/README.md)을 추가했다. 아래 11월 30일 overlay와 해시는 당시 배포 기록으로 보존한다. 최신 작업 트리를 Lambda 46/build 24의 정확한 배포본으로 해석하지 않는다.

2026-11-30 사용자 지시에 따라 이전 v2 변경안·구현과 후속 배포 변경을 **rnehdud/ppopy**에 함께 반영한다. 기존 SkinAnalysis 원격에 잘못 공유했던 링크를 이 경로로 정정한다.

- [v2 변경안](../docs/afa/AFA_SLM_FIELD_CONTRACT_CHANGE_V2.md)
- [구현 보고서](../docs/afa/evidence/field-context-20261130/IMPLEMENTATION_REPORT.md) — 최초 로컬 구현 당시 기록
- [배포·검증 원장](../docs/afa/evidence/field-context-20261130/DEPLOYMENT_REPORT.md) — 최신 실제 상태
- [파일별 해시](source-manifest.json)

## 적용 구조

`overlay/skin_engine/`는 Lambda 45 기반에 적용하여 46번에 배포한 17개 파일의 정확한 소스다. `overlay/frontend/src/`는 아이폰 build 23의 화면 흐름 위에 필드 표시를 추가한 build 24 소스와 대응 테스트다. 원본과 같은 상대 경로에 적용한다. 빈도 원값·미응답 사유·사실 출처/시각·전체 맥락·실행 조건·부담·미완료 상태를 유지한다. AFA 질문/판단을 다시 설계하거나 DB 쓰기/모델 호출을 추가하지 않는다.

이것은 기존 앱에 적용하는 통합 변경이다. 루트의 팀용 `app-preview/` 및 `beauty_agent`의 Plan 없는 SLM 계약은 그대로 둔다. 이 설명용 Plan을 팀 SLMRequest에 직접 넣어서는 안 된다. 모델 생성·연구 활성화·사용자 컨텍스트 자동 갱신은 포함하지 않는다.

전체 배포 ZIP, 키, 실제 사용자 응답, 네이티브 인증 바인딩은 공개하지 않는다. 공개 저장소에 과거 전체 운영 저장소 이력을 밀어넣지 않고, 이번 기능에 필요한 소스·시험·문서를 경로별로 선정했다. 권한 확인/암호화/DB의 기존 실행 기반은 승인된 배포 패키지에서 재사용한다.

## 검증 재현

독립적으로 공개 파일 해시와 Python 문법을 확인한다:

```sh
python3 app-integration/checks/verify_overlay.py
```

승인된 **Lambda 45 원본 ZIP**을 보유한 구현자는 다음 명령으로 로컬 통합 패키지를 만들고 실제 패키지 경로로 질문/판단/필드 보존을 검증할 수 있다. 기본 패키지 해시가 다르면 중단한다. 네트워크·AWS·사용자 DB에 접근하지 않는다. 생성물은 `.gitignore`의 `outputs/`에만 둔다.

```sh
python3 app-integration/checks/verify_overlay.py --base /absolute/path/sealed-auth45.zip --output outputs/field-context-local.zip
python3 app-integration/checks/check_context_archive.py outputs/field-context-local.zip
python3 app-integration/checks/check_legacy_archive.py outputs/field-context-local.zip
```

`overlay/tests/`의 기존 pytest 파일은 기존 앱 시험 기반(`test_kb_member_rounds`, 임시 PostgreSQL 등의 fixture)을 사용하는 통합 시험 원문이다. 루트 팀 preview에 그대로 섞어서 실행하지 않는다. 독립 패키지 검증은 위 `checks/`가 담당한다. React 시험 역시 기존 앱의 frontend 의존성/설정 위에서 실행한다. 실제 배포 전 동일 화면 절차로 29개 통과했으며 기존 React act 경고는 남아 있다.

## 배포와 되돌리기

실제 클라우드 적용은 명시적으로 허가된 owner QA 범위에서 수행했다. 이 저장소를 내려받는 것만으로 배포·모델·실사용자 수집이 켜지지 않는다. 저장된 새 결과의 reader와 pin을 보존해야 하므로 단순 파일 제거는 롤백이 아니다. 새 점검 진입을 중지할 때도 이미 시작한 계약을 해석할 원 버전을 유지한다.
