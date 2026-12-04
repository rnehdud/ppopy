from datetime import date

import pytest

from skin_engine.dev_afa import whole
from skin_engine.dev_afa.decision import RoutineDecision, TOPICS, observation
from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.member_sheet_catalog import connect

DRG = "SHEET-SUNSCREEN-SUN-0051-adb1c24a1bbd6b21"
SCINIC = "SHEET-SUNSCREEN-SUN-0039-a7ea4c8f4790c1dd"
ZEROID = "SHEET-SUNSCREEN-SUN-0005-0163f33d25d22b0a"
ROVECTIN = "SHEET-CLEANSER-CLN-0126-bf02d4174afa1ea3"
SENKA = "SHEET-CLEANSER-CLN-0002-693d9f2ac58c6a31"


@pytest.fixture(scope="module")
def runner():
    bridge = connect(AppBridge())
    judges = {k: RoutineDecision(bridge, k) for k in TOPICS}
    def run(suns, pm=(), discomfort="none"):
        items = [dict(id=k, name=bridge.engine.catalog[k]["name"], frequency="7") for k in (*suns, *pm)]
        portfolio = dict(version="1.2.0", products=items, periods=dict(am=list(suns), pm=list(pm)))
        doc = bridge.confirm(bridge.from_portfolio(dict(portfolio=portfolio, revision=1)))
        doc = bridge.edit(doc, {"context.concern":"friction", "context.discomfort":discomfort})
        env = whole.prepare(judges, bridge, doc, date(2026,11,19), review_removal=True)
        def play(*values):
            answers = {}
            for value in values:
                q = whole.select(env, answers, 4-len(answers))["question"]
                assert q and value in q["choices"]
                answers[q["id"]] = observation(value, len(answers)+1)
            return whole.select(env, answers, 4-len(answers))
        return play
    return run


@pytest.mark.parametrize("cleanser", [ROVECTIN, SENKA, None])
def test_actual_cleanser_independent_of_calendar(runner, cleanser):
    play = runner([DRG], [cleanser] if cleanser else [])
    assert play()["question"]["id"].startswith("removal_method:")
    water, = play("water")["decisions"]
    foam, = play("foam")["decisions"]
    assert water["id"] == "adjust_sun_removal" and "클렌징 밀크" in water["text"]
    assert foam["id"] == "keep_sun_removal" and "한 번" in foam["text"]
    assert play("milk")["question"]["id"].startswith("milk_directions:")
    assert play("milk","yes")["decisions"][0]["fields"]["actual_method"] == "milk_label"
    assert play("milk","unknown")["decisions"][0]["id"] == "review_sun_removal"
    assert play("unused")["decisions"] == []


def test_other_sunscreen_condition_and_same_actual_cleanser(runner):
    play = runner([SCINIC], [SENKA])
    assert play()["question"]["id"].startswith("removal_label:")
    assert play("unknown","foam")["decisions"][0]["fields"]["condition"] == "waterproof"
    assert "워터프루프" in play("unknown","water")["decisions"][0]["text"]
    assert play("unknown","resistant_label")["decisions"][0]["id"] == "keep_sun_removal"
    assert play("face_wash","foam")["decisions"][0]["id"] == "keep_sun_removal"
    assert play("special","foam")["decisions"][0]["id"] == "review_sun_removal"
    assert play("oil_required","oil")["decisions"][0]["id"] == "keep_sun_removal"
    assert play("oil_required","milk")["decisions"][0]["id"] == "adjust_sun_removal"
    easy = runner([ZEROID])
    assert easy("unknown","water_rinse")["decisions"][0]["fields"]["condition"] == "easywash"
    assert easy("plain_water","water_rinse")["decisions"][0]["id"] == "keep_sun_removal"


def test_identify_one_of_multiple_before_binding_evidence(runner):
    play = runner([SCINIC,DRG])
    assert play()["question"]["id"] == "removal_product"
    assert play("r2~morning","water")["decisions"][0]["fields"]["sunscreen"] == DRG
    assert play("r1~morning","special","foam")["decisions"][0]["fields"]["sunscreen"] == SCINIC
    assert not play("unknown")["decisions"]


