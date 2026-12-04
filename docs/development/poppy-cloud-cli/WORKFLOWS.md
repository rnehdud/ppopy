# PC 사용자 API 작업 순서

2026-12-03 01:30 건일의 요청 기준이다. Pi 서비스와 독립적으로 PC에서 실행한다. **실제 AWS 전체 흐름은 아직 NOT_VERIFIED**다. 신규 인증 경로는 auth52로 배포했고 활성 프로필과 정확한 명령은 [AUTH52.md](AUTH52.md)에 있다. 범용 기본 OFF 프로필 대신 해당 프로필을 명시한다.

계약 대조 기준은 AWS에서 확인했던 auth51 sealed archive SHA-256 `6ec6a863f8edd2af3d16f8faa30bc2a61008f3e8b7fbce57629e744c2404f0a5`다. 실제 배포 기준이 바뀌면 다시 대조한다.

## 가입·로그인·본인 확인

```powershell
python -m pip install -r requirements-cloud-cli.txt
$PoppyApi = "https://담당자가-검증한-API-호스트"
python -m tools.poppy_cloud --url $PoppyApi login --profile .\배포담당자가-전달한-활성프로필.json
python -m tools.poppy_cloud --url $PoppyApi whoami
python -m tools.poppy_cloud --url $PoppyApi session
```

`login`은 Google 신규 가입과 기존 계정 로그인을 같은 서버 흐름으로 처리한다. 서버가 Google identity를 확인한 뒤 기존 계정을 찾거나 새 계정을 만들고 세션을 연결한다. 별도의 이메일/비밀번호 가입 명령, Apple/Kakao PC 로그인은 제공하지 않는다. 앱과 같은 Google 계정을 선택해야 같은 저장 데이터를 읽는다. 다른 provider의 같은 이메일을 자동으로 같은 계정이라고 가정하지 않는다. 고지·연령·Google 동의는 사용자가 직접 선택한다.

세션 영수증의 `expires_at`이 실제 만료 기준이다. 대조한 auth51 코드는 보호 세션 생성 당시 정책의 56일을 사용하며 로그인 토큰 회전은 그 만료를 연장하지 않는다. 이는 코드 대조 결과이며 실제 발급 영수증은 미검증이다. CLI에 refresh token이나 자동 갱신 API는 없다. 만료 시 `login`으로 다시 인증한다.

## 제품 추가·수정·삭제

```powershell
python -m tools.poppy_cloud --url $PoppyApi portfolio
python -m tools.poppy_cloud --url $PoppyApi api search-catalog --json .\search.json
python -m tools.poppy_cloud --url $PoppyApi save-portfolio --json .\portfolio-save.json
python -m tools.poppy_cloud --url $PoppyApi portfolio
```

`search.json`:

```json
{"version":"1.0.0-public-catalog-search-20261021","query":"사용자가 고른 제품명","include_ingredients":true}
```

`portfolio-save.json`은 정확히 `{"expected_revision": 현재조회revision, "portfolio": 사용자가수정한portfolio}` 구조다. 예시 표기의 단어를 실제 서버 값으로 바꿔야 한다. 전체 portfolio를 읽고 필요한 항목만 변경한다. 명령은 전체 교체 PUT이므로 다른 제품·주간 일정·아침 물세안 설정을 빠뜨리지 않는다. 제품을 삭제하면 `products`뿐 아니라 `periods.am`/`periods.pm`과 해당 제품의 `weekly_plans` 참조도 함께 제거한다. 과거 문진/이력 삭제로 해석하지 않는다. 검색 응답의 제품 ID·근거·출처를 실제 앱 계약에 맞춰 사용하며 검증 표시를 만들어 넣지 않는다.

409 `revision_conflict`이면 다시 읽고 변경 내용을 비교한다. CLI가 최신 revision으로 덮어쓰거나 PUT을 재시도하지 않는다. 서버 저장 응답 후 로컬 출력 오류의 종료 코드 3은 저장 실패가 아니다. 재저장보다 조회를 먼저 한다.

## 문진 시작·조회·응답

```powershell
python -m tools.poppy_cloud --url $PoppyApi draft
python -m tools.poppy_cloud --url $PoppyApi intake --json .\start.json
python -m tools.poppy_cloud --url $PoppyApi active
python -m tools.poppy_cloud --url $PoppyApi resume "sha256:서버에서받은64자리값"
python -m tools.poppy_cloud --url $PoppyApi intake --json .\answer.json
```

`start.json`의 `command`는 앱이 사용하는 `start_afa`이고 필수 필드는 `request_id`, `portfolio_revision`, `portfolio_hash`, `catalog_hash`, `edits`, `context`, `confirmed`다. `draft.portfolio_revision`은 그대로, `draft.portfolio_fingerprint`는 `portfolio_hash`로, `draft.catalog_sha256`은 `catalog_hash`로 전달한다. 나머지는 현재 앱 계약으로 구성하고, 사용자가 표시된 입력을 확인한 경우에만 `confirmed=true`로 보낸다. 선택한 계획 날짜가 있다면 `planning_date`도 전달할 수 있다. context·사용 경험은 임의로 채우지 않는다. `intake`가 `version=poppy-kb-member-v1`을 추가한다.

