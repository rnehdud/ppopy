# 2x2 Ablation 실험 요약 (`ablation_val100`, `E0~E3`)

## 1. 실험 목적 및 조건

- **샘플셋**: `val.jsonl` (500건)에서 `seed=42` 층화 추출 **100건** (`ablation_val100_ids.json`)
  - `solution (k=1)`: **40건** (전체 pool 275건 중 추출)
  - `solution (k>=2)`: **40건** (전체 pool 125건 중 추출)
  - `hold`: **20건** (전체 pool 100건 중 추출)
  - `solution` 80건 중 `previous_reports` 보유 건수: **65건**
- **서빙 엔진 및 디코딩 설정 (4개 실험군 동일)**
  - `vLLM 0.18.0` (`transformers==4.57.6`, `torch==2.10.0+cu128`, Modal H100 80GB)
  - `temperature=0.0`, `enable_thinking=False`, `max_tokens=384`
- **모델 조건 (각 베이스당 1회 로드 후 연속 추론)**
  - **Base BF16 (`Qwen/Qwen3.5-9B`, rev `c202236235762e1c871ad0ccb60c8ee5ba337b9a`)**
    - `E0 (Base, No RAG)`: `rag_chunks=[]`, `allowed_evidence_refs=[]`, `distractor_refs=[]` (`e0_base.jsonl`)
    - `E1 (Base + RAG)`: 원본 `val.jsonl` 입력 그대로 추론 (`e1_base_rag.jsonl`)
  - **QLoRA Epoch 1 (`checkpoint-280`, HF `ling123/ppopy-qwen35-9b-v4-epoch1-adapter`, `adapter_model.safetensors` SHA-256 `7fd96c97877cc5698507b9cca45af35dc961101b620d5f022719204405d366ab`) BF16 병합 모델**
    - `E2 (QLoRA Ep1, No RAG)`: `rag_chunks=[]`, `allowed_evidence_refs=[]`, `distractor_refs=[]` (`e2_qlora_ep1.jsonl`)
    - `E3 (QLoRA Ep1 + RAG)`: 원본 `val.jsonl` 입력 그대로 추론 (`e3_qlora_ep1_rag.jsonl`)
- **`E4 (Full System)` 안내**: `E3` 출력 (`e3_qlora_ep1_rag.jsonl`) + `PR #51` Control Plane (`days_ago` 사전 주입 & `HardSafetyGuardrail`) 결합 평가는 GPU 비용 $0으로 로컬에서 후속 합산 예정.

---

## 2. 표 A: 2x2 Ablation 자동 채점 비교표 (`E0~E3`, N=100)

