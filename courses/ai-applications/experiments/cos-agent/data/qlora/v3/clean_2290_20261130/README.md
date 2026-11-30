# Clean 2,290-Turn QLoRA Dataset (`clean_2290_20261130`)

Kaggle `Qwen3-4B-Instruct-2507` QLoRA 학습 투입용 최종 정제 데이터셋입니다.

## 구성 요약
- **원천**: `data/qlora/v3/curated_a_2545_20261130/qlora_solution_hold_2545.jsonl` (2,545행)
- **제외**: `add4k-a` `solution` 이중 인용(`paired-citation`) 255행 전량 제외
- **최종 포함 (2,290행)**:
  - `existing_1800` (1,800행): 기존 사람 승인 1,799행(무수정 보존) + pH 미확인 문구 보정 및 Codex 재검수 PASS `syn-sol-0742` 1행
  - `solution_400_repaired` (400행): 단일 인용 정제본 (`syn-sol-1451..1455` 5행 Codex 재검수 PASS, 나머지 395행 Gemini PASS)
  - `add4k_a_hold` (90행): 인용 없는 HOLD 전용 턴 (Codex 1차 검수 90/90 PASS)
- **모드 비율**: `solution` 1,780행 (77.73%) / `hold` 510행 (22.27%, `--enforce-ratios` `[0.20, 0.25]` 충족)
- **검수·승인 상태**: 전체 2,290행 `critic_status="PASS"` 및 `human_review="approved"` (기존 승인 1,799행 + 신규 승인 491행)

## 파일 구조
- `qlora_solution_hold_2290.jsonl`: 전체 메타데이터 포함 정제본 (2,290행)
- `data_only/train.jsonl`: 학습용 분할 (`split == "train"`)
- `data_only/val.jsonl`: 내부 검증용 분할 (`split == "val_internal"`)
- `data_only/dataset_info.json`: 행 수, 비율, SHA-256 및 검수 집계 메타데이터
- `validation/stage1_enforce_ratios.json`: `validate_qlora_dataset.py --profile rag-free --stage1 --enforce-ratios` 공식 검증 리포트
