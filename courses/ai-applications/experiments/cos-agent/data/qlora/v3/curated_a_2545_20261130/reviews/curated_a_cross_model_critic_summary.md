# Cross-Model(Gemini) 전수 검수 및 보정 보고 — Curated-A 2,545턴

## 검수 범위 및 판정
- **기존 승인 이관**: 1,799행 (기존 `existing_1800` 사람 승인 및 Gemini PASS 유지)
- **신규/수정 전수 Cross-Model(Gemini) 검수**: **746행** (`syn-sol-0742` 1행 + `solution_400` 400행 + `add4k-a` 345행)
- **최종 판정**: **2,545 / 2,545 Cross-Model PASS** (`HardSafetyGuardrail` 2,545/2,545 PASS, `validate_qlora_dataset.py --profile rag-free --stage1 --enforce-ratios` 오류 0건)
- **사람 검수 상태**: 기존 1,799행 `human_review="approved"`, 신규/보정 746행 `human_review="unreviewed"` (임의 승인 없음)

---

## 주요 보정 내역
1. **`solution_400` 섹션 역전 일괄 복구 (240행)**
   - Variant 2(`원리 설명`, 80행): `핵심 안내` ↔ `근거 및 이유` 역전 복구 및 `[ref:...]` 인용 위치 정상화
   - Variant 3(`version_mismatch_or_unknown`, 80행): `핵심 안내` ↔ `확인이 필요한 한계` 역전 복구, 영문 토큰 `"unknown으로 남긴 채"` 제거, 강제 인과 접두사(`제품 판본과 배합이 미확인인 현재 조건을 고려하면...`) 제거
   - Variant 5(`해석의 범위`/`clinical_restraint`, 80행): `핵심 안내` ↔ `확인이 필요한 한계` 역전 복구
2. **`add4k-a` 345행 국소 결함 보정**
   - `syn-sol-2551` FAIL 1건: 무관한 `"얼굴 화장 제거"` 문구 및 `[ref:cleansing-011]` 제거 (`[ref:cleansing-015]` 유지)
   - 무관한 보조 인용 태그 15건 제거 (`[ref:moisturizing-010]` 12건, `[ref:moisturizing-020]` 2건, `[ref:cleansing-001]` 1건)
   - `add4k-a-hold-quality-confirmation-pending` 5건의 동어반복 괄호 제거
   - 이중 관형격(`~의 구분의 실제 기기값` 등) 및 `planned_action` 시제 불일치(`2324`, `2479`), `마스카라` 오표기(`2117`, `2427`), `현재 불편` 문맥 불일치(`2493`), 중복 문장(`3324`), 조사(`상태”예요.`) 보정
3. **공식 비율 게이트 충족**: `add4k-a` 신규 `train` 가족 3개를 `val_internal`로 승격하여 `val_internal` 가족 비율 `26/353 (7.37%)` 충족
