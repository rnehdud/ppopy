# Pi에서 동기화한 일일 보드·캘린더 실행 구성

2026-12-03 사용자가 다른 Pi 작업 세션을 통해 동기화한
`SmartMirrorUI/ppopy-mirror`의 실행 파일을 공유한다. 현재 화면은 기존
`MagicMirror/modules/MMM-Ppopy`가 아니라 `/opt/ppopy`의 `smart-mirror/`이다.
이 공유 작업에서는 Pi에 배포하거나 서비스를 재시작하지 않았다.

## 변경된 구성

- 화면: 상단·중앙 반사 영역을 비우고 하단에 시계·날씨·일일 브리핑·루틴·캘린더 배치.
- 브리핑: `GET /proactive/mirror/latest`.
- 독립 캘린더 위젯: `GET /proactive/mirror/calendar`. 일정 제목을 표시하며,
  기존 latest 응답에는 제목을 추가하지 않는다. 공용 화면의 일정 제목 노출은
  계정 인증·표시 동의 설계와 별도로 검토해야 하는 개발용 구현이다.
- 서버: `/opt/ppopy`, `ppopy-mirror.service`, 포트 `4188`.
- 갱신: 부팅 15초 후 및 20분마다 개발용 `daily_sun_cleansing` 프리셋을
  `force_refresh=true`로 생성한다. 실제 사용자 승인 루틴의 AWS 동기화가 아니다.
- 키오스크: Chromium/X11, `magicmirror-kiosk-xsession`이 로컬 loader를 연다.

## 조회·수동 실행

현재 설치된 Pi에서 상태 확인:

```bash
systemctl status ppopy-mirror.service ppopy-daily-refresh.timer --no-pager
journalctl -u ppopy-mirror.service -n 50 --no-pager
```

동일 서버를 수동 실행할 경우 기존 서비스와 중복 실행하지 않는다:

```bash
cd /opt/ppopy
.venv/bin/python tools/control_plane_preview.py --port 4188
```

화면은 `http://127.0.0.1:4188/mirror/`, 합성 미리보기는
`http://127.0.0.1:4188/mirror/?demo=ready`다.

## 파일 설치 위치 대응표

이 파일들은 현재 실행 구성의 공유본이며 아래 명령을 자동 실행하지 않는다.
전체 X11/Chromium/Python 환경 설치기는 아니므로 새 Pi의 OS와 런처를 먼저 확인한다.

| 공유 파일 | Pi 설치 위치 |
|---|---|
| ppopy-mirror.service | /etc/systemd/system/ppopy-mirror.service |
| ppopy-daily-refresh.service | /etc/systemd/system/ppopy-daily-refresh.service |
| ppopy-daily-refresh.timer | /etc/systemd/system/ppopy-daily-refresh.timer |
| ppopy-refresh-daily.sh | /usr/local/bin/ppopy-refresh-daily.sh (0755) |
| magicmirror-kiosk-xsession | /usr/local/bin/magicmirror-kiosk-xsession (0755) |
| magicmirror-display.conf | /etc/magicmirror-display.conf |
| ppopy-loader.html | /opt/ppopy-loader.html |

설정 자료는 Pi 4B/DietPi Bookworm을 대상으로 하지만 이 공유 작업에서 실제
Pi OS·Python 버전을 직접 조회하지 못했다. UI는 브라우저 JS/CSS이며 Python은
FastAPI 서버 실행에 사용된다.

## 인증 경계와 검증

현재 개발 API의 선택형 공통 키 + `user_id`는 AWS 본인 계정 인증을 대신하지 않는다.
AWS CLI의 로그인·제품 변경·문진·저장·재조회·로그아웃 동작 완료를 뜻하지 않는다.
`.env`, OAuth 토큰, DB, 개인 일정, `config.local.mjs`, SSH 키는 포함하지 않는다.
실제 캘린더를 재연결하려면 본인의 별도 인증이 필요하다.

공유 브랜치에서 JS 테스트 11개, Python 관련 테스트 68개를 통과했고
`verify_source_manifest.py`의 원본 27개 해시가 일치했다. Windows Git의 CRLF
변환 때문에 최초 검증에서 원본 해시가 달랐으나, 이 격리 작업 공간의 원본을
커밋된 바이트 그대로 복원한 뒤 재검증했다. 원본 내용·기준 해시·테스트 기대값은
변경하지 않았다.
