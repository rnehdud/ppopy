# KB 코드 정책 공개 연결 — 고정 실행 검토본

2026-11-10 · **준비·격리 검증 완료, 업로드·실행 미시작**

사용자 확정대로 Qwen은 Mac의 개발·검증에만 사용한다. 출시 앱은 검증된 KB와 선택형 질문 정책을 기존 회원 서버에서 실행한다. 이번 작업은 그 서버 경로와 보호 저장을 연결하는 한 번의 등록이다.

- plan SHA256: `d4dff717d25b542b39dcdc4b47870aca785f7aa6b76e89f731e2592aa71d1643`
- ZIP SHA256: `944caf89960d49f26a0f61b4fdcab200969e92ba86efe16b3da0bcd9343683b5`
- 고정 실행본: operation.zip (`../../build/ppopy_kb_code_policy_operation_20261110/operation.zip`, 원본 작업 경로 참조), 46,765,111 bytes
- 고정 계획 (`../launch_evidence/ledger/P3-A05-kb-code-policy-rollout-preparation-20261110/plan.json`, 원본 작업 경로 참조) · 검증 보고서 (`../launch_evidence/ledger/P3-A05-kb-code-policy-rollout-preparation-20261110/REPORT.md`, 원본 작업 경로 참조)

## 실제 변경 범위

대상은 서울 계정000000000000의 기존 primary DB·기존 `skinanalysis-public-poppy-auth`와 API `example-api`다.

1. 기존 skinadmin과 `miray_public_loop_completion_owner`를 사용한다. 거래 안에서 해당 소유자에 대한 SET 멤버십1·service CREATE1을 잠시 부여한다. KB 저장 완료·예약 검사·검토 취소·동의 종료 정산 함수4개, 기존3표의 SELECT12열, 기존 호출자4개의 지정 함수 EXECUTE를 등록한다. 임시 SET/CREATE 회수, 기존 함수·schema ACL 보존, 새 함수 본문/소유자/ACL 대조를 통과한 뒤 **COMMIT 최대1회**다. 독립 READ ONLY 거래에서 다시 대조하고 롤백한다. DDL31문장만 실행하며 새 함수의 업무 실행은0이다.
2. 기존 Lambda 코드1·환경/handler1을 갱신하고 **auth6**을 발행한다. 비동기 재시도0을 설정하고 같은 API만의 auth6 invoke 권한1을 등록한다. 역할·secret·identity IAM 정책은 새로 만들지 않는다.
3. 새 버전의 익명 로그인 확인·KB read/intake **직접 호출3회가 모두 정확한401**일 때만 기존 API에 KB POST 경로2개를 추가하고 integration을 auth5→auth6으로 전환한다. 기존26경로와 auth5는 보존한다. 전환 뒤 같은 익명HTTP3회로 인증 거부를 확인한다.

공개 로그인·기존 서비스는 기존 ON 범위를 유지하고 연구·유료 구독은 OFF다. 원본 KB 카드의 active/production_enabled 값은 변경하지 않는다. 작업 트리의 개발용 KB 플래그는false 그대로이며, 고정 후보 아카이브의 KB capability 하나만true로 선택했다. 공개 runtime/GO는 별도 명시 승인에 묶어 실행 시 조립한다. 모델·모델 파일·신규 추론 서버는0이다.

## 한도와 실패 처리

- 전체 제어SDK≤180, 20분, cloud 변경 ACK≤8, schema COMMIT≤1, 직접검증3·HTTP3.
- SDK 자동재시도·단일 작업 재실행·자동 클라우드 원복은0. 확정 HTTP400 DatabaseResumingException에만 거래 생성 전 Begin≤6/20초 대기≤5를 각 거래에 허용한다. Lambda 준비 상태는 최대15회·2초 간격으로 조회하고 API 경로 생성 간격은1초다.
- 확정 SQL 실패는 이번 소유 거래만 롤백하고 종료한다. COMMIT·SDK·직접 호출 본문의 응답이 불명이면 후속 호출을 멈춘다. 부분 성공은 영수증에 남기고 보존한다. 재시도나 원복이 필요하면 현재 상태를 먼저 대조한다.
- 초기 계정·auth5/$LATEST 코드/Revision·환경·기존26경로·다음 버전6·기존 stage AutoDeploy·DB/소유자/함수 부재/권한을 다시 대조한다. 다르면 쓰기 전에 중단한다. 이미 시작한 plan은 exclusive marker로 재실행을 막는다.
- CloudShell 임시 경로에 고정ZIP1회를 업로드해 해시와 SDK0 검증 후 실행한다. 전송 실패 시 자동 재전송하지 않는다. 원래 CloudShell 파일은 보존한다.

실제 회원 로그인/탈퇴·회원 행 조회/파기·provider 요청·worker 호출·예약·백업·기기·App Store 변경은 없다. 기존 서버/DB 사용량 비용은 발생할 수 있지만 새로운 정액 자원·유료 모델 사용은 추가하지 않는다. 아이폰 조작은 필요 없다.

## 검증과 다음 단계

보고서 (`../launch_evidence/ledger/P3-A05-kb-code-policy-rollout-preparation-20261110/REPORT.md`, 원본 작업 경로 참조)에 실제 실행 명령·검사와 한계를 분리했다. 격리 PG17의 비관리자 역할로 SQL 전체, COMMIT 후 별도 재조회, SQL 실패 롤백, COMMIT 응답 유실 중단을 실행했다. AWS 요청은 로컬 대역으로 순서·부분 ACK·단일 실행·실패 중단을 검사했고 공식 SDK 입력모델과 대조했다. 완성 ZIP은 새 프로세스에서 SDK0 검증했고, 합성 승인으로 조립한 소스의 인증 거부도 네트워크 없이 실행했다. 실제 AWS 적용 성공으로 집계하지 않는다.

브라우저 도구의 **“Creates or materially expands security-sensitive access”**는 새 DB 함수/열 접근 및 API 호출 접근에 실행 시 직접 확인을 요구한다. 파일 업로드도 같은 고정 범위로 함께 확인한다. 이번 승인에는 최종 앱 설치·회원 실동작·스토어 업로드/심사 제출은 포함하지 않는다. 서버 성공 영수증 확인 뒤 그 결과에 맞는 기존 앱 후보를 준비하고 실기기와 최종 고지·스토어 자료를 대조한다.
