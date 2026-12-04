# 뽀피 앱·팀 런타임 작업 인계 — 2026-12-04

후속으로 카탈로그·DB 0107의 운영 반영과 실제 iPhone 응답 시간 비교를 확인했다. 당시 미반영 상태와 구분해 [후속 구현·측정 기록](review-latency-2026-12-04.md)에 남겼다.

최근 앱 작업을 검토할 수 있도록 선별 소스·합성 테스트·현재 상태를 정리했다. 이번 작업은 GitHub 공유이며 서버 배포, DB 적용, 기기 설치, 모델 실행을 하지 않는다. 기존 팀원 정보·제안서·동결 KB와 11월 30일 overlay를 보존한다.

## 가져온 코드

| 위치 | 내용과 사용 방법 |
| --- | --- |
| [iOS/Lambda 내부 런타임](../app-integration/IOS_LAMBDA_RUNTIME.md) | 실제 팀 코드 경로의 작업자·세션 JSON 복원·소스 패키징. 인증·동의·암호화와 승인 저장은 호스트 책임 |
| `beauty_agent/proactive/contracts.py`, `service.py` | 공통 순서가 미상인 루틴의 `order=null` 보존. 사용자 확인값과 일치하는 시간대별 순서만 전달 |
| `deploy/modal_qwen35_preview.py` | 요청형 서빙의 기본 idle 종료를 60초로 설정. 60–900초 범위만 허용. 이 공유로 Modal 배포를 실행하지 않음 |
| [앱 소스 스냅샷](../app-integration/snapshots/2026-12-04/README.md) | 310개 파일, 약 3 MB. 화면·카탈로그·AFA/SLM·미러·저장·전송 소스와 합성 회귀. 기존 앱 기반에 대한 검토 자료 |

팀이 바로 실행할 화면은 기존 [app-preview](../app-preview/README.md)다. 스냅샷의 파일을 루트 팀 코드 위에 일괄 덮어쓰지 않는다. 운영 앱에서 사용하는 설명 Plan과 팀의 Plan 없는 SLM 요청 계약은 구분한다.

## 현재 상태와 검증 범위

카탈로그 단일 정본 작업은 12월 4일 로컬 통합본이다. 검색·제품 등록·루틴 표시가 같은 ID/버전/단품명을 소비하고, 미확정 묶음은 신규 후보에서 제외하면서 기존 이력을 보존한다. 원본 자료·버전을 삭제하거나 사람 입력 XLSX를 덮어쓰지 않았다. 이 카탈로그 통합의 운영 배포·기기 적용은 미실시다. 전체 카탈로그 데이터와 시트 원본은 공개본에 포함하지 않았다.

12월 3일 비공개 운영 기록에는 본인 한 명의 상담→Solution/Daily→명시 승인→저장·재실행 복구와 원래 루틴 복원이 기록되어 있다. 이 문서는 그 작업을 새로 수행하거나 확인한 영수증이 아니다. 실제 답변·루틴·결과·기기 캡처·기록 식별자는 공유하지 않는다. 제한된 본인 QA를 일반 사용자 출시, 무기한 운영, 임상 효과나 독립 모델 성능으로 확대하지 않는다.

별도 SLM 연구는 256개 개발 입력의 첫 학습 기록과 중간 생성 결과가 있으며, 독립 1,000개 최종 비교는 일시정지 상태다. 학습 가중치·미검토 생성물·평가 입력은 이번 공유에서 제외했다. 앱에 연결된 모델과 이 후속 학습 실험을 같은 결과로 취급하지 않는다. 이번 작업은 중단된 실험을 재개하지 않는다.

## 이번 공유의 검사

검사마다 대상이 다르므로 숫자를 하나의 품질·표본 수로 합산하지 않는다. [기계 판독 검증 기록](app-integration-verification-2026-12-04.json)에 실행 명령과 원본 로그 해시를 기록한다.

| 검사 | 관측 결과 |
| --- | --- |
| 원래 앱의 선별 Python 통합 회귀, Python 3.12 / 로컬 PostgreSQL 17 | 242 passed, 실패·skip 0 |
| 원래 앱의 관련 프런트 검사 | 80 passed, 실패·skip 0 |
| TypeScript 및 `app_public_candidate` Vite 빌드 | 통과. 큰 번들 경고 유지 |
| 공개 팀 코드의 미리보기·Daily·가상 계정·내부 런타임 회귀 | 174 passed. 기존 Starlette/httpx 사용 중단 예정 경고 1개 |
| 공개 브라우저 클라이언트 | 합성 HTTP 궤적 생성 후 15 passed |
| 과거 원본과 overlay | 11월 5일 27개 / 11월 30일 40개 해시 일치 |
| 과거 KB 구조 | 95 passed, 실패 0 |
| 새 스냅샷 | 310개 목록/해시·Python 173개 문법·JSON 36개 확인 |
| 네이티브 HTTP 전송 | 합성 fixture를 지정한 관련 Swift 18 passed |
| 내부 런타임 소스 패키징 | 177개 파일 패키징 성공. CPU 의존성·배포 미포함 |

초기 검사에서 Python 기본 환경의 의존성 누락과 PostgreSQL 17 미지정으로 수집 오류·skip이 발생했다. 필요한 의존성과 기존 PostgreSQL 17 바이너리를 명시한 최종 실행이 위 결과다. 기존 테스트를 skip/xfail로 바꾸거나 기대값을 완화하지 않았다.

공개 클라이언트의 첫 단독 실행은 무시 경로 `outputs/control-plane-compatible/`의 HTTP 궤적이 없어 1개 실패했다. 기존 Python 회귀가 실제 합성 궤적 3개를 생성한 뒤 같은 클라이언트 검사가 통과했다. 이 입력 생성 순서를 아래 명령에 명시한다.

Swift 전체 검사를 필수 fixture·앱 bundle 환경 변수 없이 단독 실행했을 때 65개 중 52개 실패했다. 네이티브 전체 통과나 실제 기기 검증으로 기록하지 않는다. 이번에 복사한 네이티브 전송 변경은 별도 합성 transport fixture를 지정한 `PublicHTTPTests` 18개가 통과했다. iOS 위치 권한·실제 미러·전체 인증/서명 bundle 검증은 이번 공유의 완료 주장에 포함하지 않는다.

과거 동결 57개 acceptance audit의 다섯 불일치와 원래 엄격 테스트는 변경하지 않았다. 위 검사는 소프트웨어 회귀이며 그 불일치의 해결이나 독립 임상 평가가 아니다.

## 공개 저장소에서 재현

```sh
uv run --locked --python 3.12 --project courses/ai-applications/experiments/cos-agent python -m pytest -q tests/control_plane_preview tests/proactive tests/slm_dev
node --test app-preview/client.test.mjs
python3 tools/verify_source_manifest.py
python3 app-integration/checks/verify_overlay.py
python3 app-integration/checks/verify_runtime.py
python3 app-integration/snapshots/2026-12-04/verify_snapshot.py
python3 KB/Poppy_KB_v0.6/validate_poppy_kb_v0_6.py --report outputs/share-kb-structure.json
```

실제 회원 자료·키·토큰·비공개 시트·운영 승인/배포 ZIP·제3자 원문은 제외했다. 운영 계정/API/시트 식별자는 예시값으로 바꾸고 원본·공개본 해시와 변환을 분리해 남겼다. 원래 작업 트리·실행 중 상태·동의/연구/결제/출시 gate는 변경하지 않는다. 저장소 지침대로 별도 작업 브랜치와 PR로 공유하며 main 병합은 개발자가 결정한다.
