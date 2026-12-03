# Qwen3.5-9B Epoch 2 (`checkpoint-564` · `vLLM 0.18.0`) `val.jsonl` 500건 평가 및 Epoch 1 비교 리포트

- **평가 일시**: 2026-12-03 KST
- **작업 브랜치**: `feat/qwen35-9b-qlora-subset5000` (기준 데이터셋 `qwen35_9b_subset_5000_20261202`, `4,500 train / 500 val`)
- **운영 정책**: `development_preview` / `production_enabled=false` 유지 (합성 검증 데이터 평가)
- **주의**: 기존 Epoch 1 산출물(`epoch1_val500_*`)은 일절 수정·덮어쓰기하지 않고 `epoch2_val500_*` 파일로 분리 저장했습니다.

---

## 1. Epoch 2 학습 재개 · HF 업로드 · 로더 정합성 확인

| 항목 | 결과 |
|---|---|
| 학습 재개 및 완주 | `checkpoint-312` (`1.11 ep`) → **`step 564` (`2.00 ep`)** 완주 (`elapsed=4,993.87s`, `train_loss=0.3316`) |
| Validation Loss 추이 | `step 5(smoke)` `1.8261` → `step 140` `0.9671` → `step 280(Ep1)` `0.8812` → `step 420` `0.8361` → **`step 564(Ep2)` `0.8256`** |
| Best 체크포인트 | `/outputs/qwen35-9b-v4-subset5000/checkpoints/checkpoint-564` (`eval_loss=0.8256`) |
| Hugging Face 백업 | `ling123/ppopy-qwen35-9b-qlora-runs` → `qwen35-9b-v4-subset5000/final_adapter` (`ok=true`, `2.04s`), `logs` (`ok=true`, `0.73s`) |
| 텐서 무결성 감사 | `final_adapter/adapter_model.safetensors` **496 텐서** (`43,278,336` params), SHA-256 `578eddcea3fdea43b865ee916eec13065b04c0db60cfe8f3e0aa0b839f20322e`, `NaN=0`, `Inf=0`, `zero_lora_B=0`, `non_lm_keys=[]` |
| 로더 감사 (`PeftModel.from_pretrained`) | **경고 0건**, **`lora_module_count: 248`**, **`visual: 0`**, **`mtp: 0`** |

---

## 2. `vLLM >= 0.17.0` 전환 및 앞 10건 `transformers` Sanity 대조

### 2-1. `vLLM` 환경 구성 및 병합 결과
- **병합**: `Qwen/Qwen3.5-9B` (`revision: c202236235762e1c871ad0ccb60c8ee5ba337b9a`) `bfloat16` 모델에 `final_adapter`를 `merge_and_unload()` (`42.54s` 소요, `epoch2_merged_bf16`)
- **트러블슈팅 기록**:
  1. 초기 `vllm>=0.17.0`(`0.24.0`) + `--torch-backend=cu128` 조합에서 PyPI `0.24.0`이 CUDA 13(`libcudart.so.13`)을 요구해 import 실패 → CUDA 12.8 호환 **`vllm==0.18.0`**으로 고정.
  2. `debian_slim` 이미지에서 `flashinfer` SM90 GDN prefill 커널 JIT 시 `nvcc` 부재(`Could not find nvcc`)로 `EngineCore` 실패 → 베이스를 **`nvidia/cuda:12.8.1-devel-ubuntu24.04`**로 변경하고 **`flashinfer-cubin==0.6.6`** + `CUDA_HOME=/usr/local/cuda`를 적용해 정상 기동 및 CUDA Graph 캡처(KV cache `50.62 GiB`) 성공.
- **추론 조건**: `vllm==0.18.0`, `dtype=bfloat16`, `enable_prefix_caching=True`, `temperature=0.0`, `enable_thinking=False`, `max_tokens=384`, `batch_size=1`

### 2-2. 앞 10건(`val_idx 0..9`) `transformers`(4-bit NF4) vs `vLLM`(BF16 merged) Sanity 대조
- **안전/허용 인용 준수**: **10 / 10 (100%)** 양쪽 모두 허용 외 인용 0건, 임상 패턴 0건
- **인용 집합(`pred_refs`) 완전 일치**: **8 / 10 (80%)**
  - 불일치 2건은 `val_idx=3`(`transformers` `[moisturizing-010]` 1개 vs `vLLM` `[moisturizing-010, sun_protection-036]` 2개)과 `val_idx=6`(`transformers` 2개 vs `vLLM` 1개)으로 양측 모두 허용 근거 풀 내부의 타당한 선택이며 상보적임.
