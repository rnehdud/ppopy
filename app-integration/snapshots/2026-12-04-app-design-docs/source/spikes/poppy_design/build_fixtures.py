"""Generate fixed synthetic design cases with the existing engine; no runtime writes."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from skin_engine.consumer_api import ConsumerAPIError, analyze_care_request

HERE = Path(__file__).resolve().parent

def build():
    catalog = json.loads((ROOT / "tests/fixtures/consumer_api_catalog.json").read_text())
    request = {
        "schema_version": "0.1.0", "deployment_context": "synthetic_test",
        "product_context_status": "registered", "confirmed_current_product_ids": ["fixture-cream-01"],
        "care_priorities": [], "aggravating_answers": {},
        "survey": {"irritation_history": False, "current_actives": [], "retinoid_in_use": False,
                   "dermatology_treatment_status": "none", "tightness_dryness_score": 0},
    }
    cases = []
    for key, label, title, lead, factors in [
        ("keep", "추가 구매 없이 유지", "지금 제품을 먼저 살펴요", "장벽 보습 크림은 현재 계획의 일부를 충족해요. 추가 후보보다 확인할 정보를 먼저 봐요.", {}),
        ("adjust", "사용 방식 조정", "세안 방식을 먼저 살펴요", "잦은 세안과 세안 후 당김을 보고한 가상 사례예요. 제품을 늘리기 전에 사용 습관을 살펴봐요.", {"frequent_cleansing": True, "post_cleanse_tightness": True}),
    ]:
        payload = deepcopy(request)
        payload["aggravating_answers"] = factors
        response = analyze_care_request(payload, catalog)
        sections = {s["type"]: s for s in response["result"]["sections"]}
        assert len(sections["ingredient_plan"]["items"]) == 6
        assert sections["current_products"]["items"][0]["decision"] == "keep"
        assert sections["product_matches"]["outcome"]["reason_code"] == "no_better_candidate_than_current_products"
        assert sections["unmet_gaps"]["items"]  # uncertainty must remain visible
        if key == "adjust":
            assert sections["aggravating_factors"]["items"]
        cases.append({"id": key, "label": label, "title": title, "lead": lead,
                      "request": payload, "response": response, "error": None})
    payload = deepcopy(request)
    flow = json.loads((ROOT / "skin_engine/config/product_entry_flow.json").read_text())
    payload["routine_observation"] = {
        "version": flow["version"], "products": [{"product_id": "fixture-cream-01", "days_per_week": 7}],
        "discomfort": "unknown", "details": None,
    }
    try:
        analyze_care_request(payload, catalog)
    except ConsumerAPIError as exc:
        assert exc.code == "decision_abstained" and exc.status == 422
        error = {"code": exc.code, "status": exc.status, "message": str(exc)}
    else:
        raise AssertionError("unknown observation must abstain")
    cases.append({"id": "hold", "label": "정보 부족으로 판단 보류",
                  "title": "지금 정보로는 판단을 보류해요", "lead": "사용 후 불편감을 잘 모르겠다고 답한 예시예요. 제품 중단이나 안전하다는 결론을 만들지 않아요.",
                  "request": payload, "response": None, "error": error})
    questions = json.loads((ROOT / "skin_engine/config/miray_skin_state_questions.json").read_text())
    products = [{"id": e["product"]["product_id"], "name": e["product"]["name"],
                 "brand": e["product"]["brand"], "volume": e["product"]["volume_ml_primary"]}
                for e in catalog["products"]]
    value = {"scope": "fixed_synthetic_design_only", "cases": cases, "products": products,
             "questions": questions, "notice": "가상 예시 · 실제 입력·저장 없음"}
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    (HERE / "cases.json").write_text(text)
    (HERE / "cases.js").write_text("window.POPPY_CASES = " + text.rstrip() + ";\n")
    # Reference hashes document the snapshot used, not current production approval.
    paths = ["frontend/src/MirayWorkspace.tsx", "frontend/src/mirayWorkspace.css",
             "frontend/src/MiraySkinStateCheckin.tsx", "frontend/src/CareResult.tsx",
             "frontend/src/AppSettingsScreen.tsx", "frontend/src/AppRoutineResult.tsx",
             "skin_engine/config/app_freemium.json", "skin_engine/config/app_public_disclosure.json",
             "skin_engine/config/app_launch_operations.json", "skin_engine/config/miray_skin_state_questions.json",
             "skin_engine/config/product_entry_flow.json", "skin_engine/config/miray_navigation.json",
             "skin_engine/consumer_api.py", "tests/fixtures/consumer_api_catalog.json"]
    refs = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths}
    refs["cases.json"] = hashlib.sha256(text.encode()).hexdigest()
    dest = ROOT / "docs/product/poppy_design"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "source_snapshot.json").write_text(json.dumps({"checked_date": "2026-10-09", "scope": "design_reference",
        "fixture_warning": "Existing schema fixture flags are synthetic; no new owner verification was performed.",
        "source_sha256": refs}, ensure_ascii=False, indent=2) + "\n")
    print("Generated: 3 fixed cases; 2 complete engine palettes; 1 explicit 422 abstention; no source mutation")

if __name__ == "__main__":
    build()
