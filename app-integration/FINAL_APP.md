# 최종 앱 소스와 확인 범위 — 2026-12-04

현재 앱 작업을 한 경로에서 검토하기 위한 진입점이다. 기존 앱 통합 변경(#53), 카탈로그·DB·미러 후속(#55)에 KB 0.6.2 기본 실행 연결을 추가했다. 기존 팀 미리보기와 과거 KB/overlay는 보존한다.

추가 앱 소스·현재 카탈로그·검증 도구·설계 자료는 [파일별 공유 인덱스](APP_SOURCE_INDEX.md)에서 확인한다.

## 현재 소스 보기

아래 순서로 각 선별 소스를 적용한 로컬 통합 보기를 만든다. 원래 파일을 덮어쓰지 않고 새 폴더만 허용한다. 파일별 원본 위치·해시는 생성된 `review-source-index.json`에서 찾는다.

```sh
python3 tools/materialize_final_app.py --output outputs/final-app
```

| 순서 | 소스 |
| --- | --- |
| 1 | [앱 화면·카탈로그·AFA/SLM·미러·저장·전송](snapshots/2026-12-04/README.md) |
| 2 | [DB 0107·원자적 점검 시작과 왕복 축소](snapshots/2026-12-04-review-latency/README.md) |
| 3 | [미러 정본 단품명](snapshots/2026-12-04-mirror-canonical/README.md) |
| 4 | [KB 0.6.2·현재 정책·과거 복구](snapshots/2026-12-04-final-kb062/README.md) |
| 5 | [앱 서버·클라이언트 보조 소스](snapshots/2026-12-04-app-support/README.md) |
| 6 | [현재 카탈로그·처방 이력](snapshots/2026-12-04-catalog-data/README.md) |
| 7 | [빌드·합성 시나리오·SLM 검증 도구](snapshots/2026-12-04-app-tooling/README.md) |
| 8 | [아키텍처·설계·UI 개발 자료](snapshots/2026-12-04-app-design-docs/README.md) |

현재 공개 자료만으로 실행 가능한 KB 검사는 아래와 같다. 인증·DB·KMS·전체 iOS 빌드에 필요한 비공개 호스트/입력을 제공하는 배포 패키지는 아니다. 팀에서 바로 실행할 별도 화면은 [app-preview](../app-preview/README.md)를 사용한다.

```sh
python3 app-integration/checks/check_final_app.py
python3 app-integration/snapshots/2026-12-04-final-kb062/verify_snapshot.py
python3 tools/verify_source_manifest.py
python3 app-integration/checks/verify_overlay.py
```

## 실제 앱 확인

비공개 운영 앱의 주 서버 71에 KB 0.6.2 연결을 반영했다. 실제 iPhone 13 Pro 일반 앱에서 가상 입력의 세안 행동 질문·안내를 확인하고 저장 목록에서 같은 결과를 재조회했다. 개인 응답·기록 식별자·기기 캡처는 공개하지 않는다. 제한된 소유자 QA이며 일반 출시·임상 검증·전체 안정성 확인은 아니다.

미러 동시 조회의 DB 잠금 시간 초과(`55P03`)는 남아 있다. 확인 중 일시 제한한 미러 조회는 원복했고 진단 버전 대신 정식 71로 복원했다. 추가 답변 비교는 실기기에서 완료하지 못했으며 원래 앱의 합성 회귀와 구분한다. 시연용 제품·미저장 점검·임시 앱을 정리했고, 녹화는 사용자의 후속 요청으로 중단했다.

이 업로드는 운영 배포를 다시 수행하거나 연구·실사용 수집·결제·얼굴 분석을 활성화하지 않는다. 현재 검증 결과는 [공유 검사 기록](../docs/final-app-verification-2026-12-04.json)에 있다. 이번 후속 공유의 PR 병합은 사용자가 요청했다.
