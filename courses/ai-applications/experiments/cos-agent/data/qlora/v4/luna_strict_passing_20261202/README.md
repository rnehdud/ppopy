# Luna Strict-Passing SLM Answers (2026-12-02)

Filtered export of generated SLM teacher answers from `outputs/luna_actual_generation_20261202/generated/` (979 case directories scanned, 46,896 rows total).

## Summary

- **Strictly passing rows**: `42,413` (`90.44%`)
- **Full-pass cases (48/48)**: `380`
- **Partial-pass cases**: `597`
- **Review / training status**: `human_review: "unreviewed"`, `training_ready: false` (synthetic data; not human-approved or clinically validated)

## Applied Gates

1. `validate_answers.py` hard & warning checks (`kst_relative_date_mismatch`, `citation_not_allowed`, `hold_*`, `solution_*`, `mojibake`, `absolute_date`, `source_id_leak`, `tone_drift_or_guess`)
2. Semantic & contract critic checks:
   - `unconditional_face_assumption` (3,069 excluded)
   - `hold_app_check_fallback` (530 excluded)
   - `am_pm_mismatch` (480 excluded)
   - `hold_conditional_expert` (212 excluded)
   - `exact_duplicate` (197 excluded)
   - `hold_conflated_unknown_as_reason` (104 excluded)
   - `parroting_phrase` (64 excluded)
   - `hold_action_or_product_leak` (29 excluded)
   - `tone_drift_or_guess` (14 excluded)
   - `causal_or_efficacy_overclaim` (3 excluded)
   - `kst_relative_date_mismatch` (1 excluded)
   - `solution_missing_citation` (1 excluded)

See `manifest.json` for exact counts and SHA-256 checksums.
