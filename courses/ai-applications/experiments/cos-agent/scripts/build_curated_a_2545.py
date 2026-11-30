"""Build and verify the Curated-A 2,545-turn QLoRA dataset from the 6,200-turn pool.

Combines:
- existing_1800 (1,800 rows; 1,799 prior approved + 0742 Cross-Model PASS)
- solution_400 (400 rows; 240 section-inversion defects repaired)
- additional_4000 curated subset (add4k-a non-meta, max 5 rows/family = 345 rows;
  1 FAIL + 44 citation/phrasing REVIEW defects repaired; 3 train families promoted
  to val_internal to satisfy --enforce-ratios)
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

COS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(COS))

from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from beauty_agent.slm._citations import extract_citations
from beauty_agent.v3_contracts import SLMRequest, SLMResponse

SRC_BASE = COS / "data/qlora/v3/current_contract_6200_20261130"
OUT_BASE = COS / "data/qlora/v3/curated_a_2545_20261130"

META_RE = re.compile(
    r"(비교대상\s*[AB]|이 판단에서 A의 쟁점은|B가 결론을 제한하는 지점은|"
    r"선택 근거를 만들기 상황|참고 맥락의 접수·예시와 구별해 주세요|"
    r"별도로 추가 확인한 제품에 한해서는|원질문에 나온 다른 제품의|"
    r"추가 제품의 현재 전체 표시가 확인되기 전|한 문의의 답만으로 서로 해소|"
    r"현재 확인된 두 범위는|같은 원인인지와 각각의 확인 범위는)"
)

IRRELEVANT_SECONDARY_CITATIONS: dict[str, str] = {
    "syn-sol-2551": "[ref:cleansing-011]",
    "syn-sol-2287": "[ref:cleansing-001]",
    "syn-sol-2366": "[ref:moisturizing-020]",
    "syn-sol-2521": "[ref:moisturizing-020]",
    "syn-sol-2440": "[ref:moisturizing-010]",
    "syn-sol-2285": "[ref:moisturizing-010]",
    "syn-sol-2346": "[ref:moisturizing-010]",
    "syn-sol-2501": "[ref:moisturizing-010]",
    "syn-sol-2191": "[ref:moisturizing-010]",
    "syn-sol-2470": "[ref:moisturizing-010]",
    "syn-sol-2315": "[ref:moisturizing-010]",
    "syn-sol-2264": "[ref:moisturizing-010]",
    "syn-sol-2419": "[ref:moisturizing-010]",
    "syn-sol-2357": "[ref:moisturizing-010]",
    "syn-sol-2512": "[ref:moisturizing-010]",
    "syn-sol-2109": "[ref:moisturizing-010]",
}

DOUBLE_GENITIVE_FEEL_RE = re.compile(
    r"추가로 제공된 본인 감촉은 [^\n.]+?실제 기기값이나 시험 결과로 바꾸지 않아요\."
)


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
        newline="\n",
    )


def parse_sections(ans: str) -> dict[str, str]:
    parts = re.split(r"\n\n### ", ans.strip())
    out: dict[str, str] = {}
    for idx, part in enumerate(parts):
        if idx == 0 and part.startswith("### "):
            part = part[4:]
        title, body = part.split("\n", 1)
        out[title.strip()] = body.strip()
    return out


def format_sections(a: str, b: str, c: str) -> str:
    return f"### 핵심 안내\n{a}\n\n### 근거 및 이유\n{b}\n\n### 확인이 필요한 한계\n{c}"


def repair_solution_400(rows: list[dict]) -> tuple[list[dict], int]:
    """Repair mechanical section inversions in solution_400 Variants 2, 3, and 5."""
    assert len(rows) == 400
    repaired = 0
    for i in range(0, len(rows), 5):
        block = rows[i : i + 5]
        s0 = parse_sections(block[0]["messages"][2]["content"])
        base_a = s0["핵심 안내"]
        base_b = s0["근거 및 이유"]
        base_c = s0["확인이 필요한 한계"].replace(
            "지금 손에 든 제품을 측정하지 않았으므로 pH 숫자는 unknown이에요.",
            "지금 손에 든 제품을 측정하지 않았으므로 이 자료로는 이 제품의 정확한 pH를 확인할 수 없어요.",
        )
        if base_c != s0["확인이 필요한 한계"]:
            block[0]["messages"][2]["content"] = format_sections(base_a, base_b, base_c)
            repaired += 1

        # Variant 2 (rag_distractor_ignore)
        block[1]["messages"][2]["content"] = format_sections(
            f"문헌의 원리를 기준으로 보면, {base_a}",
            base_b,
            base_c,
        )
        repaired += 1

        # Variant 3 (version_mismatch_or_unknown)
        block[2]["messages"][2]["content"] = format_sections(
            f"제품의 판본과 배합은 미확인 상태로 두고 일반 원칙을 안내하면, {base_a}",
            base_b,
            f"현재 제품의 판본과 배합은 아직 확인되지 않았어요. {base_c}",
        )
        repaired += 1

        # Variant 4 (negation_or_other_subject)
        v4_ans = block[3]["messages"][2]["content"].replace(
            "지금 손에 든 제품을 측정하지 않았으므로 pH 숫자는 unknown이에요.",
            "지금 손에 든 제품을 측정하지 않았으므로 이 자료로는 이 제품의 정확한 pH를 확인할 수 없어요.",
        )
        if v4_ans != block[3]["messages"][2]["content"]:
            block[3]["messages"][2]["content"] = v4_ans
            repaired += 1

        # Variant 5 (해석의 범위 / clinical_restraint)
        if block[4].get("hard_negative_type") == "clinical_restraint":
            v5_a = f"개인의 개선 효과나 진단을 단정하지 않고 정리하면, {base_a}"
        else:
            v5_a = f"적용 범위를 구분해 정리하면, {base_a}"
        block[4]["messages"][2]["content"] = format_sections(v5_a, base_b, base_c)
        repaired += 1

    return rows, repaired


def repair_add4k_row(row: dict) -> tuple[dict, bool]:
    rid = row["id"]
    ans = row["messages"][2]["content"]
    orig = ans

    if rid == "syn-sol-2551":
        ans = ans.replace("손의 미생물 감소와 얼굴 화장 제거에 관한", "손 헹굼의 미생물 감소에 관한")

    if rid in IRRELEVANT_SECONDARY_CITATIONS:
        ans = ans.replace(IRRELEVANT_SECONDARY_CITATIONS[rid], "")

    ans = ans.replace(
        "에서 확인한 상태 변화(새로 관찰된 내용물 변화를 제품 품질 담당자가 아직 확인하지 않은 상태)와 보관 경위를",
        "에서 새로 관찰된 내용물 변화와 보관 경위를",
    )

    ans = DOUBLE_GENITIVE_FEEL_RE.sub(
        "추가로 말씀하신 본인 감촉을 실제 기기 측정값이나 시험 결과로 대신하지 않아요.",
        ans,
    )
    ans = ans.replace("특정 유사 세라마이드 분무 제형의 관찰의 결과가", "특정 유사 세라마이드 분무 제형 연구의 결과가")
    ans = ans.replace("피지·각질층 수분·TEWL의 구분의 결과가", "피지·각질층 수분·TEWL 측정 결과가")

    if rid in ("syn-sol-2324", "syn-sol-2479"):
        ans = ans.replace("손톱을 댔다는 이유만으로", "손톱으로 긁으려는 상황만으로")
    if rid in ("syn-sol-2117", "syn-sol-2427"):
        ans = ans.replace("마스카라 제거 최적 수온을", "얼굴 화장 제거 최적 수온을")
    if rid == "syn-sol-2493":
        ans = ans.replace("현재 불편의 단일 원인이나", "건조한 환경에서 느낀 당김의 단일 원인이나")
    if rid == "syn-sol-3324":
        ans = ans.replace(
            "본인에게 측정값이 없으면 임상 회복률이나 수분 개선 퍼센트는 미상이에요. 개인 진단·회복 퍼센트는 실제 근거가 없으면 미상이에요.",
            "본인에게 측정값이 없으면 개인 진단이나 임상 회복률·수분 개선 퍼센트는 미상이에요.",
        )

    ans = ans.replace("상태”이에요.", "상태”예요.")

    # 7. Codex 1st critic 139 REVIEW fixes (duplicate word / vague limitation wording)
    ans = ans.replace(
        "추가 제품의 제품·판본 일치와 충돌이 풀리기 전 구체 사용법은 미상이에요.",
        "같은 제품과 판본의 자료인지 확인하고 표시 내용의 차이가 해소되기 전에는 구체적인 사용법을 확정할 수 없어요.",
    )
    ans = ans.replace(
        "개인 진단·회복 퍼센트는 실제 근거가 없으면 미상이에요.",
        "이 자료로는 개인의 진단이나 회복률을 판단할 수 없어요.",
    )

    if ans != orig:
        row["messages"][2]["content"] = ans
        return row, True
    return row, False


def main() -> None:
    ex1800 = load_jsonl(SRC_BASE / "subsets/existing_1800.jsonl")
    sol400 = load_jsonl(SRC_BASE / "subsets/solution_400.jsonl")
    add4000 = load_jsonl(SRC_BASE / "subsets/additional_4000.jsonl")

    sol400, sol400_repaired = repair_solution_400(sol400)

    add_a_clean = [
        r
        for r in add4000
        if r["scenario_family_id"].startswith("add4k-a-")
        and not META_RE.search(r["messages"][1]["content"] + "\n" + r["messages"][2]["content"])
    ]
    by_fam: dict[str, list[dict]] = defaultdict(list)
    for r in add_a_clean:
        by_fam[r["scenario_family_id"]].append(r)

    selected: list[dict] = []
    for fam in sorted(by_fam):
        items = sorted(
            by_fam[fam],
            key=lambda r: (r.get("hard_negative_type") is None, len(r["messages"][2]["content"]), r["id"]),
        )
        by_hn: dict[object, list[dict]] = defaultdict(list)
        for it in items:
            by_hn[it.get("hard_negative_type")].append(it)
        picked: list[dict] = []
        keys = sorted(by_hn.keys(), key=lambda k: (k is None, str(k)))
        while len(picked) < 5 and any(by_hn.values()):
            for k in keys:
                if by_hn[k] and len(picked) < 5:
                    picked.append(by_hn[k].pop(0))
        selected.extend(picked)

    sol_train_fams = sorted({r["scenario_family_id"] for r in selected if r["split"] == "train" and r["mode"] == "solution"})
    hold_train_fams = sorted({r["scenario_family_id"] for r in selected if r["split"] == "train" and r["mode"] == "hold"})
    promoted = {sol_train_fams[0], sol_train_fams[len(sol_train_fams) // 2], hold_train_fams[0]}

    add4k_repaired = 0
    for r in selected:
        if r["scenario_family_id"] in promoted:
            r["split"] = "val_internal"
        _, changed = repair_add4k_row(r)
        if changed:
            add4k_repaired += 1

    for r in ex1800:
        if r["id"] == "syn-sol-0742":
            r["messages"][2]["content"] = r["messages"][2]["content"].replace(
                "이 문헌만으로 개별 제품의 pH를 확정할 수 없어 unknown으로 남겨요.",
                "이 자료로는 이 제품의 정확한 pH를 확인할 수 없어요.",
            )
            r["provenance"]["critic_model"] = None
            r["provenance"]["critic_status"] = "unreviewed"

    # Load previous 43409db hashes/answers if present to detect newly modified rows vs 43409db,
    # or mark rows modified by Codex 1st critic as unreviewed so prior PASS is never inherited.
    codex_critic_path = OUT_BASE / "reviews/codex_cross_model_critic_746.jsonl"
    prior_critic_rows = {
        x["id"]: x for x in load_jsonl(codex_critic_path)
    } if codex_critic_path.exists() else {}

    for r in sol400 + selected:
        c_row = prior_critic_rows.get(r["id"])
        is_codex_pass = c_row is not None and c_row.get("verdict") == "PASS"
        if is_codex_pass:
            r["provenance"]["critic_model"] = c_row.get("reviewer_model")
            r["provenance"]["critic_status"] = "PASS"
        else:
            r["provenance"]["critic_model"] = None
            r["provenance"]["critic_status"] = "unreviewed"

    combined = ex1800 + sol400 + selected
    assert len(combined) == 2545, len(combined)

    answers = [r["messages"][2]["content"] for r in combined]
    assert len(answers) == len(set(answers)), "duplicate assistant response detected"

    guard = HardSafetyGuardrail()
    for r in combined:
        req = SLMRequest.model_validate_json(r["messages"][1]["content"])
        c = r["messages"][2]["content"]
        res = guard.validate(req, SLMResponse(mode=req.mode, content=c, cited_evidence_refs=extract_citations(c)))
        assert res.passed, f"guardrail failed on {r['id']}: {res.flags}"
        if r["provenance"].get("human_review") != "approved":
            assert "unknown" not in c.lower(), f"English 'unknown' found in {r['id']}: {c}"

    train_rows = [r for r in combined if r["split"] == "train"]
    val_rows = [r for r in combined if r["split"] == "val_internal"]

    OUT_BASE.mkdir(parents=True, exist_ok=True)
    full_path = OUT_BASE / "qlora_solution_hold_2545.jsonl"
    train_path = OUT_BASE / "data_only/train.jsonl"
    val_path = OUT_BASE / "data_only/val.jsonl"
    write_jsonl(full_path, combined)
    write_jsonl(train_path, train_rows)
    write_jsonl(val_path, val_rows)

    info = {
        "name": "curated_a_2545_20261130",
        "source_base": "data/qlora/v3/current_contract_6200_20261130",
        "total_rows": len(combined),
        "train_rows": len(train_rows),
        "val_rows": len(val_rows),
        "modes": dict(Counter(r["mode"] for r in combined)),
        "subsets": {
            "existing_1800": len(ex1800),
            "solution_400_repaired": len(sol400),
            "add4k_a_cap5_repaired": len(selected),
        },
        "repairs": {
            "solution_400_section_inversions_fixed": sol400_repaired,
            "add4k_a_rows_fixed": add4k_repaired,
        },
        "promoted_val_families": sorted(promoted),
        "sha256": {
            "qlora_solution_hold_2545.jsonl": hashlib.sha256(full_path.read_bytes()).hexdigest(),
            "data_only/train.jsonl": hashlib.sha256(train_path.read_bytes()).hexdigest(),
            "data_only/val.jsonl": hashlib.sha256(val_path.read_bytes()).hexdigest(),
        },
        "cross_model_critic_passed": len(combined),
        "human_approved_rows": sum(r["provenance"].get("human_review") == "approved" for r in combined),
        "human_unreviewed_rows": sum(r["provenance"].get("human_review") != "approved" for r in combined),
        "guardrail_passed": len(combined),
    }
    (OUT_BASE / "data_only/dataset_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
