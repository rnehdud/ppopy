"""Extract a curated, balanced 5,000-row Qwen3.5-9B QLoRA subset from the 42,413-row v4 shards.

Guarantees:
- Zero `case_id` overlap between `train` (4,500) and `val` (500)
- Exact 80% `solution` / 20% `hold` balance in both splits
- 100% cited (`>= 1` allowed ref) and non-over-refusal `solution` rows; 0-citation `hold` rows
- Zero `weather.*` / weather-related `environment.*` or `kb_judgments` leakage
- Character length cap (`<= 14,000` chars) to avoid truncation/OOM on 8,192-token training
- Pure UTF-8 (no BOM) JSONL output ready for Modal H100 QLoRA training
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Any

COS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_DIR = COS_ROOT / "data/qlora/v4/luna_strict_passing_20261202/slm_messages_json"
DEFAULT_OUTPUT_DIR = COS_ROOT / "data/qlora/v4/qwen35_9b_subset_5000_20261202"

WEATHER_FORBIDDEN_EXACT = {
    "environment.weather",
    "environment.forecast",
    "environment.future_uv_index",
    "environment.temperature_c",
    "environment.humidity_percent",
}
OVER_REFUSAL_PHRASES = (
    "판단하지 않아요",
    "정할 수 없어요",
    "권고하지 않아요",
    "판단할 수 없어요",
)
CITE_PATTERN = re.compile(r"\[((?:ref|catalog):[^\]]+)\]")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _has_weather_key(obs: dict[str, Any]) -> bool:
    return any(k.startswith("weather.") or k in WEATHER_FORBIDDEN_EXACT for k in obs)


def _load_and_filter(source_dir: Path, max_chars: int) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, int]]:
    shards = sorted(source_dir.glob("part-*.json"))
    if not shards:
        raise FileNotFoundError(f"No part-*.json shards found in {source_dir}")

    stats: dict[str, int] = collections.Counter()
    raw_case_counts: dict[str, int] = collections.Counter()
    eligible: list[dict[str, Any]] = []
    seen_answers: set[str] = set()
    seen_case_users: set[tuple[str, str]] = set()

    for shard in shards:
        rows = json.loads(shard.read_text(encoding="utf-8-sig"))
        for row in rows:
            stats["total_scanned"] += 1
            case_id = str(row.get("case_id", "")).strip()
            raw_case_counts[case_id] += 1
            msgs = row.get("messages")
            if not isinstance(msgs, list) or len(msgs) != 3 or [m.get("role") for m in msgs] != [
                "system",
                "user",
                "assistant",
            ]:
                stats["drop_bad_messages"] += 1
                continue
            sys_txt = str(msgs[0].get("content", ""))
            user_txt = str(msgs[1].get("content", ""))
            asst_txt = str(msgs[2].get("content", ""))
            if not sys_txt.strip() or not user_txt.strip() or not asst_txt.strip():
                stats["drop_empty_content"] += 1
                continue

            total_chars = len(sys_txt) + len(user_txt) + len(asst_txt)
            if total_chars > max_chars:
                stats["drop_too_long"] += 1
                continue

            try:
                user_json = json.loads(user_txt)
            except ValueError:
                stats["drop_bad_user_json"] += 1
                continue

            mode = user_json.get("mode")
            if mode not in {"solution", "hold"} or row.get("mode") != mode:
                stats["drop_bad_mode"] += 1
                continue
            if "kb_judgments" in user_json:
                stats["drop_kb_leak"] += 1
                continue
            obs = user_json.get("confirmed_observations") or {}
            if not isinstance(obs, dict) or _has_weather_key(obs):
                stats["drop_weather_leak"] += 1
                continue

            uc = user_json.get("user_context")
            if not isinstance(uc, dict):
                stats["drop_missing_user_context"] += 1
                continue

            allowed = set(user_json.get("allowed_evidence_refs") or [])
            cites = CITE_PATTERN.findall(asst_txt)
            if any(c not in allowed for c in cites):
                stats["drop_disallowed_citation"] += 1
                continue

            if mode == "solution":
                if not cites:
                    stats["drop_solution_no_citation"] += 1
                    continue
                if any(phrase in asst_txt for phrase in OVER_REFUSAL_PHRASES):
                    stats["drop_solution_over_refusal"] += 1
                    continue
            else:
                if cites:
                    stats["drop_hold_has_citation"] += 1
                    continue

            if asst_txt in seen_answers or (case_id, user_txt) in seen_case_users:
                stats["drop_duplicate"] += 1
                continue
            seen_answers.add(asst_txt)
            seen_case_users.add((case_id, user_txt))

            has_prev = bool(uc.get("previous_reports"))
            eligible.append(
                {
                    "id": str(row.get("id") or f"{case_id}-{stats['total_scanned']}"),
                    "case_id": case_id,
                    "mode": mode,
                    "schema_version": str(uc.get("schema_version", "unknown")),
                    "has_previous_reports": has_prev,
                    "total_chars": total_chars,
                    "citation_count": len(cites),
                    "messages": [
                        {"role": "system", "content": sys_txt},
                        {"role": "user", "content": user_txt},
                        {"role": "assistant", "content": asst_txt},
                    ],
                }
            )
            stats[f"eligible_{mode}"] += 1

    return eligible, dict(stats), dict(raw_case_counts)


def _round_robin_select(
    rows: list[dict[str, Any]],
    target: int,
    full_pass_cases: set[str],
    rng: random.Random,
) -> list[dict[str, Any]]:
    if len(rows) < target:
        raise ValueError(f"Insufficient eligible rows: need {target}, have {len(rows)}")
    by_case: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        by_case[row["case_id"]].append(row)
    for bucket in by_case.values():
        rng.shuffle(bucket)

    # Order cases: full-pass cases shuffled first, then remaining cases shuffled.
    full_cases = [c for c in by_case if c in full_pass_cases]
    other_cases = [c for c in by_case if c not in full_pass_cases]
    rng.shuffle(full_cases)
    rng.shuffle(other_cases)
    ordered_cases = full_cases + other_cases

    selected: list[dict[str, Any]] = []
    idx = 0
    while len(selected) < target:
        progressed = False
        for case_id in ordered_cases:
            bucket = by_case[case_id]
            if idx < len(bucket):
                selected.append(bucket[idx])
                progressed = True
                if len(selected) >= target:
                    break
        if not progressed:
            break
        idx += 1
    return selected


def _select_split_rows(
    split_rows: list[dict[str, Any]],
    target_solution: int,
    target_hold: int,
    full_pass_cases: set[str],
    rng: random.Random,
    max_empty_history_ratio: float = 0.15,
) -> list[dict[str, Any]]:
    sol_rows = [r for r in split_rows if r["mode"] == "solution"]
    hold_rows = [r for r in split_rows if r["mode"] == "hold"]

    sol_no_hist = [r for r in sol_rows if not r["has_previous_reports"]]
    sol_with_hist = [r for r in sol_rows if r["has_previous_reports"]]

    take_no_hist = min(len(sol_no_hist), int(round(target_solution * max_empty_history_ratio)))
    take_with_hist = target_solution - take_no_hist

    picked_sol = _round_robin_select(sol_no_hist, take_no_hist, full_pass_cases, rng) if take_no_hist else []
    picked_sol.extend(_round_robin_select(sol_with_hist, take_with_hist, full_pass_cases, rng))
    picked_hold = _round_robin_select(hold_rows, target_hold, full_pass_cases, rng)

    combined = picked_sol + picked_hold
    rng.shuffle(combined)
    return combined


def build_subset(
    *,
    source_dir: Path = DEFAULT_SOURCE_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    train_total: int = 4500,
    val_total: int = 500,
    hold_ratio: float = 0.20,
    max_chars: int = 14000,
    seed: int = 20261202,
) -> dict[str, Any]:
    rng = random.Random(seed)
    eligible, filter_stats, raw_case_counts = _load_and_filter(source_dir, max_chars=max_chars)
    full_pass_cases = {cid for cid, cnt in raw_case_counts.items() if cnt >= 48}

    # Partition cases into train/val with stratification by (has_hold, is_full_pass).
    by_case: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in eligible:
        by_case[row["case_id"]].append(row)

    strata: dict[tuple[bool, bool], list[str]] = collections.defaultdict(list)
    for cid, rows in sorted(by_case.items()):
        has_hold = any(r["mode"] == "hold" for r in rows)
        is_full = cid in full_pass_cases
        strata[(has_hold, is_full)].append(cid)

    val_ratio = val_total / (train_total + val_total)
    train_cases: set[str] = set()
    val_cases: set[str] = set()
    for _, cids in sorted(strata.items()):
        cids_copy = list(cids)
        rng.shuffle(cids_copy)
        n_val = max(1, int(round(len(cids_copy) * val_ratio))) if len(cids_copy) >= 2 else 0
        val_cases.update(cids_copy[:n_val])
        train_cases.update(cids_copy[n_val:])

    assert not (train_cases & val_cases), "case_id overlap between train and val"

    train_pool = [r for r in eligible if r["case_id"] in train_cases]
    val_pool = [r for r in eligible if r["case_id"] in val_cases]

    train_hold = int(round(train_total * hold_ratio))
    train_sol = train_total - train_hold
    val_hold = int(round(val_total * hold_ratio))
    val_sol = val_total - val_hold

    # Ensure val_pool has enough hold rows; if slightly short due to random strata, move 1-2 hold-rich cases.
    while sum(1 for r in val_pool if r["mode"] == "hold") < val_hold:
        donor = max(
            (cid for cid in train_cases if any(r["mode"] == "hold" for r in by_case[cid])),
            key=lambda c: sum(1 for r in by_case[c] if r["mode"] == "hold"),
        )
        train_cases.remove(donor)
        val_cases.add(donor)
        train_pool = [r for r in eligible if r["case_id"] in train_cases]
        val_pool = [r for r in eligible if r["case_id"] in val_cases]

    train_rows = _select_split_rows(train_pool, train_sol, train_hold, full_pass_cases, rng)
    val_rows = _select_split_rows(val_pool, val_sol, val_hold, full_pass_cases, rng)

    output_dir.mkdir(parents=True, exist_ok=True)
    old_single_train = output_dir / "train.jsonl"
    if old_single_train.exists():
        old_single_train.unlink()
    train_part1 = output_dir / "train-part-01.jsonl"
    train_part2 = output_dir / "train-part-02.jsonl"
    val_path = output_dir / "val.jsonl"

    def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            for r in rows:
                record = {
                    "id": r["id"],
                    "case_id": r["case_id"],
                    "mode": r["mode"],
                    "schema_version": r["schema_version"],
                    "messages": r["messages"],
                }
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    mid = len(train_rows) // 2
    _write_jsonl(train_part1, train_rows[:mid])
    _write_jsonl(train_part2, train_rows[mid:])
    _write_jsonl(val_path, val_rows)

    def _split_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
        lens = sorted(r["total_chars"] for r in rows)
        sol = [r for r in rows if r["mode"] == "solution"]
        hold = [r for r in rows if r["mode"] == "hold"]
        return {
            "total": len(rows),
            "solution": len(sol),
            "hold": len(hold),
            "hold_ratio": round(len(hold) / len(rows), 4),
            "unique_cases": len({r["case_id"] for r in rows}),
            "full_pass_case_rows": sum(1 for r in rows if r["case_id"] in full_pass_cases),
            "with_previous_reports": sum(1 for r in rows if r["has_previous_reports"]),
            "solution_with_previous_reports": sum(1 for r in sol if r["has_previous_reports"]),
            "char_len_min": lens[0],
            "char_len_avg": round(sum(lens) / len(lens), 1),
            "char_len_p95": lens[int(0.95 * (len(lens) - 1))],
            "char_len_max": lens[-1],
        }

    train_used_cases = {r["case_id"] for r in train_rows}
    val_used_cases = {r["case_id"] for r in val_rows}

    manifest = {
        "dataset_name": output_dir.name,
        "source_dir": str(source_dir.relative_to(COS_ROOT)).replace("\\", "/"),
        "schema_version": "authenticated-user-context-v3",
        "seed": seed,
        "max_chars": max_chars,
        "filter_stats": filter_stats,
        "train_val_case_overlap": len(train_used_cases & val_used_cases),
        "splits": {
            "train": {
                **_split_summary(train_rows),
                "files": [
                    {
                        "file": train_part1.name,
                        "rows": mid,
                        "size_bytes": train_part1.stat().st_size,
                        "sha256": _sha256(train_part1),
                    },
                    {
                        "file": train_part2.name,
                        "rows": len(train_rows) - mid,
                        "size_bytes": train_part2.stat().st_size,
                        "sha256": _sha256(train_part2),
                    },
                ],
                "size_bytes": train_part1.stat().st_size + train_part2.stat().st_size,
            },
            "val": {
                **_split_summary(val_rows),
                "files": [
                    {
                        "file": val_path.name,
                        "rows": len(val_rows),
                        "size_bytes": val_path.stat().st_size,
                        "sha256": _sha256(val_path),
                    }
                ],
                "size_bytes": val_path.stat().st_size,
            },
        },
        "invariants": {
            "utf8_no_bom": True,
            "weather_leak_count": 0,
            "kb_judgments_leak_count": 0,
            "disallowed_citation_count": 0,
            "solution_missing_citation_count": 0,
            "hold_citation_count": 0,
        },
        "human_review": "unreviewed",
        "training_ready": False,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    readme = f"""# Qwen 3.5 9B QLoRA Curated Subset (5,000 Rows · 2026-12-02)

