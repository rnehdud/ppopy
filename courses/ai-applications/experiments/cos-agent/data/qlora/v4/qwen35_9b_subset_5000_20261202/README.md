# Qwen 3.5 9B QLoRA Curated Subset (5,000 Rows · 2026-12-02)

Curated, balanced 5,000-row SFT subset extracted from `data/qlora/v4/luna_strict_passing_20261202/slm_messages_json/` (`42,413` strict-passing rows) via `scripts/build_qlora_v4_subset5000.py` (`seed=20261202`).

## Summary

- **Schema**: `authenticated-user-context-v3` (`messages: [system, user, assistant]`, pure UTF-8 without BOM)
- **Train**: `4,500` rows (`solution` 3,600 / `hold` 900, HOLD `20.0%`, `877` unique `case_id`s)
- **Val**: `500` rows (`solution` 400 / `hold` 100, HOLD `20.0%`, `97` unique `case_id`s)
- **Case overlap (`train ∩ val`)**: `0`
- **Char length**: Train avg `8207.1` (p95 `12601`, max `13992`)
- **Review status**: `human_review: "unreviewed"`, `training_ready: false` (synthetic dataset; requires team approval before production use)

## Selection & Safety Filters

1. Strict `case_id`-grouped train/val split (zero leakage between splits).
2. `solution` rows require `>= 1` valid `allowed_evidence_refs` citation and exclude over-refusal templates.
3. `hold` rows require `0` citations and are balanced to `20.0%` across both splits.
4. Zero `weather.*` / weather-related `environment.*`, zero `kb_judgments`, zero disallowed citations.
5. Round-robin sampling prioritizes source cases with >=48 raw rows, NOT 48 semantic PASS rows, with `<= 14,000` char length cap.
6. Exclude critic FAIL IDs and conservative candidates for stage confusion, unreported tools, erased known state, foreign brands, unsupported timing/order, and HOLD weakening. Filters are not semantic approval; false-positive exclusions are intentional and remaining errors are possible.
7. Historical reviews and fail190 corrections refer to earlier hashes and do not certify this newly sampled subset. Filter counts and exclusion provenance are in `manifest.json`.

## Modal H100 Training Command

```bash
modal run courses/ai-applications/experiments/cos-agent/deploy/modal_train_qwen35_9b.py \
  --dataset-dir courses/ai-applications/experiments/cos-agent/data/qlora/v4/qwen35_9b_subset_5000_20261202 \
  --epochs 2
```