`answer.json`:

```json
{
  "command": "answer",
  "operation_ref": "sha256:서버에서받은64자리값",
  "step": 0,
  "path": "현재질문의path",
  "value": "현재질문의options중사용자가선택한값"
}
```

`step`은 예시 0을 그대로 쓰지 말고 직전 서버 응답의 값을 사용한다. 질문은 `display.questions`, 이전 답변의 수정 가능 항목은 `answer_controls`다. 모름·거절·건너뛰기도 서버가 그 질문에 내준 options 안에서만 선택한다. path/제품/회차 범위를 임의로 합치지 않는다.

## 이전 답변 정정·재개

```powershell
python -m tools.poppy_cloud --url $PoppyApi resume "sha256:서버에서받은64자리값"
python -m tools.poppy_cloud --url $PoppyApi correct-answer --json .\correction.json
```

`correction.json`은 `answer.json`에서 `command`를 제외한 네 필드(`operation_ref`, `step`, `path`, `value`)만 넣는다. `correct-answer`는 현재 서버 회차를 다시 읽고, 같은 회차·step의 `ready` 상태와 `answer_controls`의 정확한 path/options를 확인한 다음 **기존 `answer` API**로 한 번 보낸다. 완료·취소·접수 중 상태, 오래된 step, 수정할 수 없는 답변이면 쓰기 요청 없이 거절한다. 조회와 쓰기 사이에 상태가 변하면 서버의 409를 그대로 반환하며 재시도하지 않는다. 완료된 이력을 수정하는 명령은 아니다.

이전 대응표의 `change_intent/recover_selection = 답변 정정` 설명을 정정한다. `change_intent`는 특정 pair 사용 시간 편집이고 `recover_selection`은 접수 중 선택 복구다. 일반 답변 정정에 사용하지 않는다. 안전 질문 수정은 앱에 `action_controls.can_revise`가 있을 때 기존 `safety_answer` 계약을 사용한다.

`resume`는 최신 회차를 읽기만 한다. `start_unconfirmed`, `selection_pending`, `save_pending`을 성공이나 재전송 허가로 바꾸지 않는다. `recover_start`/`recover_selection`은 앱과 같은 상태별 명시적 복구용이며 `intake --json`으로만 요청한다. 이미 끝난 회차는 저장 이력을 읽거나 새 draft로 새 점검을 시작한다.

## 명시적 저장·이력·재접속 후 재조회

```powershell
python -m tools.poppy_cloud --url $PoppyApi intake --json .\finish.json
python -m tools.poppy_cloud --url $PoppyApi history
python -m tools.poppy_cloud --url $PoppyApi summaries
python -m tools.poppy_cloud --url $PoppyApi show "sha256:서버에서받은64자리값"
```

`finish.json`은 `{"command":"finish","operation_ref":"sha256:실제값","step": 실제최신step}` 구조다. 사용자가 결과를 확인한 뒤 제출한다. 현재 질문이 남아 있거나 점검이 바뀌면 서버가 거절할 수 있다. `completed`와 저장 결과를 확인하고, 별도 CLI 프로세스의 `show`로 원래 operation_ref를 다시 조회한다. 기록 시각은 서버 응답의 원래 필드·시간대를 보존하며 CLI 실행 시각으로 대체하지 않는다. `history`/`summaries`는 첫 페이지다. 후속 페이지는 응답 커서를 그대로 `read --json`의 `before`로 전달한다.

SLM 일일 참고 출력의 `saved=false`와 저장된 점검 결과는 다르다. `save_slm_result`에는 기존 서버가 검증할 서명이 필요하며, CLI가 서명·모델 결과·승인을 만들어 넣지 않는다.

## 로그아웃·격리 검증과 미지원 항목

`logout`은 기존 사용자 세션 DELETE의 `revoked=true`를 확인한 뒤 OS 보관소를 지운다. 자동화 검증에서는 토큰을 로그에 남기지 않는 별도 메모리에 잠시 보존해 로그아웃 후 같은 토큰의 조회가 거절되는지 확인해야 한다. **보관소가 비어 CLI가 실행을 거절한 것만으로 서버 세션 폐기가 검증된 것은 아니다.** 다른 시험 계정으로 기존 operation_ref 접근이 거절되는 것도 별도 확인한다.

현재 미지원/미검증:

- Windows 보호 JSON 파일 `--output`: 미지원. 기본 JSON stdout은 지원하며 Windows 파일 ACL 검증 완료를 주장하지 않는다.
- Apple/Kakao/이메일 PC 로그인, 자동 refresh, 계정 탈퇴: CLI 미지원.
- 완료된 이력의 임의 수정·다른 계정 지정·DB 직접 조회/복호화: 제공하지 않는다.
- 실제 AWS 신규 가입·로그인·저장/재조회·서버 로그아웃 거절·두 계정 격리: 미검증.
- Windows OS 보관소 실기기와 Pi: 별도 검증. Pi 설치를 PC CLI의 선행 조건으로 삼지 않는다.

실제 배포 검증 후 API 주소·활성 프로필·해당 커밋의 실행 명령을 함께 전달한다. 합성 시험 결과를 실제 AWS 증빙으로 표시하지 않는다.
