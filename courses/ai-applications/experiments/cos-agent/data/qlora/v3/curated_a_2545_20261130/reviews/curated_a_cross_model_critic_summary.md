# Cross-Model 검수 및 보정 보고 — Curated-A 2,545턴 (최종 보정본)

## 1. 최종 데이터셋 & 무결성
- **대상 파일**: `qlora_solution_hold_2545.jsonl` (`2,545`턴: `train 2,271` / `val_internal 274`)
- **최종 SHA-256**: `928256efe06e5abf90111bb00b75d486df91c675e8195469891a8d304675616d`
- **기존 승인 1,799행 및 분할 보존**: 기존 `human_review="approved"` 1,799행 변경 0건, `train/val_internal` 분할 변경 0건
- **공식 4종 검증**:
  - `validate_qlora_dataset.py --profile rag-free --stage1 --enforce-ratios`: `passed=true`, `error_count=0`, `warnings=[]`
  - `HardSafetyGuardrail`: `2,545 / 2,545 PASS`
  - 중복 답변 검사: `0 duplicates`
  - `tools/verify_source_manifest.py`: `{"checked": 27, "failed": []}`

---

## 2. 수정 내역 (총 145행 — `43409db` 대비)
세부 요청 및 전후 해시는 [recheck_modified_requests.jsonl](recheck_modified_requests.jsonl)에 기록했습니다.

1. **확정 FAIL 6행 (`syn-sol-0742`, `syn-sol-1451..1455`)**:
   - 한국어 답변에 남아 있던 영문 `"unknown"` 표현을 `"이 자료로는 이 제품의 정확한 pH를 확인할 수 없어요."`로 교정하고, pH 미확인 의미와 기존 근거 인용을 그대로 보존했습니다.
2. **구체적 수정안 REVIEW 139행 (`add4k-a`)**:
   - **104행** (`REVIEW_104_duplicate_product_wording_fixed`): `"추가 제품의 제품·판본 일치와 충돌이 풀리기 전 구체 사용법은 미상이에요."` → `"같은 제품과 판본의 자료인지 확인하고 표시 내용의 차이가 해소되기 전에는 구체적인 사용법을 확정할 수 없어요."`
   - **35행** (`REVIEW_35_vague_clinical_limit_wording_fixed`): `"개인 진단·회복 퍼센트는 실제 근거가 없으면 미상이에요."` → `"이 자료로는 개인의 진단이나 회복률을 판단할 수 없어요."`

---

## 3. 서브셋별 검수 집계 (746행 대상)

| 서브셋 | 행 수 | Codex 1차 (`codex_cross_model_critic_746.jsonl`) | Gemini 문장별 검수 (`sentence_audit_650.jsonl`) | 현재 상태 |
| --- | ---: | --- | --- | --- |
| `syn-sol-0742` | 1 | FAIL 1 | — *(직접 수정 후 6대 기준 확인)* | **수정 완료 · Codex 재검수 대기 (1)** |
| `solution_400` | 400 | FAIL 5 / REVIEW 395 | **395 / 395 PASS** | 수정 **5** (Codex 재검수 대기) · 미수정 **395** (문장별 PASS 완료) |
| `add4k-a` (`cap=5`) | 345 | PASS 90 / REVIEW 255 | **255 / 255 PASS** *(139 수정 포함)* | Codex PASS **90** · 수정 **139** (Codex 재검수 대기) · 미수정 **116** (문장별 PASS 완료) |
| **합계** | **746** | **PASS 90 / FAIL 6 / REVIEW 650** | **650 / 650 PASS** | **Codex PASS 90 / 문장별 PASS 511 / Codex 재검수 대기 145** |

---

## 4. 미해결 항목 (Open Items)
1. **수정 145행 비작성 모델(Codex) 재검수**: [recheck_modified_requests.jsonl](recheck_modified_requests.jsonl)의 새 `new_content_sha256` 기준으로 Codex 최종 확인 필요.
2. **사람 승인 (`human_review`)**: 기존 1,799행 `approved`, 대상 746행 `unreviewed` 유지 중 (Codex 재검수 완료 후 최종 승인 반영 예정).
