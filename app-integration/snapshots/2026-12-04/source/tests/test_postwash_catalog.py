from copy import deepcopy

import pytest

from skin_engine.config_loader import load
from skin_engine.kb_preview.postwash_catalog import classify_catalog_cleanser, evaluate_catalog_episode
from skin_engine.member_sheet_catalog import catalog


LAYERLAB = "SHEET-CLEANSER-CLN-0315-022ac0403c75bc55"
ETUDE = "SHEET-CLEANSER-CLN-0165-1883bcd3128a5d04"
BEPLAIN = "SHEET-CLEANSER-CLN-0001-7d44501d01278e14"
SENKA = "SHEET-CLEANSER-CLN-0002-693d9f2ac58c6a31"


def ref(product):
    return {key: product[key] for key in ("id", "version")}


def comparison_episode(product):
    return {
        "product_ref": ref(product),
        "scope": {"safety_disposition": "ordinary_confirmed", "population_scope": "adult_face",
                  "confirmed_current_face_episode": True},
        "facts": {"skin.dryness_pattern": {"reported_phases": ["after_wash_before_leave_on"],
                                           "same_cleanser_recurrence": "reported_repeatedly"},
                  "method.friction": "gentle", "method.cleanser_contact_mode": "spread_then_rinse",
                  "constraints.decision_context": "requests_cleanser_comparison"},
    }


@pytest.mark.parametrize(("raw", "kind"), [
    ("Myristic Acid, Potassium Hydroxide", "possible_soap"),
    ("포타슘하이드록사이드, 글리세릴스테아레이트, 아이소프로필미리스테이트", "no_target_marker"),
    ("미리스틱애씨드, 살리실릭애씨드", "no_target_marker"),
    ("정제수, Potassium Myristate", "declared_soap"),
    ("소듐코코일글라이시네이트, 소듐라우로일글루타메이트 (10ppm)", "amino_acid"),
    ("티이에이-코코일글루타메이트", "amino_acid"),
    ("Sodium Cocoyl Sarcosinate", "amino_acid"),
    ("디소듐코코일글루타메이트", "amino_acid"),
    ("Potassium Hydroxide, Potassium Cocoyl Glycinate", "amino_acid"),
    ("포타슘라우레이트, 소듐코코일글루타메이트", "mixed_declared"),
    ("라우릭애씨드, 포타슘하이드록사이드, 포타슘코코일글리시네이트", "mixed_possible"),
    ("소듐코코일이세티오네이트, 다이소듐라우레스설포석시네이트, 소듐메틸코코일타우레이트, 코카미도프로필베타인, 글라이신", "no_target_marker"),
    ("피토스테릴/옥틸도데실라우로일글루타메이트, 테트라소듐글루타메이트다이아세테이트", "no_target_marker"),
    ("1,2-헥산다이올, Sodium Cocoyl Glycinate*", "amino_acid"),
    ("[폼] 정제수, 포타슘코코에이트 [밀크] 정제수, Sodium Cocoyl Glycinate", "unavailable"),
    ("정제수, 포타슘라우레이트; 크림: 정제수, 소듐라우로일글루타메이트", "unavailable"),
    ("Potassium Myristate, …", "unavailable"),
])
def test_label_markers(raw, kind):
    product = {**catalog()[0][SENKA], "ingredient_disclosure": {"text": raw}}
    profile = classify_catalog_cleanser(product, ref(product))
    assert profile["kind"] == kind
    assert all(match["raw"] in raw for match in profile["matches"])
    assert not {"ph", "irritation", "dominant_surfactant"} & profile.keys()


@pytest.mark.parametrize(("product_id", "expected"), [
    (SENKA, "possible_soap"), (LAYERLAB, "possible_soap"),
    (BEPLAIN, "amino_acid"), (ETUDE, "mixed_declared"),
])
def test_actual_catalog_versions(product_id, expected):
    product = catalog()[0][product_id]
    result = classify_catalog_cleanser(product, ref(product))
    assert result["kind"] == expected
    assert result["product_ref"] == ref(product)
    assert all(match["raw"] in product["ingredient_disclosure"]["text"] for match in result["matches"])


@pytest.mark.parametrize("change", [
    {"formula_status": "unconfirmed"}, {"formula_status": "shared_label"}, {"formula_status": "conflict"},
    {"formula_status": "missing"}, {"ingredient_disclosure": None}, {"category": "moisturizer"},
    {"kind": "user_report"}, {"id": "other"}, {"version": "different"},
])
def test_wrong_or_insufficient_product_evidence(change):
    known = catalog()[0][LAYERLAB]
    assert classify_catalog_cleanser({**known, **change}, ref(known))["kind"] == "unavailable"


def test_correcting_habit_safety_or_comparison_preference_recomputes_output():
    product = catalog()[0][LAYERLAB]
    episode = comparison_episode(product)
    result = evaluate_catalog_episode(episode)
    assert result["actions"] == ["offer_gentle_cleanser_comparison"]
    assert "아미노산계" in result["comparison_explanation"]
    assert result["formulation_evidence"]["kind"] == "possible_soap"
    assert result["candidate_fields"] == []
    assert result["product_ph"]["reported_text"] == "약알칼리성"
    episode["facts"]["method.friction"] = "strong"
    result = evaluate_catalog_episode(episode)
    assert result["actions"] == ["reduce_rubbing"] and "comparison_explanation" not in result
    episode["scope"]["safety_disposition"] = "hold"
    result = evaluate_catalog_episode(episode)
    assert result["status"] == "hold" and "formulation_evidence" not in result
    episode = comparison_episode(product)
    del episode["facts"]["constraints.decision_context"]
    result = evaluate_catalog_episode(episode)
    assert result["candidate_fields"] == ["constraints.decision_context"]
    assert "comparison_explanation" not in result


def test_formulation_does_not_override_product_ph_or_user_experience():
    etude = catalog()[0][ETUDE]
    episode = comparison_episode(etude)
    original = deepcopy(episode)
    result = evaluate_catalog_episode(episode)
    assert result["product_ph"]["reported_text"] == "약산성 5.5"
    assert "함께 표시" in result["comparison_explanation"]
    blocked = evaluate_catalog_episode(episode, products={ETUDE: {**etude, "formula_status": "conflict"}})
    assert blocked["actions"] == result["actions"] and "comparison_explanation" not in blocked
    assert blocked["product_ph"] == result["product_ph"]
    stale = evaluate_catalog_episode(episode, products={ETUDE: {**etude, "version": "changed"}})
    assert not stale["actions"] and stale["product_ph"] == {"state": "unknown"}
    assert episode == original


def test_catalog_base_vocabulary_keeps_three_distinct_families():
    classes = load("surfactant_classes")["classes"]
    for name, token in (("isethionate_anionic", "코코일이세치오네이트"),
                        ("taurate_anionic", "코코일타우레이트"),
                        ("sulfosuccinate_anionic", "설포석시네이트")):
        assert token in classes[name]["detection"]["contains"]
        assert token not in classes["amino_acid_anionic"]["detection"]["contains"]
