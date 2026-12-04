import json
from pathlib import Path

from skin_engine import config_loader
from tools.catalog_source_audit import audit, classify


def test_oliveyoung_public_facts_are_owner_risk_accepted_with_controls() -> None:
    policy = config_loader.load("ingredient_source_policy")
    result = classify("https://www.oliveyoung.co.kr/store/goods/example", policy)
    rule = next(item for item in policy["source_rules"] if item["id"] == result["rule_id"])

    assert result["ingredient_source_type"] == "oliveyoung_public_factual"
    assert result["legal_source_status"] == "operator_risk_accepted"
    assert result["ingredient_status"] == "owner_verification_required"
    assert result["operational_use_status"] == "allowed_with_controls"
    assert result["new_commercial_master_ingestion_allowed"] is True
    assert rule["automated_collection_allowed"] is True
    assert "stop_on_rejection_signal" in rule["activation_requires"]


def test_legacy_oliveyoung_rows_remain_reverification_only_until_explicit_migration() -> None:
    policy = config_loader.load("ingredient_source_policy")
    result = classify(
        "https://www.oliveyoung.co.kr/store/goods/example",
        policy,
        {
            "ingredient_source_type": "legacy_oliveyoung",
            "legal_source_status": "legal_review_required",
            "ingredient_status": "reverify_required",
            "operational_use_status": "blocked_by_owner_policy",
        },
    )

    assert result["ingredient_source_type"] == "legacy_oliveyoung"
    assert result["legal_source_status"] == "legal_review_required"
    assert result["ingredient_status"] == "reverify_required"
    assert result["operational_use_status"] == "blocked_by_owner_policy"
    assert result["new_commercial_master_ingestion_allowed"] is False


def test_coupang_public_facts_are_owner_risk_accepted_with_controls() -> None:
    policy = config_loader.load("ingredient_source_policy")
    result = classify("https://www.coupang.com/vp/products/example", policy)
    rule = next(item for item in policy["source_rules"] if item["id"] == result["rule_id"])

    assert result["ingredient_source_type"] == "coupang_public_factual"
    assert result["legal_source_status"] == "operator_risk_accepted"
    assert rule["automated_collection_allowed"] is True
    assert result["new_commercial_master_ingestion_allowed"] is True
    assert "P0-H03_owner_risk_acceptance_recorded" in rule["activation_requires"]
    assert rule["allowed_query_keys"] == ["itemId", "vendorItemId"]
    assert rule["query_value_patterns"] == {
        "itemId": "^[0-9]{1,20}$",
        "vendorItemId": "^[0-9]{1,20}$",
    }


def test_final_source_policy_requires_recorded_owner_risk_acceptance_and_stop_controls() -> None:
    policy = config_loader.load("ingredient_source_policy")
    branch = policy["branching_policy"]
    official = next(item for item in policy["source_rules"] if item["id"] == "official_brand_public_factual")
    root = Path(__file__).resolve().parents[1]
    ledger = json.loads(
        (root / "docs" / "launch_evidence" / "ledger" / "legal_consultation_state.json").read_text(
            encoding="utf-8"
        )
    )

    assert branch["activation_state"] == "final_policy_active"
    assert branch["activated_at"] == "2026-09-03"
    assert ledger["P0-H03"]["consult_submitted_at"] == "2026-08-27"
    assert ledger["P0-H03"]["conditional_branch_activated_at"] == "2026-08-27"
    assert ledger["P0-H03"]["owner_residual_risk_accepted_at"] == "2026-09-03"
    assert official["new_commercial_master_ingestion_allowed"] is True
    assert official["operational_use_status"] == "allowed_with_controls"
    assert "recommendation_eligibility_kill_switch" in branch["required_controls"]
    assert "IP_block_circumvention" in branch["still_blocked"]
    assert branch["collection_limits"]["max_concurrency_per_domain"] == 1
    assert branch["collection_limits"]["minimum_interval_seconds"] >= 5
    assert branch["rollback"]["must_be_testable"] is True


def test_aestura_automation_rule_is_domain_and_product_query_scoped() -> None:
    policy = config_loader.load("ingredient_source_policy")
    rule = next(item for item in policy["source_rules"] if item["id"] == "aestura_official_public_factual")

    assert rule["automated_collection_allowed"] is True
    assert set(rule["match_domains"]) == {"aestura.com", "www.aestura.com", "m.aestura.com"}
    assert rule["allowed_query_keys"] == ["prdSeq"]
    assert rule["query_value_patterns"]["prdSeq"] == "^[0-9]{1,8}$"


def test_torriden_and_drg_rules_are_exact_domain_and_product_scoped() -> None:
    policy = config_loader.load("ingredient_source_policy")
    rules = {item["id"]: item for item in policy["source_rules"]}

    torriden = rules["torriden_official_public_factual"]
    assert set(torriden["match_domains"]) == {"torriden.com", "www.torriden.com"}
    assert torriden["allowed_query_keys"] == ["goodsNo"]
    assert torriden["query_value_patterns"]["goodsNo"] == "^[0-9]{1,10}$"

    drg = rules["drg_official_public_factual"]
    assert set(drg["match_domains"]) == {"dr-g.co.kr", "www.dr-g.co.kr"}
    assert drg["allowed_query_keys"] == []
    assert drg["query_value_patterns"] == {}

    ingredient_labels = policy["branching_policy"]["automation_runner"]["field_extraction"][
        "full_ingredients"
    ]["allowed_labels"]
    assert "주요성분" in ingredient_labels
    assert "화장품법에 따라 기재표시하여야 하는 모든성분" in ingredient_labels
    volume_labels = policy["branching_policy"]["automation_runner"]["field_extraction"][
        "volume_or_weight"
    ]["allowed_labels"]
    assert "용량 또는 중량" in volume_labels
    assert "용량 및 중량" in volume_labels


