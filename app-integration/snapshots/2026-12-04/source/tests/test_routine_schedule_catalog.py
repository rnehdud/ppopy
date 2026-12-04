import pytest
from tools.build_routine_schedule_roles import project


@pytest.mark.parametrize("change", ["wash_off", "acid_only", "conflict", "unconfirmed", "rinse", "derivative"])
def test_catalog_does_not_turn_incidental_acids_or_uncertain_labels_into_exfoliants(change):
    raw = "정제수, 살리실릭애씨드"
    pid, version = "SHEET-TEST", "abc"
    name = "바하 각질관리 토너"
    source = {"raw_formula_as_reported": raw, "observations_by_tab":{"사람_추가정보":[
        {"data":{"표시사용법":"부드럽게 발라주세요", "추가정보근거URL":"https://example.test/label"}}]}}
    p = {"product_id":pid, "name":name, "category":"toner", "sheet_source":source}
    row = {"product":p, "ingredients_raw":[{"name_normalized":"살리실릭애씨드"}]}
    sheet = {"version":version, "status":"usable", "name":name, "text":raw}
    sheets = {pid+"-"+version:sheet}
    policy = {"ingredients":{"BHA":["살리실릭애씨드"],"AHA":["글라이콜릭애씨드"]}, "leave_on_labels":{}}
    assert project([row],sheets,policy)["roles"]
    if change == "wash_off":
        p["name"] = sheet["name"] = name+" 워시오프"
    elif change == "acid_only":
        p["name"] = sheet["name"] = "보습 토너"
    elif change == "rinse":
        source["observations_by_tab"]["사람_추가정보"][0]["data"]["표시사용법"] = "바른 뒤 헹구세요."
    elif change == "derivative":
        sheet["text"] = source["raw_formula_as_reported"] = "정제수, 카프릴로일살리실릭애씨드"
    else:
        sheet["status"] = change
    assert not project([row],sheets,policy)["roles"]
