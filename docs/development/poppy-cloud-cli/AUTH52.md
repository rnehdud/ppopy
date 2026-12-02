# PC 로그인 배포 정보 — auth52

2026-12-03 KST에 신규 인증 경로 두 개를 AWS 서울 환경에 배포했다. 기존 29개 경로는 auth51에 유지했고 새 두 경로만 auth52에 연결했다. 개발 전용 stage로 분리된 환경이 아니므로 실제 운영 API로 취급한다.

- API origin: `https://jy6rpag9bc.execute-api.ap-northeast-2.amazonaws.com`
- 신규 로그인: `POST /api/v1/app/auth/cli/google`
- 본인 확인: `GET /api/v1/app/auth/cli/session`
- 활성 프로필: `skin_engine/config/poppy_browser_login.auth52.json`
- Google 승인 JavaScript 원본/리디렉션 URI: `http://127.0.0.1:8765`
- 기존 범용 `poppy_browser_login.json`은 계속 OFF다. 아래 `--profile`을 사용한다.

이 프로필의 Google client ID는 공개 클라이언트 식별자이며 비밀키가 아니다. provider secret·회원 토큰·DB 키는 포함하지 않는다. 프로필은 위 API origin에만 사용할 수 있다.

## Windows 실행

PR49 작업 브랜치의 저장소 루트에서 실행한다. 다른 작업 브랜치를 강제로 덮어쓰거나 reset하지 않는다. 현재 작업이 있으면 먼저 보존하고 브랜치를 전환한다.

```powershell
git pull --ff-only origin codex/smart-mirror-connection-20261202
python -m pip install -r requirements-cloud-cli.txt
$PoppyApi = "https://jy6rpag9bc.execute-api.ap-northeast-2.amazonaws.com"
python -m tools.poppy_cloud --url $PoppyApi login --profile .\skin_engine\config\poppy_browser_login.auth52.json
python -m tools.poppy_cloud --url $PoppyApi whoami
python -m tools.poppy_cloud --url $PoppyApi portfolio
```

Anki 등 8765를 사용하는 프로그램을 먼저 종료한다. 로그인 페이지에서 본인이 고지·연령 확인과 Google 계정 선택/연결을 완료한다. 기존 앱과 같은 Google 계정을 사용한다. 새 계정이면 같은 서버 흐름에서 가입하며 기존 앱 저장 데이터가 있다고 가정하지 않는다.

### Anki를 유지하는 대체 포트

CLI는 프로필의 `browser_origin`에서 바인딩 포트와 정확한 Host/Origin 검사를
함께 결정한다. `http://127.0.0.1:8767`을 대체 origin으로 사용할 수 있다.
자동 임의 포트 변경이나 인증 검사 완화는 하지 않는다.

**8767의 Google OAuth 승인 JavaScript 원본/리디렉션 URI 등록은 아직 확인되지 않았다.**
배포 담당자가 Google 등록 및 서버 코드 교환의 origin/redirect 계약을 확인한 뒤,
활성 auth52 프로필의 복사본에 `browser_origin`만
`http://127.0.0.1:8767`로 지정해 전달해야 한다. 고지·API origin·client ID는
그대로 유지한다. 로컬 포트 변경 시험은 실제 Google 로그인 검증이 아니다.
기존 8765 프로필은 변경하지 않았다.

2026-12-03 후속 대조: 배포 영수증의 패키지 해시와 일치하는 sealed auth52는
`browser_origin`을 정확히 `http://127.0.0.1:8765`로 검사하고 Google 코드 교환의
`redirect_uri`도 그 값으로 사용한다. **현재 배포에서 8767은 지원하지 않는다.**
Google 등록이나 CLI 프로필 변경만으로 해결되지 않으며, 기존 8765 지원을
보존하는 서버 변경·검증·별도 배포가 필요하다. 당장 실제 계정 시험은 Anki 등
8765 점유 앱을 종료하고 위의 기존 활성 프로필로 진행한다.

활성 고지 계약은 `1.1.0-app-protection`, 만 14세 이상, 약관 `terms-basic-2026-10-20-v2`, 일반 개인정보 `privacy-general-basic-2026-10-20-v1`, 민감정보 `privacy-sensitive-basic-2026-10-20-v3`다. 봉인된 auth51 원본과 공개 고지 페이지를 대조한 값을 사용했다. CLI가 동의를 자동 선택하지 않는다.

## 실제 검증 순서

1. 브라우저 로그인 뒤 CLI `logged_in=true`와 OS vault 저장 확인.
2. `whoami`로 본인 계정과 만료 확인. 계정 식별값/토큰은 채팅에 붙이지 않는다.
3. `portfolio` 조회 후 본인이 정한 시험 제품 변경을 `save-portfolio --json`으로 저장하고 재조회.
4. `draft` → `intake` 시작/응답 → `correct-answer` → 별도 프로세스의 `active`/`resume`으로 문진 상태 확인.
5. 명시적 `finish` 후 `history`/`summaries`/`show`로 저장 결과와 기록 시각 재조회.
6. `logout-check`으로 서버 로그아웃을 한 번 실행한 뒤 메모리에만 남긴 이전 세션으로 `whoami`와 `portfolio`의 401 거절을 확인한다. 토큰을 출력하거나 파일로 내보내지 않는다. 두 경로 모두 거절하면 종료 코드 0, 로그아웃 응답은 확인했지만 검증이 불완전하면 2다. 로컬 vault가 비어 명령을 시작하지 못한 것만으로 서버 폐기 성공으로 판단하지 않는다.

정확한 요청 구조와 상태별 복구는 [WORKFLOWS.md](WORKFLOWS.md)를 따른다. 기존 회원 사용 권한·쿼터는 이 배포로 확대하지 않았다. 허용되지 않은 계정/기능은 거절될 수 있으며 우회하지 않는다.

## 현재 확인한 범위

배포 실행 영수증: 40 SDK calls / 9 changes / outcome_unknown=false. Lambda 직접 익명 호출 두 건과 API Gateway 두 신규 경로는 401 `session_required`를 반환했다. 별도 PC에서 기존 session 경로를 포함한 세 경로의 익명 401도 확인했다. 기존 경로 target·auth51 보존을 배포 도구가 대조했다.

**실제 Google 신규 가입/기존 계정 로그인·제품 저장·문진·재조회·로그아웃 거절·계정 격리는 아직 검증 전**이다. 익명 401을 인증 성공으로 표시하지 않는다. 미러 서버/앱/Pi 연결도 별도다. 실패 시 토큰/코드/개인 응답 대신 명령 종류·HTTP 상태·고정 오류 코드·발생 시각만 우선 공유한다.
