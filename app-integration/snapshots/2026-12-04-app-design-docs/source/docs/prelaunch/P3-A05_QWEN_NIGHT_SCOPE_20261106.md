# 로컬 Qwen 제한 학습 실행 범위

사용자의 `Codex_Qwen_Night_Goal_Instructions.md`와 후속 야간 진행 요청에 따라 실제 로컬 학습을 수행한다. 운영·iPhone·원본 KB·Sheets·AFA는 대상이 아니다.

지시서는 실행 가능하다. 다음을 구체화했다.

- 기존 Qwen 서버를 종료한 뒤 한 번에 모델 작업 하나만 실행한다. 영속 예산 파일과 프로세스 잠금을 사용한다. 과거 기준선 12건은 보존한다.
- 60/20/20 사건 수를 채우려고 같은 사건의 문장 변형을 독립 사건으로 세지 않는다. 현재 앱 정책의 16개 질문 의미 묶음을 10/3/3으로 먼저 나누고, 각 묶음 안에 긍정·반례·모름·거절·정정·부위 한정·조회·부분 안내·보류를 만든다. 90/27/27행이며, **독립 사건 144개 또는 환자 표본이 아니다.** 같은 KB/제품/행동 템플릿은 공유된다. 범용 성능 주장을 하지 않는다.
- holdout은 동결 후 무결성·토큰 길이·목표 마스크 점검에만 읽는다. 모델/프롬프트/어댑터 선택은 validation으로만 한다.
- MLX-LM 0.32.2의 실제 `ChatDataset`/`default_loss`를 읽었다. 전체 chat template은 학습 assistant 앞에 빈 think 구간을 삽입한다. 추론에 쓰는 동일 template prefix 뒤에 JSON 목표와 EOS를 붙이는 명시적 assistant-only 마스크를 사용한다. batch 1은 패딩 없이 처리하므로 패딩 0 토큰이 loss에 들어가지 않는다. 목표·경계 디코딩을 증거로 남긴다.
- 제약 디코딩은 도입하지 않는다. 같은 greedy sampling·256 출력 토큰·후처리 검증을 base/adapter 모두에 적용한다. 후보 참조 검사 통과와 해석/행동 성공은 별도다.
- 기존 스왑 할당량 자체를 이번 학습의 새 스왑으로 보지 않는다. OS 여유 비율과 연속 구간 swapout 증가를 기록하고, 심각한 압박 또는 지속 paging에서 중단한다. 단일 GPU 연산을 즉시 선점한다고 주장하지 않는다.
- 첫 업데이트 자체를 finite forward/backward/실제 weight update 검사에 포함한다. smoke도 총 업데이트에 포함한다. 첫 후보 최대64회, 두 번째 후보는 validation 근거가 있을 때만 실행한다.
- 최종 paired+앱 검증에 생성60회를 보존한다. 학습/생성 시도도 카운터에 선반영하고 optimizer ACK를 별도로 남긴다.

참고 저장소 [koculture-slm-finetuning](https://github.com/DdingDDing0103/koculture-slm-finetuning)은 데이터 길이 조사·chat 형식·동일 입력 전후 비교·실제 출력 감사를 참고했다. 해당 README의 자동 loss masking 주장은 우리 환경의 증거로 사용하지 않았다. 신조어 데이터·가중치·T4 설정은 가져오지 않았다. [MLX-LM LoRA](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/LORA.md)는 API 경로 참고이며 실제 설치 코드와 실행 배치가 기준이다.

실행 상태·누적 상한: `docs/launch_evidence/ledger/P3-A05-qwen-lora-experiment-20261106/budget.json`. 지시서의 8시간/3시간/256업데이트/300생성/2설정/4checkpoint/4GiB/여유15GiB/MLX14GiB를 늘리지 않는다. 기본 서비스의 생성32회 상한은 유지한다.
