# 뽀피 AWS 사용자 API CLI — 개발 후보

건일의 `docs/aws-cli-backend-handoff` / `06b03e0` 요구사항에 대응하는 작업이다. 기존 `tools/slm_dev.py`의 가상 계정·SQLite 모드는 그대로다. 새 CLI는 HTTPS 사용자 API에 요청하며 IAM/SSH/DB 비밀번호를 사용하지 않는다.

2026-12-03 01:30 후속 요청에 따라 **PC CLI의 실제 사용자 API 기능을 Pi·미러와 독립적으로 우선 진행**한다. 가입·제품 변경·문진 정정/재개·명시적 저장·재조회와 미지원 항목은 [작업별 실행 안내](WORKFLOWS.md)를 따른다.

**PC 인증 경로 두 개는 auth52로 배포했고 익명 401을 확인했다.** [정확한 API 주소·활성 프로필·Windows 실행 명령](AUTH52.md)을 사용한다. 기본 범용 프로필은 계속 OFF다. 실제 Google/AWS 로그인·저장·재조회 검증은 진행 전이며 로컬 HTTP·합성 서명·별도 PostgreSQL 시험을 실제 성공으로 계산하지 않는다. Windows 실기기·라즈베리파이 설치도 아직 검증하지 않았다.

미러 화면·기기 연결 프로그램은 [스마트미러 실행 문서](MIRROR.md)를 따른다. 합성 QR/결과 화면을 지금 확인할 수 있지만 실제 미러 연결은 서버·앱 검증 후 활성화한다.

## PC 사용 흐름

배포 담당자가 해당 AWS 환경과 정확한 고지 버전을 검증한 뒤 활성화 프로필을 제공해야 한다. 고지 버전을 임의로 채우거나 `enabled`만 켜지 않는다.

```powershell
python -m pip install -r requirements-cloud-cli.txt
$PoppyApi = "https://담당자가-확인한-API-호스트"
python -m tools.poppy_cloud --url $PoppyApi login
python -m tools.poppy_cloud --url $PoppyApi whoami
python -m tools.poppy_cloud --url $PoppyApi portfolio
python -m tools.poppy_cloud --url $PoppyApi history
python -m tools.poppy_cloud --url $PoppyApi logout
```

`login`은 PC 기본 브라우저를 열어 고지·연령 확인을 사용자가 직접 선택하고 Google 계정을 확인한다. 같은 Google 계정으로 두 번째 연결 승인을 완료하면 AWS가 원래 계정 식별·인증 코드 1회 사용·암호화된 provider grant 저장을 처리한다. CLI는 Windows Credential Manager / macOS Keychain / Linux Secret Service에 앱 세션을 보관한다. 평문 파일 fallback은 없다. Linux에서 Secret Service가 없는 환경은 실패하며 미러 전용 저장/자동시작은 별도 작업이다.

Google OAuth에는 `http://127.0.0.1:8765`를 JavaScript 원본과 리디렉션 URI로 등록했다(운영자의 실행 시점 승인 후 콘솔 저장 완료). 이 주소는 PC가 인증 결과를 받는 로컬 콜백이며, 데이터 조회 서버가 로컬이라는 뜻이 아니다. provider secret은 CLI에 제공하지 않는다. 등록 전파와 실제 Google 로그인은 별도 검증 대상이다.

로그인 전에 Anki 등 `127.0.0.1:8765`를 사용하는 프로그램을 종료한다. 콜백 서버는 포트를 독점하며 충돌하면 브라우저를 열거나 API를 호출하기 전에 명시적으로 실패한다. 포트를 임의 변경하면 승인된 Google origin과 달라지므로 설정 숫자만 바꾸지 않는다. CLI가 다른 프로그램을 자동 종료하지 않는다.

`session`은 기존 API의 활성 세션 영수증이다. `whoami`는 별도 신규 API에서 서버가 인증한 `account_ref`와 만료 시각을 받는다. 표시용 이메일이나 이름을 추정하지 않는다. 자동 refresh API는 없다. 만료 후 브라우저로 다시 로그인한다. Google refresh grant는 서버의 기존 계정 연결/해제용 암호화 저장에 남고 CLI에는 전달되지 않는다. `logout`은 서버의 `revoked=true`를 확인한 뒤 로컬 보관 세션을 지운다. 응답을 잃으면 성공으로 표시하거나 자동 재전송하지 않는다.

## 앱과 같은 요청 보내기

서버 로그인 뒤 OS 보관소 저장이 실패하면 방금 발급받은 앱 세션만 한 번 해제한다. `login_storage_failed_new_session_revoked_local_vault_unconfirmed`는 서버 해제 응답을 확인했지만 로컬 저장 결과가 불확실하다는 뜻이다. `login_storage_failed_new_session_revocation_unconfirmed`는 해제 응답도 확인하지 못한 경우다. 어느 경우도 로그인 성공으로 표시하거나 자동 재로그인하지 않는다. 다른 CLI 프로세스의 새 세션을 지울 수 있으므로 보관소 전체를 임의로 지우지 않으며, OS 보관소 문제를 해결한 뒤 새 로그인을 시작한다. 토큰·인증 코드·원래 OS 오류는 출력하지 않는다.

