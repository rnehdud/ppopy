# 뽀피 앱 구현 소스와 공유 기록 — 2026-12-04

앱 구현을 검토할 때는 [현재 통합 소스](FINAL_APP.md)와 [이번에 추가한 504개 파일 목록](APP_SOURCE_FILES.md)을 함께 본다. 이미 공개된 핵심 구현은 중복 복사하지 않고, 남은 앱 소스와 필요한 보조 모듈·현재 카탈로그·개발 도구·설계 자료를 추가했다.

## 추가 공유 범위

| 영역 | 파일 수 | 내용·출처 |
| --- | ---: | --- |
| 앱 서버·클라이언트 보조 구현 | 281 | [인증·세션·권한·보관·탈퇴·카탈로그·루틴·회귀 소스](snapshots/2026-12-04-app-support/README.md) |
| 카탈로그·처방 이력 | 4 | [정본 제품/처방 기록과 시트 사실 투영·과거 버전](snapshots/2026-12-04-catalog-data/README.md) |
| 빌드·합성 시나리오·SLM 도구 | 145 | [오프라인 빌드·평가·검증·실험 준비 코드](snapshots/2026-12-04-app-tooling/README.md) |
| 아키텍처·설계·UI 개발 자료 | 74 | [기존 설계 문서와 프로토타입](snapshots/2026-12-04-app-design-docs/README.md) |

각 영역의 `source/`는 SkinAnalysis의 원래 상대 경로를 유지한다. `source-manifest.json`은 원본 작업 파일 해시, 공개본 해시, 원본의 Git 상태, 예시 식별자 치환 등 변환을 기록한다. 이 커밋들은 **기존 작업을 공개하는 커밋**이다. 업로드 날짜가 모든 기능의 최초 구현일이라는 뜻은 아니며, 기존 저자·과거 커밋·실행 기록을 다시 쓰지 않는다.

이미 공개된 11월 iOS 소스는 [app-snapshot](../app-snapshot/README.md), 현재 화면·AFA/SLM·미러·DB·KB 연결은 [기존 통합 계층](FINAL_APP.md), 실행 가능한 수업 미리보기는 [app-preview](../app-preview/README.md)에 있다. 팀의 역할과 제출물은 [루트 README](../README.md)에서 확인한다.

## 공개 자료로 확인한 것

이번 추가 파일 504개의 원본 해시를 로컬 작업 파일과 대조했고, 공개본의 목록·해시·Python 369개 문법·JSON 12개·합성 JSONL 38행 파싱을 확인했다. 기존 스냅샷, frozen KB, 초기 import, overlay와 iOS runtime의 해시 검사도 통과했다. 자세한 명령과 출력은 [검증 기록](../docs/app-source-completion-20261204.json)에 남겼다.

통합 보기는 902개 파일이다. KB 기본값 0.6.2, 카드 60개, 명시적 과거 KB 접근, 시간값만으로 행동 변경을 확정하지 않는 처리와 현재 정책 5개 사례를 검사했다. 카탈로그는 제품/처방 기록 3,225건, 현재 시트 관측 2,929건과 과거 관측 130건의 원문·버전 보존, 알려진 이름 연결 거절 3건을 확인했다. 이 숫자는 독립 처방 수·추천 자격 수·효능이나 임상 정답 수가 아니다.

```sh
python3 tools/materialize_final_app.py --output outputs/app-source-review
python3 app-integration/checks/check_final_app.py
python3 app-integration/checks/check_shared_catalog.py
python3 app-integration/snapshots/2026-12-04-app-support/verify_snapshot.py
python3 app-integration/snapshots/2026-12-04-catalog-data/verify_snapshot.py
python3 app-integration/snapshots/2026-12-04-app-tooling/verify_snapshot.py
python3 app-integration/snapshots/2026-12-04-app-design-docs/verify_snapshot.py
```

`outputs/app-source-review`는 존재하지 않는 새 폴더여야 한다. 생성된 `review-source-index.json`으로 각 통합 파일의 공개 원본 위치를 찾을 수 있다. 원본 경로가 생략된 비공개 증거를 가리키는 문서는 원본 참조임을 표시했다. 전체 인증·네이티브 앱·DB·실기기 테스트는 이번 파일 공개 과정에서 재수행하지 않았다. 원래 57개 사례 감사의 알려진 불일치 5개도 그대로 남아 있다.

## 공개하지 않은 자료

개인 응답·계정 자료·키·인증 바인딩·원본 비공개 XLSX·전체 배포 ZIP·학습 가중치·제3자 원문과 페이지 캡처·재배포 검토가 끝나지 않은 원문 포함 학습 자료·반복 생성 증거는 제외했다. 해당 원본이나 로컬 변경을 삭제하지 않았다. 전체 앱 자료 공유를 요청한 범위와 이전 제외 범위의 변경은 [저장소 범위](../docs/repository-scope.md#user-authorized-remaining-app-source-and-catalog-2026-12-04)에 기록했다.

공개 소스 구성은 코드 검토와 지정한 오프라인 검증용이다. 운영 배포, GPU 학습, 결제, 실제 사용자 수집·연구의 활성화는 포함하지 않는다.
