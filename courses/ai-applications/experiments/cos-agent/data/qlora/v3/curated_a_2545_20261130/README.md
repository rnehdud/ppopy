# Curated-A SOLUTION/HOLD QLoRA 데이터셋 (2,545턴)

## 구성 요약
`data/qlora/v3/current_contract_6200_20261130` 풀에서 QLoRA 학습 품질(자연스러운 대화체·길이 균형·과적합 방지)을 해치는 메타 문체(`add4k-b`)와 `val_internal` 편중(`s2-shared`)을 제외하고 선별·보정한 **2,545턴** 학습셋입니다.

| 서브셋 | 건수 | 비고 |
| --- | ---: | --- |
| `existing_1800` | 1,800 | 기존 1,799건 사람 승인 + `syn-sol-0742` Cross-Model PASS |
| `solution_400` | 400 | 3개 변형(240행)의 섹션 역전·영문 `unknown` 노출·인과 비약 일괄 복구 |
| `add4k-a` (`cap=5`) | 345 | 비메타 `add4k-a` 가족당 최대 5행 선별 + 인용·시제·관형격·괄호 결함 보정 |
| **합계** | **2,545** | **`train` 2,271 / `val_internal` 274**, `solution` 2,035 / `hold` 510 |

- **HOLD 비율**: 20.04% · **Hard Negative 비율**: 46.95% · **영어 문헌 포함 SOLUTION**: 36.12%
- **청크 커버리지**: 124 / 151 · **고유 가족**: 353개 (`val_internal` 26가족 = 7.37%)

## Kaggle QLoRA 학습 시 사용할 파일
- `data_only/train.jsonl` (`2,271`턴)
- `data_only/val.jsonl` (`274`턴)
- `data_only/dataset_info.json` (SHA-256 및 검수 상태)

## 재현 및 공식 검증 명령
```powershell
uv run --locked python scripts/build_curated_a_2545.py
uv run --locked python scripts/validate_qlora_dataset.py --profile rag-free --stage1 --enforce-ratios --input data/qlora/v3/curated_a_2545_20261130/qlora_solution_hold_2545.jsonl --report data/qlora/v3/curated_a_2545_20261130/validation/stage1_enforce_ratios.json
```
