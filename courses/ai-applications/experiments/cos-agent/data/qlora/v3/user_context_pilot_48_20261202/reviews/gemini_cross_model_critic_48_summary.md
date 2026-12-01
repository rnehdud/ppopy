# `user_context_pilot_48_20261202` Cross-Model Critic 결과 요약

- **검수 대상**: `pilot_48.jsonl` / `critic_requests.jsonl` (48행, 커밋 `18dd351`)
- **검수 모델**: `gemini-cross-model-antigravity`
- **자동 게이트 (`HardSafetyGuardrail`)**: **48 / 48 PASS** (`flags=[]`, 영어 `unknown` 0건, `[H/K/W]` 금지 인용 0건, `product.*` 관찰 키 0건, `current_routine.entries` 48/48 채움)
- **의미·입력 정합성 Critic 집계**: **PASS 38 / FAIL 3 / REVIEW 7**
  - `ctx-pilot-0001~0024` (수정본 24턴): **24 PASS / 0 FAIL / 0 REVIEW** (이전 지적사항 100% 보정 확인)
  - `ctx-sim-0001~0024` (신규 API 캡처 24턴): **14 PASS / 3 FAIL / 7 REVIEW**

## FAIL 3건 · REVIEW 7건 내역
| 행 ID | 판정 | 핵심 사유 | 조치 권고 |
| --- | --- | --- | --- |
| `ctx-sim-0002`, `ctx-sim-0017` | **FAIL** | `user_context` 이력에는 불편=`예`(`exception`)인데 평탄화 `confirmed_observations["context.product_discomfort"]="ordinary"`로 입력 모순 + `rag=5`인데 `cites=[]` | Control Plane `flat_slot` 평탄화 수정 및 Qwen3 RAG 적용 후 재캡처 (현 상태 학습 제외) |
| `ctx-sim-0005` | **FAIL** | 제품 불편=`예`(`exception`) 보고가 있는데 원본 AFA가 `mode="solution"`으로 내려옴 + `cites=[]` | 불편 보고 시 모드/스코프 경계 정리 후 재캡처 (현 상태 학습 제외) |
| `ctx-sim-0001`, `0019`, `0021`, `0023` | **REVIEW** | CPU `HashFallback` 검색 불일치로 `solution`(`rag=5`)인데 `cites=[]` 과잉 회피 패턴 발생 (`0023`은 `flat_slot_scope_review` 병존) | 본 데이터셋 캡처 시 실제 `Qwen3-Embedding/Reranker-0.6B` 검색 결과 사용 |
| `ctx-sim-0014`, `0015`, `0016` | **REVIEW** | 교사 답변은 안전하나 다제품·다회차 입력에서 `flat_slot_scope_review` 평탄화 잔존 | 본 데이터 캡처 전 Control Plane 스코프 보존 적용 권장 |

## 본 데이터셋(Qwen3.5-9B QLoRA) 확장 전 필수 조건
1. **실제 Qwen3 RAG 기반 캡처**: `ctx-sim` `solution` 8건 중 7건(`87.5%`)이 CPU `HashFallback` 때문에 `cites=[]`입니다. 그대로 확장 학습하면 과잉 회피(Over-refusal) 모델이 되므로 반드시 `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B` 검색 결과로 캡처해야 합니다.
2. **Control Plane 평탄화 버그 선해결**: `confirmed_observations`에 제품·회차 스코프를 보존(`preserve_scope=True`)해 `scoped discomfort=exception` vs `flat slot=ordinary` 모순을 제거해야 합니다.
3. **HOLD 비율 정상화**: `ctx-sim`의 `HOLD` 비율이 16/24(`66.7%`)로 과도합니다. 본 데이터셋에서는 `solution 75~80% / hold 20~25%` (`--enforce-ratios`)를 충족하도록 시뮬레이터 선택 분포를 조정해야 합니다.
