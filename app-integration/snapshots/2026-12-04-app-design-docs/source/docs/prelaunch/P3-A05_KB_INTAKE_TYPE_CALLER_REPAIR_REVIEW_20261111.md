# 공개 KB 점검 시작·저장 호출 수정 검토본 — 미실행

- 고정 plan **e882f04324e28d989bdcbfe8f6a018fa13848937c6b12669f0cadb49d3fc1510**
- 고정 ZIP **f28241ec0a703d64cf89c5973f826174d5a137424937d763aa234d8157f1ef29**, 167289B
- 대상: 서울 계정000000000000, 기존 skinanalysis-public-poppy-auth / API example-api / DB skinanalysis
- 실제 원인·검사·남은 항목 (`../launch_evidence/ledger/P3-A05-kb-intake-repair-preparation-20261111/REPORT.md`, 원본 작업 경로 참조)

## 변경

회원 점검의 revision을 DB 함수의 integer로 명시 변환하는 코드1곳을 반영한다. 현재 공개 역할에 기존 완료·취소·history 종료 함수3의 EXECUTE만 추가한다. 빈 owner 멤버십을 확인한 뒤 임시 SET1을 사용하고 회수한다. 함수 본문·OID·소유자·기존 ACL·기존 역할/키·표 권한은 보존한다. DB COMMIT≤1, 성공 뒤 독립 읽기와 롤백으로 확인한다.

기존 auth 코드·환경 각1, auth8 발행·비동기 재시도0·같은 API의 호출 권한1을 등록한다. 익명 직접3회가 모두 정상 인증거부이면 기존 integration만 auth8으로 전환하고 익명 HTTP3회로 확인한다. 원 auth7·API28경로·예약·카탈로그·연구OFF는 유지한다. 실제 회원 점검/탈퇴·provider·모델·검색 호출은0이다.

고정 ZIP을 업로드하고 필요할 때 기존 auth7 원본을 AWS HTTPS로 최대1회 읽어 정확한 source SHA를 대조한다. SDK≤80·20분·cloud변경≤6·DB COMMIT≤1·SDK 자동재시도/재실행/cloud 원복0. 응답 불명 뒤 후속SDK0, 확정 패치 SQL 실패만 자기 거래를 롤백한 뒤 종료한다. 부분 변경은 보존한다.

성공 영수증 확인 뒤 앱의 같은 접수 상태를 조회하고 기존 점검을 이어서 검증한다. 새 로그인·탈퇴는 필요하지 않다. 필요한 최종 짝앱/서명본은 실제 영수증으로 준비하며, 이번 작업의 스토어 업로드·심사 제출은0이다.

새 EXECUTE 접근과 새 auth8 호출 권한·고정 ZIP 업로드에는 브라우저 도구의 실행 시 직접 확인 규칙이 적용된다. 이전 auth7 승인은 종료된 다른 작업이므로 재사용하지 않는다.