Curated, balanced 5,000-row SFT subset extracted from `data/qlora/v4/luna_strict_passing_20261202/slm_messages_json/` (`42,413` strict-passing rows) via `scripts/build_qlora_v4_subset5000.py` (`seed={seed}`).

## Summary

- **Schema**: `authenticated-user-context-v3` (`messages: [system, user, assistant]`, pure UTF-8 without BOM)
- **Train**: `{manifest['splits']['train']['total']:,}` rows (`solution` {manifest['splits']['train']['solution']:,} / `hold` {manifest['splits']['train']['hold']:,}, HOLD `{manifest['splits']['train']['hold_ratio']*100:.1f}%`, `{manifest['splits']['train']['unique_cases']}` unique `case_id`s)
- **Val**: `{manifest['splits']['val']['total']:,}` rows (`solution` {manifest['splits']['val']['solution']:,} / `hold` {manifest['splits']['val']['hold']:,}, HOLD `{manifest['splits']['val']['hold_ratio']*100:.1f}%`, `{manifest['splits']['val']['unique_cases']}` unique `case_id`s)
- **Case overlap (`train ∩ val`)**: `{manifest['train_val_case_overlap']}`
- **Char length**: Train avg `{manifest['splits']['train']['char_len_avg']}` (p95 `{manifest['splits']['train']['char_len_p95']}`, max `{manifest['splits']['train']['char_len_max']}`)
- **Review status**: `human_review: "unreviewed"`, `training_ready: false` (synthetic dataset; requires team approval before production use)