def test_cosrx_rule_allows_only_numeric_branduid() -> None:
    policy = config_loader.load("ingredient_source_policy")
    rule = next(item for item in policy["source_rules"] if item["id"] == "cosrx_official_public_factual")

    assert set(rule["match_domains"]) == {"cosrx.co.kr", "www.cosrx.co.kr", "m.cosrx.co.kr"}
    assert rule["allowed_query_keys"] == ["branduid"]
    assert rule["query_value_patterns"]["branduid"] == "^[0-9]{1,12}$"


def test_repository_catalog_source_audit_is_read_only_and_separates_beta35_from_legacy() -> None:
    root = Path(__file__).resolve().parents[1]
    input_path = root / "data" / "제품카탈로그_입력.xlsx"
    before = input_path.read_bytes()
    result = audit(input_path, config_loader.load("ingredient_source_policy"))

    assert result["product_count"] == 156
    assert result["owner_verified_count"] == 35
    assert result["counts"]["ingredient_source_type"] == {
        "legacy_oliveyoung": 121,
        "package_manual": 4,
        "retail_display_package_manual": 31,
    }
    assert result["counts"]["legal_source_status"] == {
        "legal_review_required": 121,
        "provisional": 35,
    }
    assert result["counts"]["operational_use_status"] == {
        "allowed": 4,
        "blocked_by_owner_policy": 121,
        "conditional_after_consult_submission": 31,
    }
    assert input_path.read_bytes() == before


def test_aihub_ocr_is_future_nonblocking_with_no_catalog_auto_write() -> None:
    config = config_loader.load("package_ocr_rnd")

    assert config["mvp_enabled"] is False
    assert config["blocks_G1_or_P2"] is False
    assert config["dataset_candidate"]["dataset_id"] == 633
    assert config["dataset_candidate"]["published_cosmetics_metric"]["value"] == 0.9522
    assert "catalog_auto_write" in config["do_not_implement_yet"]
    assert "ingredient_token_exact_match" in config["evaluation_kpis"]


def test_source_policy_values_match_catalog_schema_contract() -> None:
    policy = config_loader.load("ingredient_source_policy")
    schema = config_loader.load("product_catalog_schema")
    properties = schema["collections"]["products"]
    source_values = set(properties["ingredient_source_type"]["values"])
    legal_values = set(properties["legal_source_status"]["values"])
    operational_values = set(properties["operational_use_status"]["values"])

    for rule in policy["source_rules"]:
        assert rule["ingredient_source_type"] in source_values
        assert rule["legal_source_status"] in legal_values
        assert rule["operational_use_status"] in operational_values
        assert isinstance(rule["automated_collection_allowed"], bool)


def test_explicit_retail_display_package_source_is_not_misclassified_as_owned_package() -> None:
    from skin_engine.catalog_build import source_provenance_fields

    policy = config_loader.load("ingredient_source_policy")
    result = source_provenance_fields(
        {
            "ingredient_source_type": "retail_display_package_manual",
            "source_access_method": "package_photo",
            "collected_at": "2026-08-15",
        },
        ["정제수", "글리세린"],
        policy,
    )

    assert result["ingredient_source_type"] == "retail_display_package_manual"
    assert result["ingredient_status"] == "owner_verification_required"
    assert result["legal_source_status"] == "provisional"
    assert result["operational_use_status"] == "internal_review_only"


def test_source_priority_is_split_by_use_and_contract_sources_lead_master() -> None:
    policy = config_loader.load("ingredient_source_policy")
    priority = policy["source_priority_after_activation"]

    assert priority["session_analysis"][0] == "user_package_ocr"
    assert priority["catalog_master"][:2] == ["authorized_feed", "official_brand_partner"]
    assert priority["conflict_rule"]["signal"] == "catalog_version_differs"
    assert "version" in priority["constraints"]["direct_purchase_ocr"]


def test_manufacturer_name_has_no_quality_bonus() -> None:
    policy = config_loader.load("manufacturing_evidence")
    schema = config_loader.load("product_catalog_schema")

    assert policy["ranking_contract"]["manufacturer_name_weight"] == 0
    assert policy["ranking_contract"]["manufacturer_allowlist"] == []
    assert policy["ranking_contract"]["brand_or_group_reputation_input_allowed"] is False
    assert "kolmar_cosmax_or_other_name_bonus" in policy["prohibited"]
    assert schema["manufacturing_quality_policy"]["manufacturer_name_ranking_weight"] == 0


def test_scoped_manufacturing_preference_replaces_blanket_exclusion():
    policy = config_loader.load('manufacturing_evidence')
    contract = policy['ranking_contract']
    assert contract['manufacturer_preference_allowed'] is True
    assert contract['default_effect'] == 'scoped_evidence_secondary_comparison'
    assert contract['commercial_interest_weight'] == 0
    assert contract['quality_evidence_may_override_safety'] is False
    assert contract['unknown_evidence_effect'] == 'unknown_not_inferior_no_penalty'
    assert 'verified_by_automation' in policy['verification_policy']['allowed_verifiers']
    assert 'owner_verified' not in policy['required_fields']
    assert {'product_category','product_version_or_technology_link','supported_claim','limitations','source_sha256'} <= set(policy['required_fields'])
