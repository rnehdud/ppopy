# KB 적용 범위 코드 전용 후속본

상태: **준비·로컬 검증 완료, 업로드·실행·승인 기록 없음**. 사용자가 응답하기 어려운 동안 질문하지 않고 준비했다. 이전에 완료된 auth6 고정 작업의 승인은 재사용하지 않는다.

| 고정 대상 | 값 |
|---|---|
| plan SHA256 | `bfc53d39bfb0678eb64720b8599bdda82e532a718a0c96563bd132243d6cae36` |
| ZIP SHA256 | `d2d1c0a095e8385e06b0b483c8e8ce4ad28810a673040020c623da26469e2a57` |
| ZIP 크기 | 170,510 bytes |
| 로컬 ZIP | `build/ppopy_kb_population_fixed_ready_20261110/operation.zip` |
| 닫힌 후보 SHA256 | `58c87fe63b38daf5a321ff70df497813efa73c87af78fccfeb96bfacbc50479b` |
| 기존 공개 source SHA256 | `9437166476a4bd33c2de338f0d9cbc6606eb3636889885a8e9435a5da854d562` |
| 대상 | 서울 계정000000000000 · 기존 auth6→auth7 · 기존 API `example-api` / integration `lzk5gwn` |

## 바뀌는 동작

성인 대상 KB를 적용하기 전에 이용자가 그 범위에 해당한다고 명시적으로 답하도록 한다. 만14세 가입 허용·제품 등록·루틴 일괄 확인을 성인 확인으로 해석하지 않는다. 생년월일·새 숫자 연령 기준은 추가하지 않는다. 미확인·건너뛰기·범위 밖은 점검 시작·횟수 차감 전에 중단하고 제품/루틴 기록 기능은 유지한다.

기존 완료 이력은 그대로 재열람하며 성인 확인을 소급 추가하지 않는다. 미완료 옛 점검에는 범위 확인이 필요하다고 알리고, 이용자가 직접 종료한 다음 새 점검을 시작한다. 답변/선택 청구를 더 만들거나 옛 상태를 자동 변환하지 않는다.

서버 변경은 runtime 6파일과 manifest/GO 연결뿐이다. 원본 KB, 카탈로그164건, 제품 속성·판단 기준·연구OFF·기존 DB 권한/자격증명과 28경로는 그대로다. Qwen은 계속 로컬 개발용이다.

새 고정 범위에 대한 실제 직접 승인 문장은 `user_message_sha256` 참조로도 기록할 수 있다. 원문/시각과 범위를 원장에 보존하며 도구 응답 ID를 꾸며내지 않는다. 일반 Goal 재개를 구체적 실행 승인으로 바꾸거나 같은 명시 승인을 코드 형식 때문에 다시 묻지 않는다. 이번에는 그러한 새 승인이 아직 없다.

## 제한된 실행 순서

1. 새 고정 승인과 파일 해시를 확인한다. 기존 CloudShell 임시 파일은 이번 실제 조회에서 모두 사라진 것으로 확인했다. 예전 파일이 있다고 가정하지 않는다.
2. 기존 auth6 자신의 `GetFunction` SDK≤1와 AWS HTTPS source 다운로드≤1로 원본을 읽는다. version/ARN/CodeSha256/ZIP byte hash/크기를 정확히 대조하고, 신규 6파일 차분만 적용해 후보를 바이트 단위로 복원한다. 서명 URL·원문 credential을 로그나 파일에 출력하지 않는다. redirect·source 재요청은 없다. 검증된 로컬 원본을 명시 제공한 경우 이 읽기는0이다.
3. 실제 계정·현재 source/env/revision, auth6 호출 정책·비동기 설정, 버전1~6, 기존 route ID 28개·integration·로그 stage를 다시 대조한다. 다르면 변경하지 않는다.
4. 기존 코드1·환경1을 갱신하고 auth7 발행1·비동기 재시도0 설정1·같은 API의 auth7 호출 권한1을 준비한다. auth6와 기존 호출 권한은 보존한다.
5. session·KB read·KB intake에 토큰 없는 직접 검사3회가 모두401로 끝난 뒤에만 기존 integration을 auth7로1회 전환한다. 이후 기존 auth6 보존·28경로와 토큰 없는 HTTP3회를 대조한다.

전체 SDK≤80(원본 읽기1 포함), 제어20분, cloud 변경≤6, 직접 invoke3·익명HTTP3·sourceHTTP≤1, DB/회원/provider/모델 호출0이다. 새 역할·identity IAM 정책·secret·자격증명·일정·worker·DB/schema 등록은0이다. SDK 재시도·자동 재실행·자동 원복0이며 불명 응답·내부 실패 뒤 후속 호출은0이다. 영수증·부분 변경·실행 마커는 보존한다.

## 검증과 앱 연결

실행 증거와 결과 (`../launch_evidence/ledger/P3-A05-kb-population-code-packet-20261110/REPORT.md`, 원본 작업 경로 참조). 소스·패킷24검사, 이전 이력2검사, 공개 Lambda 진입의 격리 회원 흐름1검사, 프런트와 projection 검사를 분리했다. 합성 승인/영수증은 테스트 안에서만 사용하며 실제 배포 증거로 쓰지 않는다.

실제 auth7 성공 영수증이 없으면 `tools.prepare_kb_population_app_candidate`는 새 앱을 staging하지 않는다. 성공 이후에도 서명·설치·실기기에서 로그인 복원과 세 제품 루틴 확인→질문→수정→저장→재열람을 검증해야 한다. 기존 auth6 개발 서명 앱은 이 후속 수정 전 산출물이다. 스토어 업로드·심사 제출은 이번 실행 범위에 없다.

## 실행 전 남은 제약

컴퓨터 사용 도구의 **Confirmation Required at Action time → “Creates or materially expands security-sensitive access”** 규칙은 새 auth7의 API invoke 권한에 적용된다. ZIP 업로드 역시 구체적 전송 범위가 필요한 도구 동작이다. 이번에는 추가 질문을 보내거나 새 승인이 있다고 기록하지 않고, 실제 쓰기 직전까지 준비했다. 기존 auth6 승인으로 새 실행을 허용하는 우회 경로는 없다.

별도로 Distribution 서명은 키체인 직접 인증이 남아 있고 App Store Connect는 실제 조회에서 로그인 화면으로 이동했다. 암호 입력·계약 동의·스토어 저장/업로드/제출은 하지 않았다.
