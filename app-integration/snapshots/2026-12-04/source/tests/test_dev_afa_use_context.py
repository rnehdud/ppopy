from datetime import date

import pytest

from skin_engine.dev_afa import use_context, whole
from skin_engine.dev_afa.decision import RoutineDecision, TOPICS, observation
from skin_engine.kb_preview.app_bridge import AppBridge


@pytest.fixture(scope="module")
def bridge():
    return AppBridge()


def routine(bridge, ids=("SYN-M","SYN-A","SYN-R"), discomfort="none"):
    p = dict(version="1.3.0", products=[dict(id=k,name=k,frequency="unknown") for k in ids],
             periods={"am":[],"pm":list(ids)},weekly_plans={k:dict(mode="weekdays",am=[],pm=[2,3]) for k in ids})
    d = bridge.confirm(bridge.from_portfolio(dict(revision=1,portfolio=p),date_key="2026-11-18"))
    d = bridge.edit(d,{"context.concern":"none","context.discomfort":discomfort})
    judges = {key:RoutineDecision(bridge,key) for key in TOPICS}
    e = whole.prepare(judges,bridge,d,date(2026,11,18),review_dryness=True)
    e["explore_unknowns"] = True
    data = use_context.context(bridge,d,p,e)
    data["day"] = "2026-11-18"
    return e,data


def turn(e,data,history,remaining,order="adaptive",stopped=False):
    answers = {k:observation(v,i+1) for i,(k,v) in enumerate(history)}
    return use_context.choose(e,data,answers,remaining,stopped,order)


def test_find_reviewed_pair_at_end_only_after_actual_same_area_use(bridge):
    extras = [pid for pid,p in bridge.engine.catalog.items() if "cleanser" in p["roles"]][:10]
    assert len(extras) == 10
    e,data = routine(bridge, [*extras,"SYN-A","SYN-R"])
    h = [("quality_product","none")]
    result = turn(e,data,h,3)
    pair = "r11~evening,r12~evening"
    assert result["question"]["id"] == "pair:"+pair
    assert result["audit"]["contrast"]["card"] == "B-G13" and not result["decisions"]
    assert turn(e,data,h+[("pair:"+pair,"apart")],2)["decisions"] == []
    mixed = h+[("pair:"+pair,"sequential")]
    assert not turn(e,data,mixed,1)["decisions"]
    assert turn(e,data,mixed+[("label:"+pair+":sequential","ordinary")],0)["decisions"][0]["target"] == pair


@pytest.mark.parametrize("value,reason", [("expired","quality_hold"),("pao","quality_hold"),
    ("color","quality_hold"),("old","budget"),("unknown","quality_unresolved")])
def test_quality_holds_require_scoped_positive_evidence(bridge,value,reason):
    e,data = routine(bridge)
    result = turn(e,data,[("quality_product","r2"),("quality_detail:r2",value)],0)
    assert result["reason"] == reason and not result["decisions"]
    if reason == "quality_hold":
        assert result["hold_evidence"]["target"]=="r2~evening" and result["hold_evidence"]["evidence"]


def test_one_question_left_and_stop_never_offer_an_unfinishable_pair(bridge):
    e,data=routine(bridge)
    assert turn(e,data,[],1)["question"]["id"] == "days_target"
    assert turn(e,data,[],4,stopped=True)["question"] is None
    assert turn(e,data,[],0)["question"] is None


def test_current_discomfort_takes_priority(bridge):
    e,data=routine(bridge,discomfort="current")
    assert turn(e,data,[],4)["question"]["id"] == "safety"
    out=turn(e,data,[("safety","exception")],3)
    assert out["question"] is None and not out["decisions"]


def test_product_in_other_session_cannot_become_pair_by_registration(bridge):
    e,data=routine(bridge)
    data["uses"]["r3~evening"]["session"]="morning"
    q=turn(e,data,[("quality_product","none")],3)["question"]
    assert q["id"] != "pair:r2~evening,r3~evening"


def test_frequency_discriminator_reaches_last_use_without_scanning_the_inventory(bridge):
    e,data=routine(bridge)
    history=[("quality_product","none"),("pair:r2~evening,r3~evening","apart")]
    assert turn(e,data,history,2)["question"]["id"]=="days_target"
    history.append(("days_target","r3~evening"))
    q=turn(e,data,history,1)["question"]
    assert q["id"]=="days:r3~evening" and "주 2일" in q["text"]
    result=turn(e,data,history+[(q["id"],"1")],0)
    assert [(d["id"],d["target"]) for d in result["decisions"]]==[("review_actual_frequency","r3~evening")]


def test_inactive_today_weekly_slot_remains_a_question_address(bridge):
    p=dict(version="1.3.0", products=[dict(id="SYN-R",name="테스트",frequency="unknown")],
           periods={"am":[],"pm":["SYN-R"]},weekly_plans={"SYN-R":dict(mode="weekdays",am=[],pm=[1,5])})
    doc=bridge.confirm(bridge.from_portfolio(dict(revision=1,portfolio=p),date_key="2026-11-18"))
    assert doc["rows"][0]["schedule"]=="not_used"
    judges={k:RoutineDecision(bridge,k) for k in TOPICS}
    env=whole.prepare(judges,bridge,doc,date(2026,11,18),review_dryness=True)
    data=use_context.context(bridge,doc,p,env)
    assert data["counts"]=={"r1~evening":2}
    assert "r1~evening" in env["names"]


def test_vitamin_c_acid_pair_reaches_afa_with_manufacturer_source(bridge):
    e,data = routine(bridge, ("SYN-C", "SYN-A"))
    pair="r1~evening,r2~evening"
    history=[("quality_product","none")]
    offered=turn(e,data,history,3)
    assert offered['question']['id']=='pair:'+pair
    assert offered['audit']['contrast']['card']=='B-G18'
    assert not turn(e,data,history+[("pair:"+pair,"apart")],2)['decisions']
    confirmed=history+[("pair:"+pair,"sequential"),("label:"+pair+":sequential","ordinary")]
    assert turn(e,data,confirmed,0)['decisions']
