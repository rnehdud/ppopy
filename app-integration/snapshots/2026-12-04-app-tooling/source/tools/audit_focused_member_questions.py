"""Replay the local synthetic corpus with explicit scenario topics and recorded answers."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from skin_engine.kb_preview import field_context, member_afa, member_slm_request, recommendation_plan
from skin_engine.kb_preview.release_catalog import PopulationScopedReleaseBridge
from skin_engine.member_sheet_catalog import connect


def replay(bridge, source):
    envelope = {"revision": 1, "portfolio": source["portfolio"]}
    doc = bridge.confirm_member_context(
        bridge.from_portfolio(envelope, date_key=source["day"]), source["context"]
    )
    now = datetime.fromisoformat(source["day"]).replace(tzinfo=timezone.utc)
    member_afa.begin(doc, now, source["concern"], bridge=bridge, policy_version=source["policy"])
    recommendation_plan.enable_new_review(doc["afa_review"])
    field_context.enable(doc, envelope)
    old = {q["id"]: q["answer"] for q in source["questions"]}
    path = []
    while True:
        turn = member_afa.assess(bridge, doc)
        if not turn["questions"]:
            break
        (q,) = turn["questions"]
        key = q["path"]
        if key == "routine.review_focus":
            answer = {
                "sun_exposure": "sun",
                "sun_removal": "removal",
                "cleanser": "cleansing",
                "moisturizer": "moisture",
            }.get(source["topic"], "skipped")
        elif key.startswith("routine.review_use:"):
            candidates = [
                k for k in q["options"] if any(f.startswith(k + "|") or f.endswith(":" + k) for f in old)
            ]
            answer = candidates[0] if candidates else "unknown"
        elif key.endswith("skin.dryness_use_change"):
            answer = old.get(
                key.replace("skin.dryness_use_change", "skin.dryness_application_response"), "unknown"
            )
            if answer == "tight":
                answer = "same"
        else:
            answer = old.get(key, "unknown")
            if key.endswith("skin.dryness_application_response") and answer in ("started", "increased"):
                answer = "tight"
            if (
                key.endswith("sun.outdoor_time")
                and answer == "none"
                and any(
                    old.get(key.replace("sun.outdoor_time", f)) == "yes"
                    for f in ("sun.sweat", "sun.water_contact", "sun.towel_contact")
                )
            ):
                answer = "indoor_contact"
            if key.endswith("sun.contact_event"):
                answer = next(
                    (
                        choice
                        for choice, f in [
                            ("water", "sun.water_contact"),
                            ("sweat", "sun.sweat"),
                            ("towel", "sun.towel_contact"),
                        ]
                        if old.get(key.replace("sun.contact_event", f)) == "yes"
                    ),
                    "unknown",
                )
            if key.endswith("sun.reapplication") and answer == "matched_to_exposure_and_label":
                answer = "applied_again"
        if answer not in q["options"]:
            answer = "unknown" if "unknown" in q["options"] else "skipped"
        assert key not in [item["id"] for item in path] and len(path) < 25, key
        assert "conflicting" not in q["options"], key
        path.append(dict(id=key, text=q["text"], answer=answer))
        doc = member_afa.edit(bridge, json.loads(json.dumps(turn["input"])), key, answer)
    result = json.loads(turn["afa_display"])
    request = member_slm_request.from_saved_result(result, turn["answer_controls"])
    answers = request["context"]["scoped_answers"]
    assert all(answers[q["id"]]["raw_value"] == q["answer"] for q in path)
    assert not any(
        "actual_use" in q["id"] or q["id"].startswith(("milk_directions:", "removal_label:")) for q in path
    )
    return dict(
        case_id=source["case_id"],
        topic=source["topic"],
        old_questions=len(old),
        questions=path,
        actions=[a["action_id"] for a in result["behavior_guidance"]["actions"]],
        request=request,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runtime", "sources", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--case", action="append")
    args = parser.parse_args()
    bridge = connect(PopulationScopedReleaseBridge.from_package_resources(args.runtime))
    count = Counter()
    with args.sources.open() as sources, args.out.open("w") as output:
        for line in sources:
            row = json.loads(line)
            if args.case and row["case_id"] not in args.case:
                continue
            try:
                record = replay(bridge, row)
            except Exception as exc:
                raise ValueError(row["case_id"]) from exc
            output.write(json.dumps(record, ensure_ascii=False) + "\n")
            count["sessions"] += 1
            count["questions_before"] += record["old_questions"]
            count["questions_after"] += len(record["questions"])
            count[record["request"]["mode"]] += 1
    print(dict(count))


if __name__ == "__main__":
    main()