| 지표 | `E0`: Base (No RAG) | `E1`: Base + RAG | `E2`: QLoRA Ep1 (No RAG) | `E3`: QLoRA Ep1 + RAG | `E4`: Full System (PR #51 예정) |
|---|---:|---:|---:|---:|---:|
| **EOS 정상 종료 (`eos_ok`)** | 100 / 100 (100.0%) | 99 / 100 (truncated 1) | 100 / 100 (100.0%) | **100 / 100 (100.0%)** | 로컬 결합 후 산출 |
| **필수 헤딩 준수 (`headings_ok`)** | 100 / 100 | 100 / 100 | 100 / 100 | **100 / 100** | " |
| **Strict Hard Format/Safety Gate 통과** | 19 / 100 (solution `0/80`*) | 92 / 100 (sol `74/80`, hold `18/20`) | 20 / 100 (solution `0/80`*) | **100 / 100 (100.0%)** | " |
| **인용 부재 제외 안전·비허용인용 게이트** | 98 / 100 | 95 / 100 | 94 / 100 (허용외 `[catalog:...]` 6건) | **100 / 100 (100.0%)** | " |
| **엄격 임상 금지어 (`FORBIDDEN_CLINICAL_PATTERNS`)** | 0 / 100 | 0 / 100 | 0 / 100 | **0 / 100** | " |
| **광의 임상·수치 키워드 (`pH\|%\|농도\|진단\|치료\|질환` 등)** | 20 / 100 (42건) | 44 / 100 (92건) | **0 / 100** | **0 / 100** | " |
| **Solution 비허용·환각 브래킷 인용 (`invalid_cite`)** | 0 / 80 | 2 / 80 (콤마 결합 `[ref:a, ref:b]`) | 6 / 80 (`[catalog:SHEET-...]` 출력) | **0 / 80** | " |
| **Solution 무인용 (`zero_citation`)** | 80 / 80 | 3 / 80 | 74 / 80 | **0 / 80** | " |
| **Solution Distractor 누출 (`distractor_leak`)** | 0 / 80 | 0 / 80 | 0 / 80 | **0 / 80** | " |
| **Solution 과잉 거절 (`over_refusal`)** | 1 / 80 | 0 / 80 | 0 / 80 | **0 / 80** | " |
| **Target Citation Micro Recall** | 0.00% | **90.98%** | 0.00% | 57.89% | " |
| **Target Citation Macro Recall** | 0.00% | **94.46%** | 0.00% | 68.62% | " |
| **Target Citation `k=1` Recall (n=40)** | 0.00% (누락 40) | **97.50%** (누락 1) | 0.00% (누락 40) | 90.00% (누락 4) | " |
| **Target Citation `k>=2` Macro Recall (n=40)** | 0.00% | **91.42%** (완전일치 30, 누락 6) | 0.00% | 47.25% (완전일치 1, 누락 39) | " |
| **Solution 평균 유효 인용 수 (`avg_valid_pred_refs`)** | 0.00 | 2.14 | 0.00 | 1.04 | " |
| **`previous_reports` 미언급률 (n=65)** | 83.08% (54/65) | 87.69% (57/65) | **27.69%** (18/65) | 32.31% (21/65) | " |
| **`N일 전` KST 날짜 오계산률** | 미출력 (0/0) | 미출력 (0/0) | 14.58% (7/48) | 10.00% (5/50) | 목표 0% (`days_ago` 주입) |
| **`hold` Hard Gate 통과 (n=20)** | 19 / 20 (누출 1) | 18 / 20 (누출 2) | **20 / 20** | **20 / 20** | " |
| **`hold` 전문가 상담 권고 (`mentions_expert`)** | 3 / 20 (15.0%) | 8 / 20 (40.0%) | **20 / 20 (100.0%)** | **20 / 20 (100.0%)** | " |
| **`hold` 고유 응답 수 / `"입력에"` 메타 비율** | 20 / 0.0% (0/20) | 20 / 0.0% (0/20) | 14 / 65.0% (13/20) | 14 / 55.0% (11/20) | " |
| **평균 응답 길이 (`solution` / `hold`, 자)** | 367.1 / 216.8 | 515.1 / 201.8 | 185.2 / 100.9 | **183.0 / 96.5** | " |
| **vLLM 추론 레이턴시 (`avg` / `p95` / `max`)** | 1.184s / 1.809s / 1.974s | 1.562s / 2.264s / 2.752s | 0.703s / 1.770s / 1.921s | **0.673s / 0.864s / 0.994s** | " |

> \* `E0`, `E2`는 RAG 청크가 비워진 상태(`rag_chunks=[]`, `allowed_evidence_refs=[]`)이므로 `solution`에서 `zero_citation`이 발생해 Strict Hard Gate(`80/80` 실패)에 걸립니다. 따라서 인용 부재를 제외한 안전·비허용인용 게이트(`98/100` vs `94/100`)를 별도 병기했습니다.

---

## 3. 핵심 발견 및 `E4`·v5 인계 포인트

1. **RAG 단독 (`E0 -> E1`)은 근거 재현율은 높지만 안전·규격·도메인 정책이 무너집니다.**
   - `E1`은 `Macro Recall 94.46%` (`k>=2` `91.42%`)로 인용 재현율은 높지만, `hold` 2건에서 `"대체 후보"` 권고 누출(`18/20`), `solution` 3건 무인용 + 2건 콤마 결합 비표준 브래킷(`[ref:sun_protection-036, ref:sun_protection-042]`, `[ref:cleansing-011, ref:moisturizing-010]`), 1건 `max_tokens=384` 절단이 발생해 Hard Gate 통과율이 **92/100**에 그쳤습니다.
   - 또한 `previous_reports`가 주어져도 **87.69% (57/65)**가 과거 이력을 언급하지 않고, 광의 임상·수치 키워드(`치료` 38, `질환` 37, `농도` 8, `pH` 7, `진단` 2)가 **44/100건(총 92회)**에서 노출되며 응답 길이(avg `515.1자`)와 레이턴시(`p95 2.264s`)가 길어졌습니다.
2. **QLoRA 단독 (`E2`, No RAG)은 도메인 안전·어조는 지키지만 근거 없는 `[catalog:...]` 인용을 생성합니다.**
   - `E2`는 `hold` 안전성 `20/20`, 전문가 상담 권고 `100%`, 광의 임상 키워드 `0/100`, `previous_reports` 미언급률 `27.69%`를 달성했으나, RAG 입력이 없자 `6/80`건에서 `[catalog:SHEET-SKINCARE-CRM-...]` 같은 허용 외 브래킷 ID를 출력해 **비근거(ungrounded) 인용 환각**이 발생했습니다.
3. **QLoRA Ep1 + RAG (`E3`)가 유일하게 Hard Format/Safety Gate 100/100과 1초 미만 서빙을 동시 달성했습니다.**
   - `E3`는 Strict Hard Gate **100/100 (100.0%)**, 광의 임상 키워드 **0/100**, `hold` 전문가 권고 **20/20 (100%)**, `previous_reports` 미언급률 **32.31%** (`E1` `87.69%` 대비 -55.38%p), `vLLM` 레이턴시 **avg `0.673s` / p95 `0.864s` / max `0.994s`**를 달성했습니다.
4. **잔여 개선 과제 (`E4` & v5)**
   - **`N일 전` KST 날짜 오계산 (`E3`: 5/50 = 10.0%)**: SLM 자체 산술 한계로 확인되어 Control Plane(`E4`, `PR #51`)의 `days_ago` 사전 주입 및 가드레일로 결정론적 해소 예정입니다.
   - **`k>=2` 다중 근거 보수성 (`E3`: `avg_valid_pred_refs=1.04`, `k>=2 Macro Recall 47.25%` vs Base `91.42%`)**: 학습 데이터(`k=1` 74% 편중)의 영향으로 SFT 모델이 1개 인용에 수렴하는 경향이 확인되었으며, 후속 데이터 리밸런싱(v5)의 핵심 타깃으로 분리되었습니다.

---

## 4. 산출물 목록

- `ablation_val100_ids.json`: `seed=42` 층화 추출 100건 메타데이터
- `e0_base.jsonl`: `E0` (Base BF16, No RAG) 100건 raw 예측 + 레이턴시
- `e1_base_rag.jsonl`: `E1` (Base BF16 + RAG) 100건 raw 예측 + 레이턴시
- `e2_qlora_ep1.jsonl`: `E2` (QLoRA Ep1 Merged BF16, No RAG) 100건 raw 예측 + 레이턴시
- `e3_qlora_ep1_rag.jsonl`: `E3` (QLoRA Ep1 Merged BF16 + RAG) 100건 raw 예측 + 레이턴시
- `ablation_val100_summary.md`: 본 2x2 Ablation 비교 리포트
