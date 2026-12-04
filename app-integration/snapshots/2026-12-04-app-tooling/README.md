# 앱 검증·빌드·SLM 실험 도구 — 2026-12-04

앱 후보 빌드·검증, 루틴 합성 사례, 검색·SLM 평가와 학습 도구의 검토 가능한 소스를 공유한다. 모델 가중치와 실제 학습·평가 출력, 외부 문헌을 포함한 대규모 데이터셋은 이 묶음에 포함하지 않는다.

총 145개 선별 파일이다. `source/`는 원래 상대 경로를 유지한다. [파일별 출처와 원본·공개본 해시](source-manifest.json)에 변경 여부와 치환 내용을 기록했다. 기존 파일의 작성일을 이번 업로드 날짜로 바꾸지 않는다.

운영 계정/API 식별자·개인 로컬 경로는 예시로 바꾸고 필요한 변경만 기록했다. 운영 인증 바인딩·키·사용자 자료·승인 원장·배포 ZIP은 별도다. 이 자료는 코드 검토·오프라인 재현용이며 서버·GPU·DB·앱 배포를 실행하지 않는다. `production_enabled=false`, `standalone_application=false`를 유지한다.

```sh
python3 app-integration/snapshots/2026-12-04-app-tooling/verify_snapshot.py
```

검사기는 목록·파일 해시·Python 문법·JSON 파싱을 확인한다. 이 검사를 원래 앱의 모든 테스트·실기기·배포 성공으로 확대하지 않는다. 새 로컬 검사 결과와 전체 탐색은 [공유 인덱스](../../APP_SOURCE_INDEX.md)를 참조한다.

`data/afa/dryness_episode_v1`의 38개 요청은 `tools/export_dryness_episodes.py`가 고정 가상 시나리오를 재생해 만든 개발 사례다. 실제 회원 응답이나 독립 최종 평가로 세지 않는다. Modal 설정의 학습 활성값·데이터 경로는 비활성 공유값으로 치환했고 원래 해시는 보존했다.
