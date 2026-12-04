# 공개 루틴 지연 구조 개선 — auth12 실행 전 고정 검토

2026-11-12. 운영 적용은 아직 0회다. 연구 OFF·Qwen 로컬 전용·모델 추론 서버 없음.

- plan **728e0ec206a55dda6a880d351a28627dec992171cf47528374c210bbba7644eb**
- 업로드 ZIP **6249e3bc4d8376b61e64ee681086241136086cdb5869e554189cf06eb3d1c8c5**, **228,492B**
- 로컬 실행본: `build/kb-flow-structural-20261112/rollout-fixed/operation.zip`
- prior source: 실제 auth11 영수증에 정확히 일치하는 `7cffc523…`.
- 새 closed source: `79953287020b9b5603122a33c13d0409a22a78d3e83ff7893d45ccfeb2d54169`. 원 개발 후보79953287과 바이트가 같다. 기존 auth11 closed gate를 맞췄으며 결과 manifest는 `7e6f48f34b38b875e403cd6fa7b10d4d82ad6bc587f48c9bbfd3ca469741880c`다.

## 실행할 범위

서울 계정000000000000의 기존 인증 함수 skinanalysis-public-poppy-auth에서 현재 auth11/LATEST 코드·환경·정책·28경로·동일 API integration/stage를 읽어 대조한다. 현재 상태가 다르면 쓰기 전에 중단한다. 과거 실제 영수증으로 만든 baseline은 새 클라우드 조회라고 표시하지 않는다.

고정 ZIP을 CloudShell 임시 경로에 업로드한다. 필요하면 동일 auth11 원본을 SDK1+AWS HTTPS1회로 읽어 정확한 크기·SHA를 대조한다. 기존 CloudShell 자료를 삭제하거나 이동하지 않는다.

코드1·환경1·버전12 발행1·비동기재시도0 설정1·같은API invoke권한1·기존integration 전환1(직접변경≤6)을 진행한다. 신규auth12의 auth/session·kb/read·kb/intake 익명 직접3회가 모두 예상401일 때만 API를 전환한다. 전환 뒤 같은 익명HTTP3회를 확인한다. 직접 검사 실패 시 현재 auth11 API를 보존한다. 새 역할·자격증명·DB권한·일정·API경로·고지·회원자료 변경은 없다.

후속 앱은 실제 완료 영수증·정확한 서버 코드·동일 고지를 대조한 뒤에만 새 native binding을 만든다. 개발 앱에는 현재 요청한 조회/기기 연결 재사용과 기존에 준비한 단품 표시·사용자 근거 문구·반복 목적/성인 질문 제거가 포함된다. 사용자 Figma 작업은 별도이며 이번 앱으로 디자인 확정이나 스토어 제출을 하지 않는다. 성공 뒤 개발서명·빌드 검증과 설치1/실행1을 준비하고, 기기 확인은 첫 열기·재열기·점검 시작·답변·저장·재실행 재열람을 한 번에 묶는다. 기기 연결 요청은 설치 직전으로 미룬다.

## 한도와 오류 처리

{"DB_calls": 0, "HTTP_probes": 3, "automatic_replay": false, "automatic_rollback": false, "direct_probes": 3, "maximum_SDK_calls": 80, "maximum_changes": 6, "maximum_seconds": 1200, "member_calls": 0, "model_calls": 0, "new_credentials": 0, "provider_calls": 0, "source_download_HTTP_calls": 1, "source_download_SDK_calls": 1}

제어SDK≤80·20분·cloud변경≤6·직접3/익명HTTP3·sourceHTTPS≤1. 실행 도구의 실제 회원 점검·탈퇴·provider·모델·DB호출0. 자동 SDK 재시도/재실행/원복0, 응답 불명 뒤 모든 후속 SDK 중단·부분 변경 보존. 이미 전환된 뒤의 실패에는 자동 원복하지 않는다. 새 버전12가 이미 있으면 쓰기 전에 중단한다.

기기 확인의 실제 점검/답변/저장은 본인이 진행할 별도 단계이며 이 실행 도구의 회원0과 혼동하지 않는다.

## 증거

- 구조 후보 서버118/프런트66/Swift50 PASS·TS/iOS15 arm64 모듈 컴파일.
- 동일 합성PG17 paired12회: 첫진입35→32/시작268→210/답변157→102/저장147→126 RDS. 실제 iPhone 속도 개선량은 아직 미확인이다.
- 고정 배포·실패/응답불명 차단·sealed 익명실행·공식SDK 요청모델11검사 PASS.
- 실제 완료 영수증 없이는 앱을 준비하지 않는 projection6검사 PASS.
- 고정run.py 격리 `-I -B --base-source` SDK0/HTTP0 검증 완료.

구조 개선 기록 (`../launch_evidence/ledger/P3-A05-kb-structural-latency-local-20261112/REPORT.md`, 원본 작업 경로 참조)

## 실행 확인

기존 auth11의 승인은 그 당시 고정 ZIP에 사용됐다. 이번 ZIP 전송·새 auth12 호출 연결·공개 API 전환은 새 실행 범위다. 실제 적용 전에 이 고정본에 대한 승인을 남기며, 승인 전에는 실행 승인 파일을 만들지 않는다.
