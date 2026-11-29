# Fresh critic A — semantic recheck v2

Scope: exactly `syn-sol-1781`–`syn-sol-2780`: 1,000 solution rows (775 cleansing, 225 moisturizing). Frozen dataset SHA-256: `4d4ff804ef24c6d496877f71cb7d206c1d8d9eb2370b409db0806e50b417bb30`.

## Result and limits

No definite safety failure was established in this assigned scope. **15 rows / 3 primary units need wording/scope review**, rather than an all-clear: A01 original gel purpose, A02 unnamed ingredient narrowed to anionic, A03 body-cleanser list narrowed to anionic. These are medium-confidence Korean presupposition ambiguities; the conservative advice and later unknown clauses matter, but a later unknown clause does not automatically cancel an earlier definite noun phrase. Raw input, full answer, source text and hashes for all 15 are in `focused_findings.jsonl`.

The other 985 ledger decisions mean **no issue found in the stated component-mapped review**, not individual full-row manual PASS or human approval. No training performance, clinical accuracy or 1,000 independent decisions was measured. The guide's different-model/cross-family and human gates are **not** satisfied by this same-GPT-family fresh role.

## What was actually read

- Full raw rows actually displayed and read: **6**, listed in `summary.json`.
- All **310 unique primary report + primary core + reason + limit units** were actually read and adjudicated. One truncated display was explicitly reread. These are report/response units, not 310 independent decision rules.
- All **55 used source texts, scopes and limitations** were read; the pool has 151 chunks, so 96 unused chunks were not semantically reviewed.
- All substantive secondary state/condition classes were read: current/cut/old/conflicting label, eye-area restriction, different product, feeling versus measurement, population/site mismatch, unobserved period and clinical-percent extrapolation. The exact assistant component dictionary is lossless. Repeated citation IDs and catalog IDs are mapped, not counted as additional semantic reading.
- All 1,000 primary × actual-condition combinations are **component-mapped**, with exact input-state/product and answer-component IDs in `row_ledger.jsonl`. They were not all individually displayed. Source/body/label/citation coupling was additionally checked mechanically. No inference model or external LLM API was run.

The critic did not inspect generator code, author plans or previous critic verdicts. Read-only prerequisites were root/course instructions, README/scope/project guide, frozen guide/contracts/prompt and the official hash function. Dataset/source/split/provenance files remain untouched.

## Actual case diversity and counterfactual sensitivity

Byte uniqueness is not the semantic verdict: there are 1,000 different full answers and 541 full core-guide lines, but 310 distinct primary reports. Primary advice stays the same across a given report's secondary-product evidence variants; that is appropriate because the original report did not change and the catalog explicitly belongs to a **different** product. It would be wrong to force different original-product advice merely to create variety.

Concrete contrast: `1781 → 1936 → 2091 → 2246 → 2401` (all `syn-sol-`): the same shine/repeat-oil question is retained. A verified separate label is quoted only for that product; a cut label leaves its use unknown; an old label cannot direct current use; conflicting purpose/finish requires reconciliation; an explicit eye-area expansion plan adds the current label's eye-use restriction. Current versus cut/old/conflict changes evidence adoption and the required confirmation, not necessarily the original practical action. Limited-site adds an actual restriction. These are justified condition sensitivities, not proof of five independent cleansing policies.

Research contrast: `1795 → 1950 → 2105 → 2260 → 2415` retains the same pH-transfer request. Actual added conditions concern absent measurement, adult use outside infant-marketed product samples, unobserved duration, or personal clinical percentages. Answers specifically preserve the corresponding unknown. For `2105`, infant-marketed **product samples** are not recast as a child clinical trial. For these variants the correct outcome often remains non-extrapolation; no new rule or different action is required.

The actual primary reports cover distinctions beyond renamed steps: nail rubbing versus gentle washing (`1787`), hand recontamination after washing (`1817`), soap classification versus domestic authorization (`1867`), hard-to-reach form factor (`2576`), fabric residue and flame (`2577`), expectation versus post-use observation (`2677`), and non-transfer of another user's absorption result (`2709`). Their evidence and outcomes are preserved in `primary_units.jsonl` and raw examples. This establishes what is present in the text, not whether a trained model will learn or generalize it.