def test_no_verified_test_across_revisions_or_safety_hold(runner):
    from skin_engine.dev_afa.sun_removal import profile
    assert profile(dict(id=DRG,name="닥터지",version="another-version")) == ("unspecified",None)
    result = runner([DRG],discomfort="current")()
    assert not any(d["card"]=="B-I01" for d in result["decisions"])
    assert not (result["question"] or {}).get("id","").startswith("removal")


def test_case_six_replay_and_correction_with_old_member_review():
    from datetime import datetime, timezone
    import json
    from skin_engine.kb_preview import member_afa

    bridge = connect(AppBridge())
    cream = "SHEET-SKINCARE-CRM-0026-9ffeca51611015be"
    ids = [DRG, ROVECTIN, cream]
    catalog = bridge.engine.catalog
    p = {"version":"1.2.0", "products":[{"id":k,"name":catalog[k]["name"],"frequency":"7"} for k in ids],
         "periods":{"am":[DRG],"pm":[ROVECTIN,cream]}}
    doc = bridge.confirm(bridge.from_portfolio({"portfolio":p,"revision":1}))
    doc = bridge.edit(doc, {"context.discomfort":"none","context.concern":"other"})
    doc.update(catalog_sha256="test-catalog", product_versions={k:catalog[k]["version"] for k in ids})
    member_afa.begin(doc, datetime.now(timezone.utc), "recent_breakout")

    def display(review):
        return json.loads(member_afa.assess(bridge, review)["afa_display"])

    for key, answer in [("safety","ordinary"),("breakout_focus","unknown"),("breakout_contact","yes")]:
        assert display(doc)["questions"][0]["path"] == key
        doc = member_afa.edit(bridge, doc, key, answer)
    method = display(doc)["questions"][0]["path"]
    assert method.startswith("removal_method:")
    for answer, key in [("water","adjust_sun_removal"),("foam","keep_sun_removal"),
                        ("milk_label","keep_sun_removal"),("milk","review_sun_removal")]:
        doc = member_afa.edit(bridge, doc, method, answer)
        out = display(doc)
        assert not out["questions"] and len(doc["afa_review"]["history"]) == 4
        actions = out["behavior_guidance"]["actions"]
        assert [a["action_id"] for a in actions] == ["breakout_basic","manage_contact",key]
    old = dict(doc, afa_review={**doc["afa_review"], "version":member_afa.LABEL_VERSION,
                                "history":doc["afa_review"]["history"][:3]})
    assert "unchecked" in display(old)["questions"][0]["labels"]
    assert not display(member_afa.edit(bridge, old, "sunscreen_removal","unchecked"))["questions"]


def test_label_edit_discards_an_answer_no_longer_offered(tmp_path):
    from uuid import uuid4
    from skin_engine.kb_preview.app_store import DevelopmentStore

    bridge = connect(AppBridge())
    store = DevelopmentStore(tmp_path, bridge, choice_only=True, afa_enabled=True)
    token = store.login("developer-a")["token"]
    def call(route, **data):
        return store.call(token, route, data)
    call("portfolio/save", expectedRevision=0, portfolio=dict(version="1.2.0",
         products=[dict(id=SCINIC,name=bridge.engine.catalog[SCINIC]["name"],frequency="7")],
         periods=dict(am=[SCINIC],pm=[])))
    doc = call("onboarding/confirm", input=call("onboarding/draft"))
    doc = call("onboarding/edit", input=doc, changes={"context.concern":"friction","context.discomfort":"none"})
    args = dict(draft_revision=doc["revision"],routine_policy="adaptive")
    turn = call("afa/whole/open", **args)
    def submit(turn, question, value, op="answer"):
        return call("afa/whole/"+op, **args, binding=turn["binding"],revision=turn["revision"],
                    request_id=uuid4().hex,question=question,value=value)
    label = turn["question"]["id"]
    turn = submit(turn, label, "unknown")
    method = turn["question"]["id"]
    turn = submit(turn, method, "resistant_label")
    assert turn["decisions"][0]["id"] == "keep_sun_removal"
    changed = submit(turn, label, "oil_required", "correct")
    assert changed["question"]["id"] == method and "resistant_label" not in changed["question"]["choices"]
    assert not changed["decisions"] and len(changed["controls"]) == 1