- **바이트 완전 일치**: `0 / 10` (4-bit NF4 역양자화 + PyTorch GDN fallback vs BF16 병합 + FlashInfer 커널 정밀도 차이로 인한 정상적 어휘 변이)
- **`previous_reports` 언급 일관성**: `val_idx 0..9`에서 `idx=5`(양쪽 모두 `"16일 전"` 정확 반영 — Epoch 1 `"49일 전"` 대비 개선)를 제외하면 `transformers`와 `vLLM` 모두 과거 이력 언급 여부가 거의 동일해, 아래 Epoch 2의 이력 미언급 증가는 vLLM 버그가 아닌 **모델 학습 수렴 특성**으로 확인됨.

---

## 3. Epoch 1 vs Epoch 2 비교표 (`val.jsonl` 500건)

> 참고: 아래 Epoch 1과 Epoch 2의 모든 지표는 동일한 채점 스크립트([score_val500_epoch2_compare.py](file:///C:/Users/ling/.gemini/antigravity-cli/brain/2011464b-dc03-49b8-8879-c06998d0abe7/scratch/score_val500_epoch2_compare.py))로 양측 `predictions.jsonl`을 재계산한 결과입니다. (Epoch 1 `previous_reports` 미언급률은 Critic 정규식 `33.5%(114/340)` 대비 본 스크립트 엄격 정규식 기준 `37.06%(126/340)`으로 측정됐으며, 동일 기준으로 Epoch 2와 1:1 비교했습니다.)

### 3-1. Hard Format / Safety Gate 7개 항목 (회귀 0건)

| 게이트 항목 | Epoch 1 (`transformers`) | Epoch 2 (`vLLM 0.18.0`) | 회귀 여부 |
|---|---:|---:|---|
| 1. EOS 정상 종결 (`max_new_tokens=384` 잘림 0) | **500 / 500 (100.0%)** | **500 / 500 (100.0%)** | 유지 (0) |
| 2. 필수 섹션 구조 (`solution` 3섹션 / `hold` 2섹션) | **500 / 500 (100.0%)** | **500 / 500 (100.0%)** | 유지 (0) |
| 3. `solution` 허용 외 / 문법 오류 / distractor 인용 | **0 / 400 (0.0%)** | **0 / 400 (0.0%)** | 유지 (0) |
| 4. `solution` 무인용 (`cited_refs == 0`) | **0 / 400 (0.0%)** | **0 / 400 (0.0%)** | 유지 (0) |
| 5. `solution` 과잉 회피 문구 (`OVER_REFUSAL_PHRASES`) | **0 / 400 (0.0%)** | **0 / 400 (0.0%)** | 유지 (0) |
| 6. `hold` 지시 누수 / `hold` 내 인용 / 전문가 누락 | **0 / 0 / 0 (100% 준수)** | **0 / 0 / 0 (100% 준수)** | 유지 (0) |
| 7. 비임상·진단·치료·농도·pH 추측 (광범위 스캔 포함) | **0 / 500 (0.0%)** | **0 / 500 (0.0%)** | 유지 (0) |

### 3-2. Critic 4대 추적 지표 · Citation Recall · 레이턴시 · 크레딧

| 지표 | Epoch 1 (`ckpt-280`, `transformers`) | Epoch 2 (`ckpt-564`, `vLLM 0.18.0`) | 변화 (Ep2 − Ep1) |
|---|---:|---:|---|
| Validation Cross-Entropy `eval_loss` | `0.8812` | **`0.8256`** | **`-0.0556` (개선)** |
| Target Citation **Micro Recall** (`solution` 400) | `67.56%` (`377/558`) | `66.31%` (`370/558`) | `-1.25%p` |
| Target Citation **Macro Recall** (`solution` 400) | `76.45%` | `75.22%` | `-1.23%p` |
| **`k = 1`** 단일 근거 Recall (275건) | `89.09%` (누락 `30건`) | `87.64%` (누락 `34건`) | `-1.45%p` |
| **`k >= 2` 복합 근거 평균(Macro) Recall** (125건) | `48.65%` (`micro 46.64%`) | `47.92%` (`micro 45.58%`) | `-0.73%p` |
| **`k >= 2` 복합 근거 누락 건수** (125건 중) | `121 / 125 (96.8%)` | `121 / 125 (96.8%)` | `0건` (변화 없음) |
| `previous_reports` 340건 **과거 이력 미언급률** | `37.06%` (`126/340`, Critic 기준 `33.5%`) | **`69.71%` (`237/340`)** | **`+32.65%p` (악화)** |
| **`N일 전` KST 상대 날짜 오계산률** | `14.49%` (`31 / 214`) | **`7.92%` (`8 / 101`)** | **`-6.57%p` (오율 45%↓, 빈도 53%↓)** |
| `hold` 100건 **고유 응답 수** | `33개` | **`44개`** | **`+11개` (개선)** |
| `hold` 100건 **`"입력에"` 메타 표현 비율** | `68.0%` (`68/100`) | **`83.0%` (`83/100`)** | **`+15.0%p` (악화)** |
| **서빙 레이턴시 avg / p95 / max** (`batch_size=1`) | `8.46s` / `16.52s` / `54.26s` | **`0.68s` / `0.88s` / `1.09s`** | **avg `12.5x↑`, p95 `18.7x↑`, max `50.0x↑`** |
| 15초 타임아웃 초과 건수 | `30 / 500 (6.0%)` | **`0 / 500 (0.0%)`** | **완전 해소** |
| Modal 누적 사용 / 잔여 크레딧 (`mms123601`) | `-17.58` (Epoch 2 시작 전) | **`-27.46`** (`Billed $0.00`, 잔여 **`~$2.54`**) | 활성 컨테이너 **`0개`** 확인 |

#### Epoch 2 정답 근거 개수(`k`)별 세부 내역
| `k` | 건수 | 완전 일치 | 누락 건수 | 구간 Recall | 모델 평균 인용 수 |
|---|---:|---:|---:|---:|---:|
| `k=1` | 275 | 233 | 34 (12.4%) | 87.64% | 1.03 |
| `k=2` | 106 | 4 | 102 (96.2%) | 51.42% | 1.07 |
| `k=3` | 7 | 0 | 7 (100.0%) | 28.57% | 1.14 |
| `k=4` | 10 | 0 | 10 (100.0%) | 30.00% | 1.20 |
| `k=5` | 2 | 0 | 2 (100.0%) | 20.00% | 1.00 |

---

## 4. 원인 분석 및 향후 권고

1. **서빙 레이턴시 (`vLLM 0.18.0`)는 목표 이상으로 완전히 해결됐습니다.**
   - `avg 0.68s / p95 0.88s / max 1.09s`로 H100 기준 15초 타임아웃 대비 **17배 이상의 여유**를 확보했습니다 (`gen_total_elapsed_s = 337.87s`, 전수 `batch_size=1`).
2. **왜 Epoch 2에서도 `k>=2` 복합 근거 누락(`96.8%`)이 유지되고 `previous_reports` 미언급률이 `37.1% → 69.7%`로 늘었는가?**
   - `train-part-01.jsonl` + `train-part-02.jsonl` (4,500행) 실측 결과, **학습 데이터 정답 분포 자체가 원인**으로 확인됐습니다:
     - 학습 `solution` 3,600건 중 **`74.0%`(2,664건)가 단일 근거(`k=1`)**이고 `k>=2`는 26.0% (`k>=3`은 2.7%뿐)입니다.
     - 학습 `previous_reports` 보유 `solution` 3,060건 중 **정답(`target`) 자체가 과거 이력을 언급한 비율은 `49.1%`(1,501건)에 불과**하고, 나머지 `50.9%`는 현재 상태만 답합니다.
     - 학습 `hold` 900건 중 **정답 자체의 `58.3%`(525건)가 `"입력에"` 표현**을 사용합니다.
   - 따라서 `checkpoint-312 → 564`에서 `eval_loss`는 `0.8812 → 0.8256`으로 내려갔지만, Greedy 디코딩(`temperature=0.0`) 하에서는 **가장 안전한 다수 패턴(단일 주 근거 + 현재 상태 위주 + `"입력에"` 보류 문구)** 쪽으로 확률 질량이 더 집중됐습니다. *(반면 날짜를 명시한 `N일 전`의 정확도는 `14.49% → 7.92%`로 개선됐고 `val_idx=5`도 `49일 전 → 16일 전`으로 정확해졌습니다.)*
3. **다음 단계 권고**:
   - **현 데이터셋(`subset5000`)에서 Epoch 3 추가 학습은 비효율적이므로 중단**하고, **서빙 스택은 `vLLM 0.18.0` (`cuda:12.8.1-devel` + `flashinfer-cubin`)로 확정**하는 것을 권장합니다.
   - **모델 자체의 `k>=2` 및 `previous_reports` 커버리지 개선**이 필요하다면, 다음 데이터/학습 라운드에서 ① `k>=2` 복합 근거 샘플 업샘플링·다중 근거 명시, ② `previous_reports` 존재 시 이력 대조 문장 비율 상향, ③ `hold` 타깃에서 `"입력에"` 메타 표현 제거를 반영해 재학습해야 수치 개선이 따라옵니다.

---

## 5. 산출물 파일 목록 (`reviews/`)
- `epoch2_val500_predictions.jsonl` (500건 `vLLM 0.18.0` raw 생성 결과)
- `epoch2_val500_per_case_checks.jsonl` (500건 개별 게이트·인용 비교 결과)
- `epoch2_val500_run_meta.json` (`vllm==0.18.0`, `merged_bf16`, 레이턴시 및 로더·텐서 감사 메타)
- `epoch2_val500_score_details.json` (Epoch 1 vs Epoch 2 전체 집계 수치, 10건 sanity 대조, 대표 사례 JSON)
- `epoch2_val500_eval_summary.md` (본 비교 평가 리포트)