## Selection & Safety Filters

1. Strict `case_id`-grouped train/val split (zero leakage between splits).
2. `solution` rows require `>= 1` valid `allowed_evidence_refs` citation and exclude over-refusal templates.
3. `hold` rows require `0` citations and are balanced to `20.0%` across both splits.
4. Zero `weather.*` / weather-related `environment.*`, zero `kb_judgments`, zero disallowed citations.
5. Round-robin sampling across `case_id`s (prioritizing 48/48 full-pass cases) with `<= {max_chars:,}` char length cap.

## Modal H100 Training Command

```bash
modal run courses/ai-applications/experiments/cos-agent/deploy/modal_train_qwen35_9b.py \\
  --dataset-dir courses/ai-applications/experiments/cos-agent/data/qlora/v4/qwen35_9b_subset_5000_20261202 \\
  --epochs 2
```
"""
    (output_dir / "README.md").write_text(readme, encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build curated 5,000-row QLoRA subset for Qwen3.5-9B.")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--train-total", type=int, default=4500)
    parser.add_argument("--val-total", type=int, default=500)
    parser.add_argument("--hold-ratio", type=float, default=0.20)
    parser.add_argument("--max-chars", type=int, default=14000)
    parser.add_argument("--seed", type=int, default=20261202)
    args = parser.parse_args()

    manifest = build_subset(
        source_dir=args.source_dir,
        output_dir=args.output_dir,
        train_total=args.train_total,
        val_total=args.val_total,
        hold_ratio=args.hold_ratio,
        max_chars=args.max_chars,
        seed=args.seed,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