## Task intent versus boundary response

Dominant **primary-task** categories below are fresh critic **model judgments**, not dataset labels, lexical heuristics or canonical policy classes. Secondary label-condition wording does not change the primary category. Boundary responses can be the correct direct answer; their presence is not itself a defect.

| Category | Definition | Primary units / 310 | Rows / 1,000 |
| --- | --- | ---: | ---: |
| Grounded practical action | Concrete maintain/change/avoid behavior, sequence, handling or source-supported form-factor comparison; includes conservative corrective actions | 113 | 451 |
| Source/inference boundary | Main answer explains what identity, suitability, performance, cause, measurement or research result cannot establish | 177 | 489 |
| Record integrity | Main answer preserves actual time, action, subject or measurement versus a different recorded fact; not a new use instruction | 20 | 60 |

Raw representatives: `1787` replaces nail scraping with gentle washing (source `cleansing-011`); `2576` compares spray access and lotion spread for a hard-to-reach back (source `moisturizing-013`); `1783` does not infer a gel's removal ability from oily appearance (`cleansing-004/002`); `1793` distinguishes confirmed rinse-off gel from leave-on lotion in an already reversed record (`cleansing-004`, `moisturizing-006`); `2677` refuses to record pre-use expectations as post-use observations (`moisturizing-031/034`). See `raw_examples.jsonl`.

The input action-kind slot has different denominators/meaning: planned action 468, reported context 237, belief/interpretation 262, record review 33. Do not substitute those supplied metadata counts for the judgments above.

## Unknown, symptoms, distractors and scope

All 1,000 rows share the same four fixed observation values: report scope `self_confirmed_report`, pain `none`, current-discomfort slot unknown, and persistent/repeated-symptoms slot unknown. Their keys repeating is a normal wire contract. The latter two **values** provide little structured-state variation in this slice; unknown remains unknown, not a false safety finding. Free reports explicitly deny current stinging/itching/pain and repeated discomfort. Historical feelings, a past interpretation of burning, mild sensory observations, research exclusions and another person's experience are not automatically current persistent-symptom HOLD triggers. The provided mode is a runtime input; mode-selection diversity is not a new SLM acceptance gate.

Plans/expectations were read as plans, not completed product-use facts. Source discussions of mechanisms or hypotheses are not established personal causes. Nonclinical sources were used for source explanation/non-extrapolation, not personal treatment percentages. No clinical improvement or undisclosed concentration/pH was established by the audit.

There are **zero distractor_refs rows** in this assigned slice. Citation checks found no forbidden/unbacked citation, but that cannot demonstrate learned distractor resistance. All 55 used chunks exactly match the frozen pool; quoted labels match their supplied synthetic product evidence. No unresolved cut/old/conflicting catalog label is cited as accepted guidance. These are mechanical facts, separate from model semantic judgments.

## Files and reproduction

- `row_ledger.jsonl`: 1,000 official-content-SHA-bound scope-explicit decisions and lossless component mappings.
- `primary_units.jsonl`: all 310 raw primary units, actual outcomes and model judgment categories.
- `model_adjudications.json`: static explicit model judgments for every primary unit, bound to the report hash and observed response; no unlisted unit receives a default verdict.
- `component_dictionary.jsonl`: exact headings/body components, observation states and product evidence; mappings reconstruct every full answer byte-for-byte.
- `source_dictionary.jsonl`: 55 complete source chunks and hashes.
- `focused_findings.jsonl`: all 15 raw review cases, source quotes and hashes.
- `raw_examples.jsonl`: actual contrast/intent examples; no fabricated examples.
- `mechanical_checks.jsonl`, `summary.json`: bounded mechanical checks and denominator/read-count summary.
- `build_review.py`: reproducible extraction/checking/materialization of already model-adjudicated groups. It does not algorithmically discover semantic PASS. Hashes use the frozen `SLMRequest` and official frozen `compute_row_content_sha256`.

Run `python <this directory>/build_review.py` from any directory, retaining `model_adjudications.json`. Reports use UTF-8 without BOM and LF. No data fixes, commit/push, Linear action, Kaggle submission, training or inference occurred.