```powershell
python -m tools.poppy_cloud --url $PoppyApi api search-catalog --json search.json
python -m tools.poppy_cloud --url $PoppyApi save-portfolio --json portfolio-save.json
python -m tools.poppy_cloud --url $PoppyApi read --json read.json
python -m tools.poppy_cloud --url $PoppyApi intake --json answer.json
python -m tools.poppy_cloud --url $PoppyApi active
python -m tools.poppy_cloud --url $PoppyApi resume "sha256:서버가-반환한-64자리값"
python -m tools.poppy_cloud --url $PoppyApi correct-answer --json correction.json
python -m tools.poppy_cloud --url $PoppyApi show "sha256:서버가-반환한-64자리값"
```

카탈로그 검색 예시:

```json
{"version":"1.0.0-public-catalog-search-20261021","query":"제품명","include_ingredients":true}
```

서버 문진/회차 조회 예시:

```json
{"command":"session","operation_ref":"sha256:서버가-반환한-값"}
```

`read`와 `intake`에만 `version=poppy-kb-member-v1`을 넣는다. 나머지 payload는 그대로 전달한다. 답변의 `path`·`value`·`step`, 제품 ID·일정, 저장의 `expected_revision`, 시작의 `request_id`는 현재 서버 응답과 앱 계약에서 가져온다. 자동 답변 생성·미확인 관찰 생성·revision 덮어쓰기·재시도는 하지 않는다. 제품 수정/삭제는 별도 가상 API가 아니라 현재 portfolio를 읽고 명시적으로 수정한 뒤 같은 PUT API로 저장한다. 주간 일정 보존을 위해 앱과 같은 `Accept: application/json; portfolio=1.3.0`을 사용한다.

`api`의 선택 가능 목록은 `--help`와 `skin_engine/config/poppy_cloud_client.json`에서 확인한다. 카탈로그 검색(`products/search`)과 외부 후보 검색(`products/web-candidates`)을 구분한다. 외부 검색·실제 사용기록·동의 변경은 각 앱 계약에 필요한 명시적 입력을 제공해야 한다. 계정 탈퇴는 이 CLI에 노출하지 않았다.

## JSON과 검증 상태

기본 출력은 읽을 수 있는 JSON이다. stdout에 본인 데이터가 나타날 수 있으므로 공개 로그/채팅에 그대로 붙이지 않는다. POSIX의 `--output`은 새 파일만 원자적으로 만들며 0600을 적용한다. **Windows의 보호된 JSON 파일 내보내기는 아직 미지원**으로 명시적으로 거절한다. PowerShell 리디렉션의 ACL을 검증했다고 주장하지 않는다.

`--output`은 **API 요청 전에** 운영체제 지원·기존 파일 존재·부모 폴더 쓰기·원자적 파일 생성 가능 여부를 검사한다. Windows나 사용 불가능한 경로는 `no API request was sent`와 종료 코드 1로 거절한다. 서버 응답을 받은 뒤 경쟁 파일 생성·디스크 오류·보관소 정리 등 로컬 처리만 실패하면 종료 코드 **3**과 `API response received ... Do not resubmit a write; read the server state first`를 출력한다. 이 경우 저장 요청을 재전송하지 말고 `portfolio`/해당 조회 명령으로 서버 상태를 먼저 확인한다. 선택한 파일 출력이 실패했다고 개인 응답을 stdout에 대신 공개하지 않는다. 응답 자체를 읽을 수 없는 경우는 결과 미확인으로 표시하며 역시 자동 재요청하지 않는다.

이 변경은 건일의 Windows 모의 서버 재현(서버 저장 성공 후 뒤늦은 `--output` 거절)에 따른 수정이다. Mac의 로컬 회귀 통과는 Windows 실기기 재확인이나 AWS 저장 검증을 대체하지 않는다.

`FUNCTIONAL_PARITY.csv`는 요청된 24개 항목의 대응 초안이다. 모든 AWS 검증 칸은 아직 `NOT_VERIFIED`다. 기존 앱/API의 기능을 분리해 연결하며 최신 RAG 문맥 패치를 자동 적용하거나 GPU 호출·Qwen 품질을 검증했다고 표시하지 않는다. 미러는 별도 승인된 읽기 권한만 가지며 PC 개발 CLI의 쓰기 권한을 상속하지 않는다.

```powershell
python -m pytest -q tests/test_poppy_cloud.py tests/test_poppy_credentials.py tests/test_poppy_browser_login.py
```

검증 순서: 실제 PC 로그인 → 본인 확인 → 제품/루틴 읽기 → 제품 추가 → 서버 질문/답변 → 명시적 저장 → 재접속/재조회 → 시험 제품 제거 → 로그아웃 → 이전 세션 거절. 두 합성 시험 계정의 격리, 만료/재인증, 중복·오래된 revision·응답 유실을 별도로 확인한다. 원문 증빙은 인증 헤더·코드·토큰·개인 식별값을 제거한 합성 데이터만 공유한다.
