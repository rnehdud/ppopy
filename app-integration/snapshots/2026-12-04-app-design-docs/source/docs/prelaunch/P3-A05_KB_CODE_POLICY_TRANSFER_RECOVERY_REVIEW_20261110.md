# KB 고정 실행본 전송 보완 · 2026-11-10

**원래 plan d4dff717 / 실행 ZIP 944caf89는 변경하지 않는다.** 최초 업로드는 CloudShell 홈에 다른 `operation.zip`이 있어 거부됐으며, 기존 파일은 덮어쓰지 않았다. 운영 실행은 SDK0·COMMIT0·cloud 변경0이다. 홈 여유가1,146,880 bytes로 원래46.8MB ZIP은 새 이름으로도 들어가지 않는다. 기존 자료 삭제·이동을 하지 않는다.

## 이번에 확인할 전송 한 작업

- transfer review SHA256: `929f98d2915e79bce15e86400eeeedcbd8cb7c038f6363367a28b280b746c733`
- transfer ZIP SHA256: `bb7a5be384c7d0510f0cfcdeca33b23c3073d2ac811e1d3074c5fc04029e492d`
- 전송 파일 (`../../build/ppopy_kb_transfer_recovery_20261110/ppopy-kb-transfer-bb7a5be3.zip`, 원본 작업 경로 참조), 408,168 bytes
- 전송 명세 (`../launch_evidence/ledger/P3-A05-kb-code-policy-transfer-recovery-20261110/transfer-review.json`, 원본 작업 경로 참조)

고유 파일명으로 CloudShell 홈에408KB 전송ZIP을1회 업로드한다. 기존 파일을 덮어쓰지 않으며, 이름 충돌·공간 부족·전송 실패에는 자동 재전송하지 않는다. 해시 확인 뒤 새 임시 디렉터리로 복사·추출하고, 이번 전송 확인을 읽은 뒤 기존 auth5의 **GetFunction1회·AWS 제공 HTTPS 원본 다운로드1회**만 사용한다. 다운로드 URL·코드 원문·자격증명은 로그에 출력하지 않는다. HTTPS 인증서 검증, redirect 거부, 크기·auth5 SHA 일치를 확인한다.

작은 차분과 그 원본을 조립하면 **기존 승인 ZIP944caf89960d49f26a0f61b4fdcab200969e92ba86efe16b3da0bcd9343683b5와 모든 바이트가 같아야 한다.** 후보·원래 실행ZIP SHA·원래 plan SHA를 모두 확인하고, 기존 실행본의 SDK0 검증까지 통과해야 한다. 다른 원본이나 불완전 전송으로 계속하지 않는다.

전송 보완은 SDK≤1·source HTTP≤1·cloud 변경0·재시도0이다. 이 단계만으로는 원래 배포를 실행하지 않는다. 복원 성공 영수증 확인 뒤, 보존한 [원래 실행 승인 범위](P3-A05_KB_CODE_POLICY_ROLLOUT_REVIEW_20261110.md)를 그대로1회 실행한다. **합계 SDK≤181, HTTP≤4(원본1+익명검사3), 직접검사3·COMMIT≤1·cloud변경≤8**이다. 기존 실행 제어기·SQL·DB/계정·함수4/SELECT12·auth6/API2경로·모델0·연구OFF 범위는 같다. 전송 준비 최대5분·기존 실행 최대20분, 자동 재실행/원복0·불명 응답 뒤 중단이다.

## 실제 검증

7검사 (`../launch_evidence/ledger/P3-A05-kb-code-policy-transfer-recovery-20261110/tests.log`, 원본 작업 경로 참조)를 통과했다. 실제 원래ZIP을 바이트 단위로 복원·대조했고, base/차분/뼈대 변조 차단·승인 누락 시SDK0·서버metadata 불일치 시source HTTP0·복원 성공 뒤 배포 실행0을 검사했다. 설치된 공식 SDK를 대역으로 사용한 로컬 검증이며 실제 새 AWS 조회는0이다. 고정 전송ZIP SDK0 (`../launch_evidence/ledger/P3-A05-kb-code-policy-transfer-recovery-20261110/sdk0.log`, 원본 작업 경로 참조)도 통과했다.

CloudShell은 홈으로 업로드한 뒤 이동하는 방식이라는 [AWS 공식 안내](https://docs.aws.amazon.com/cloudshell/latest/userguide/getting-started.html)를 확인했다. 파일명·홈 공간을 먼저 확인하지 못한 준비 오류를 바로잡는 후속이며, 첫 실행 결과를 숨기거나 기존 파일을 지우지 않는다. 아이폰·회원·제공자 조작은 없다.

원래 승인의 자동 재전송0 조건 때문에 이 새 전송1회와 원본 읽기1회만 확인한다. 원래 새 DB/API 접근 실행 승인은 보존하며 다시 요구하지 않는다.
