"""Run the v5/v12 routine check offline with a synthetic course fixture."""
import argparse
from datetime import date
import json
from pathlib import Path

from skin_engine.kb_preview.app_bridge import AppBridge, digest
from skin_engine.kb_preview.member_afa import _environment
from skin_engine.kb_preview.member_afa_clarity_v5 import edit, walk
from skin_engine.kb_preview.routine import RoutineEngine

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "afa" / "routine.json"


def start(fixture=FIXTURE):
    case = json.loads(Path(fixture).read_text(encoding="utf-8"))
    if case["kind"] != "synthetic_course_routine":
        raise ValueError("A synthetic course fixture is required")
    date.fromisoformat(case["day"])
    catalog = {}
    for item in case["uses"]:
        role = item["role"]
        if role not in ("cleanser", "moisturizer", "sunscreen"):
            raise ValueError("Unsupported fixture role")
        catalog[item["id"]] = {
            "id": item["id"], "name": item["name"], "roles": [role],
            "kind": "synthetic_fixture", "version": "course-1",
            "source": {"kind": "synthetic_course_fixture"}, "facts": {},
        }
    bridge = AppBridge(RoutineEngine(catalog=catalog))
    doc = bridge.draft([{"product_id": item["id"]} for item in case["uses"]])
    for row, item in zip(doc["rows"], case["uses"]):
        row["schedule"] = item["schedule"]
        row["frequency"] = "regular"
    context = case["context"]
    recent_change = context["concern"] == "recent_breakout"
    doc = bridge.confirm(doc)
    reported = {**context, "concern": "other" if recent_change else context["concern"]}
    doc = bridge.edit(doc, {"context." + key: value for key, value in reported.items()})
    doc["app_observations"] = {}
    doc["product_versions"] = {key: product["version"] for key, product in catalog.items()}
    doc["afa_review"] = {
        "version": "member-whole-afa-v12", "day": case["day"],
        "history": [], "recent_change_concern": recent_change,
    }
    return bridge, doc


def assess(bridge, doc):
    env = _environment(bridge, doc)
    result, controls, _ = walk(env, doc["afa_review"], doc=doc)
    if result["question"]:
        result["question"]["scope_label"] = env["names"].get(result["question"]["scope"])
    return result, controls


def choose(labels):
    keys = list(labels)
    while True:
        for i, key in enumerate(keys, 1):
            print(f"  {i}. {labels[key]}")
        answer = input("> ").strip()
        if answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]
        print("목록에서 번호를 골라 주세요.")


def save_session(path, doc, fixture_hash):
    checkpoint = {"schema": "course-afa-session-v1", "fixture": fixture_hash, "review": doc["afa_review"]}
    with path.open("x", encoding="utf-8") as stream:
        json.dump(checkpoint, stream, ensure_ascii=False, indent=2)


def restore(path, fixture_hash, doc):
    checkpoint = json.loads(path.read_text(encoding="utf-8"))
    if checkpoint.get("schema") != "course-afa-session-v1" or checkpoint.get("fixture") != fixture_hash:
        raise ValueError("The saved session requires its original synthetic fixture")
    doc["afa_review"] = checkpoint["review"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--interactive", action="store_true", help="직접 합성 사례에 답하기")
    parser.add_argument("--save", type=Path, metavar="NEW_FILE", help="종료할 때 새 파일로 합성 점검 저장")
    parser.add_argument("--resume", type=Path, metavar="FILE", help="저장한 합성 점검 이어가기")
    args = parser.parse_args()
    if args.save and args.save.exists():
        parser.error("--save requires a new file")
    bridge, doc = start(args.fixture)
    fixture_hash = digest(json.loads(args.fixture.read_text(encoding="utf-8")))
    if args.resume:
        restore(args.resume, fixture_hash, doc)
    print("뽀피 AFA v5 · 합성 루틴 연습")
    print(" / ".join(p["name"] for p in bridge.engine.catalog.values()))
    demo_answers = {"method.friction": "strong", "method.drying": "rubbing_strongly"}
    while True:
        result, controls = assess(bridge, doc)
        question = result["question"]
        if question:
            scope = question["scope_label"]
            print(f"{scope} · {question['text']}" if scope else question["text"])
            choices = question["choices"]
            if args.interactive:
                menu = {**choices, ":stop": "현재 답으로 점검 마치기"}
                if args.save:
                    menu[":exit"] = "진행 상태를 저장하고 나가기"
                answer = choose(menu)
                if answer == ":exit":
                    break
                if answer == ":stop":
                    doc = edit(bridge, doc, "afa.stop", "stop")
                    continue
            else:
                field = question["id"].split("|")[-1]
                answer = demo_answers.get(field, "ordinary" if "ordinary" in choices else "unknown")
                if answer not in choices:
                    raise ValueError(f"Update the synthetic answer for {question['id']}")
                print("  →", choices[answer])
            doc = edit(bridge, doc, question["id"], answer)
            continue

        print(f"점검 결과 · {result['judgment']['status']} · {result['stop_trigger']}")
        for action in result["decisions"]:
            print("•", action["text"])
        for reason in result["withheld"]:
            print("•", reason)
        if not args.interactive:
            break
        editable = {item["path"]: item for item in controls if item["path"] != "afa.stop"}
        print("결과에서 수정하거나 이어갈 항목을 선택하세요.")
        key = choose({":end": "종료", **{k: c["text"] for k, c in editable.items()}})
        if key == ":end":
            break
        doc = edit(bridge, doc, key, choose(editable[key]["labels"]))
    if args.save:
        save_session(args.save, doc, fixture_hash)
        print("저장:", args.save)


if __name__ == "__main__":
    main()
