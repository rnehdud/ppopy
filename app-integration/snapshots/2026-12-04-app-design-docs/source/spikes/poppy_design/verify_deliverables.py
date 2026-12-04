"""Read-only checks for fixed engine evidence, source drift and local delivery links."""
from pathlib import Path
import hashlib
import json
import re
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from skin_engine.consumer_api import ConsumerAPIError, analyze_care_request

folder = ROOT / "docs/business/poppy_independent"
report_path = ROOT / "output/poppy_independent/deliverable_verification.json"
docs = list(folder.glob("*.md")) + [ROOT / "docs/product/poppy_design/audit_and_handoff.md", ROOT / "spikes/poppy_design/README.md"]
required = ["README.md", "messaging.md", "faq_support.md", "competitor_comparison.md", "content.md", "demo_and_research.md"]
failures = [f"Missing {name}" for name in required if not (folder / name).is_file()]
links = 0
for doc in docs:
    for target in re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", doc.read_text()):
        if target.startswith(("https://", "http://", "#")):
            continue
        path = unquote(target.strip("<>").split("#")[0])
        if path and (doc.parent / path).resolve() != report_path and not (doc.parent / path).exists():
            failures.append(f"Broken link {doc.relative_to(ROOT)} → {target}")
        links += 1
fixtures = json.loads((ROOT / "spikes/poppy_design/cases.json").read_text())
catalog = json.loads((ROOT / "tests/fixtures/consumer_api_catalog.json").read_text())
for case in fixtures["cases"]:
    try:
        response = analyze_care_request(case["request"], catalog=catalog)
    except ConsumerAPIError as exc:
        if case["response"] is not None or exc.code != case["error"]["code"] or exc.status != case["error"]["status"]:
            failures.append(f"Engine abstention drift {case['id']}")
    else:
        if response != case["response"]:
            failures.append(f"Engine response drift {case['id']}")
        palette = next(s for s in response["result"]["sections"] if s["type"] == "ingredient_plan")
        if len(palette["items"]) != 6:
            failures.append(f"Incomplete palette {case['id']}")
snapshot = json.loads((ROOT / "docs/product/poppy_design/source_snapshot.json").read_text())
drift = []
for relative, digest in snapshot["source_sha256"].items():
    path = ROOT / relative if relative != "cases.json" else ROOT / "spikes/poppy_design/cases.json"
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        drift.append(relative)
if drift:
    failures.append(f"Reference drift requires review: {drift}")
report = {"checked_date": "2026-10-09", "result": "FAIL" if failures else "PASS", "local_links_checked": links, "fixed_cases_replayed": len(fixtures["cases"]), "reference_hashes_checked": len(snapshot["source_sha256"]), "source_drift": drift, "failures": failures, "does_not_confirm": ["actual owner verification", "production readiness", "customer validation"]}
report_path.parent.mkdir(parents=True, exist_ok=True)
report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
print(json.dumps(report, ensure_ascii=False, indent=2))
raise SystemExit(bool(failures))
