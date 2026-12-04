> **실행 결과:** 본인 고정 승인 후 auth9 SDK33/변경6·직접3/HTTP3·DB0 성공, 새 앱 설치/실행 확인. 실제 원장 (`../launch_evidence/ledger/P3-A05-kb-latency-actual-20261111/REPORT.md`, 원본 작업 경로 참조). 아래는 승인 당시의 고정 실행 범위이며 재실행 승인이 아니다.

# 공개 KB 중복 읽기 개선 — 실행 전 고정 검토

- plan **9a0b288c69016fb56decbd2a558fabd0ed742de6997f208491c5a9f3fb1441a8**
- 실행 ZIP **ffa946e6aa31f09fd7ff4a22d47ed6cdabf41546e6c8e3697fd0156c3348c251**, **246226B**
- 대상: 서울 계정000000000000, 기존 `skinanalysis-public-poppy-auth` / API `example-api` / integration `lzk5gwn`
- 실행본: `build/ppopy_kb_latency_fixed_20261111/operation.zip`
- [정보 배치·측정·캐시 경계](P3-A05_APP_DATA_PLACEMENT_AND_LATENCY_20261111.md)
- 로컬 검사 원장 (`../launch_evidence/ledger/P3-A05-kb-latency-local-20261111/REPORT.md`, 원본 작업 경로 참조)

## 실행할 변경

현재 auth8 소스의 정확한 SHA와 현재 설정·같은28경로·같은 API 연결을 대조한다. 고정 ZIP을 CloudShell 임시 경로에 업로드하고, 필요하면 현재 auth8 소스를 SDK1·AWS HTTPS1회만 읽어 해시를 확인한다. 기존 CloudShell 자료는 삭제/이동하지 않는다.

기존 Lambda의 코드·환경을 각1회 바꾸고 auth9를 발행한다. 비동기 재시도0과 같은 API만의 버전별 invoke statement를 등록한다. 익명 직접 검사3회가 모두 정상401일 때만 기존 integration을 auth9로 전환하고 익명 HTTP3회로 확인한다. auth8와 기존 버전·API28경로·DB·IAM 역할·자격증명·예약·고지·KB·카탈로그·보관기한은 보존한다. API 호출 주체/권한 범위/공개 경로는 확대하지 않는다.

후보는 초안+진행 목록 조회를 합치는 overview 명령과 거래 내 중복 재조회 제거를 포함한다. 초안 필드 편집은 앱 메모리에서 표시하고 시작 때 서버가 재검증한다. 새 서버 실제 영수증을 대조한 뒤에만 새 native binding과 overview 선택 앱을 준비한다. 새 앱 설치·실기기 경과시간/원 접수 이어보기·저장 재열람 확인은 성공 이후 단계이며 아직 완료로 기록하지 않는다.

## 한도·실패 처리

- 제어SDK≤80(원본 다운로드 SDK1 포함)·20분·cloud변경≤6·직접 invoke3·익명HTTP3·원본다운로드HTTP≤1.
- DB/실제 회원 점검·탈퇴/provider/모델 호출·새 자격증명·DB 권한·자료 파기0, 연구OFF·Qwen로컬 유지.
- 자동 SDK 재시도/재실행/원복0. 응답 불명 뒤 모든 후속 호출 중단, 부분 변경 보존. 직접 검사 실패 시 API를 auth9로 전환하지 않는다. 이미 전환한 뒤 검증 실패에는 자동 되돌리기를 하지 않는다.
- 배포 당시 원본이 auth8과 다르거나 이미auth9가 있으면 변경 전 중단한다. 이 검토본은 고정 단일 실행만 대상으로 하며 기존 auth8 승인을 다시 사용하지 않는다.

## 실행 전 증거

현재 코드 Python56·프런트188검사 통과·TypeScript exit0. 실제 auth8의 원 HTTP/round/completion 코드로 만든 합성 접수를 새 코드에서 이어보기→답변→저장→재열람했다. 다른 최신 답변·portfolio 변경·만료된 진행 기록·계정 교체/취소 응답·알 수 없는 결과의 자동 재시도 거부를 확인했다. 실제 CodePolicyChoice와 모의 선택을 구분한 PG17 전체 HTTP 프로파일, 독립 패키지 import/cold 차단·공식 SDK 요청모델·고정 실행본 SDK0 검증을 완료했다.

이 숫자는 AWS 회원 실측 또는 iPhone의 초 단위 개선 증거가 아니다. 회원 실기기 재검증·최종 Store IPA/업로드는 남아 있다.

## 이 새 ZIP을 확인하는 이유

브라우저 도구의 `Computer/Browser Use Confirmation Policy`는 **“Upload files”**에 구체적 사전 승인 또는 전송 직전 확인을 요구한다. 기존 승인 대상f28241ec는 완료된 정수형/호출권한 수정본이며, 이 새로운 코드 ZIP의 전송 승인으로 기록하지 않는다. 이번 확인은 이 ZIP 업로드와 동일 대상의 코드 갱신 한 작업으로 묶는다. 새로운 보안 주체나 더 넓은 데이터 접근을 추가하는 작업이라고 과장하지 않는다.
