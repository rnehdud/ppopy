from datetime import date
import pytest
from skin_engine.dev_afa.whole import development_bridge, prepare, select
from skin_engine.dev_afa.decision import RoutineDecision, TOPICS, observation
from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.kb_preview.app_store import Conflict,DevelopmentStore
from tools.evaluate_whole_routine_afa import setup,portfolio,IDS,CHANGE

@pytest.fixture(scope="module")
def bridge():return AppBridge()

def send(call,d,out,v,action="answer",key=None,id_=None):
    return call("afa/whole/"+action,draft_revision=d["revision"],binding=out["binding"],revision=out["revision"],
                request_id=id_ or str(out["revision"]),question=key or out["question"]["id"],value=v)

@pytest.mark.parametrize("bank,want",[
    (["ordinary","new"],"separate_new_changes"),(["ordinary","frequency"],"compare_frequency_to_label"),
    (["ordinary","gear","yes"],"manage_contact"),(["ordinary","gear","no"],None),(["ordinary","unknown"],None),
    (["ordinary","skipped"],None),(["exception"],None),(["conflicting"],None)])
def test_evidence_before_action(bridge,tmp_path,bank,want):
    call,d=setup(bridge,tmp_path,CHANGE);out=call("afa/whole/open",draft_revision=d["revision"])
    seen=[]
    for v in bank:
        assert out["kind"]=="ASK" and not out["decisions"]
        seen.append(out["question"]["id"]);out=send(call,d,out,v)
    assert len(set(seen))==len(seen)
    assert not out["question"]
    assert [a["id"] for a in out["decisions"]]==([want] if want else [])
    if want:
        dec=out["decisions"][0];assert set(dec["fields"])==set(seen)
        assert set(dec["evidence"])<=bridge.engine.legacy.sources.keys() and dec["evidence"]

def test_correction_removes_dependent_answer_idempotent_and_versioned(bridge,tmp_path):
    call,d=setup(bridge,tmp_path,CHANGE)
    start=call("afa/whole/open",draft_revision=d["revision"])
    safety=send(call,d,start,"ordinary")
    assert send(call,d,start,"ordinary")==safety
    with pytest.raises(Conflict):send(call,d,start,"exception")
    gear=send(call,d,safety,"gear")
    finished=send(call,d,gear,"yes")
    fixed=send(call,d,finished,"frequency","correct","change")
    assert fixed["spent"]==3
    assert {q["id"] for q in fixed["controls"]}=={"safety","change"}
    assert [a["id"] for a in fixed["decisions"]]==["compare_frequency_to_label"]
    asked=send(call,d,fixed,"gear","correct","change");assert asked["question"]["id"]=="gear"
    assert not send(call,d,asked,"unknown")["question"]
    changed=call("onboarding/edit",input=d,changes={"context.concern":"dryness"})
    with pytest.raises(Conflict):send(call,d,asked,"yes",id_="stale")
    assert not call("afa/whole/open",draft_revision=changed["revision"])["controls"]

def test_same_use_only_and_cached_scoped_answers(bridge,tmp_path):
    call,d=setup(bridge,tmp_path,{"context.concern":"friction","context.discomfort":"none"})
    base=dict(target="r1~morning",topic="cleansing",draft_revision=d["revision"])
    scoped=call("afa/open",**base)
    for key,value in [("friction","strong"),("context","ordinary")]:
        assert scoped["question"]["id"]==key
        scoped=call("afa/answer",**base,question=key,value=value,request_id=key,revision=scoped["revision"],binding=scoped["binding"])
    out=call("afa/whole/open",draft_revision=d["revision"])
    assert [(a["target"],a["id"]) for a in out["decisions"]]==[("r1~morning","reduce_rubbing")]
    assert not out["question"]

def test_scope_safety_limit_and_no_inventory_inference(bridge):
    judges={k:RoutineDecision(bridge,k) for k in TOPICS}
    p=portfolio(IDS);p['periods']['am'].remove(IDS[-1])
    doc=bridge.confirm(bridge.from_portfolio(dict(revision=1,portfolio=p)))
    doc=bridge.edit(doc,{"context.goal":"detail"})
    e=prepare(judges,bridge,doc,date.today())
    assert not any("r3~" in uid for uid in e["names"])
    out=select(e,{},4,limit=0);assert out["audit"]["fallback"] and out["question"] is None and out["reason"]=="bounded_hold"
    assert not select(e,{},0)["question"]
    assert not select(e,{},4,stopped=True)["question"]
    # An individual direction on an unrelated use cannot suppress a supported
    # adjustment to another confirmed use when no whole-routine safety hold applies.
    e["exceptions"]=["r2~morning"]
    a={f"r1~morning|{f}":observation(v,1) for f,v in [("method.friction","strong"),("context.ordinary_cleansing","ordinary")]}
    assert select(e,a,2)["decisions"][0]["target"]=="r1~morning"

def test_preference_only_when_it_selects_between_concrete_actions(bridge):
    bridge=development_bridge(bridge)
    judges={k:RoutineDecision(bridge,k) for k in TOPICS}
    d=bridge.confirm(bridge.from_portfolio(dict(revision=1,portfolio=portfolio(IDS))))
    d=bridge.edit(d,{"context.goal":"one_change","context.discomfort":"none"})
    e=prepare(judges,bridge,d,date.today())
    a={f"r1~morning|{f}":observation(v,1) for f,v in [("method.friction","strong"),("method.drying","rub"),("context.ordinary_cleansing","ordinary")]}
    # The drying token must be taken from the actual action contract.
    dry=next(r for r in judges["cleansing"].rules if r["id"]=="pat_dry")
    a["r1~morning|method.drying"]=observation(dry["when"]["method.drying"][0],1)
    out=select(e,a,2);assert out["reason"]=="feasibility"
    assert {v["id"] for v in out["decisions"]}=={"pat_dry","reduce_rubbing"}
    a[out["question"]["id"]]=observation("pat_dry",2)
    assert [v["id"] for v in select(e,a,1)["decisions"]]==["pat_dry"]

def test_off_and_other_account_isolated(bridge,tmp_path):
    store=DevelopmentStore(tmp_path,bridge,choice_only=True)
    with pytest.raises(ValueError):store.call(store.login("developer-b")["token"],"afa/whole/open",{})
    store=DevelopmentStore(tmp_path,bridge,choice_only=True,afa_enabled=True)
    with pytest.raises(Conflict):store.call(store.login("developer-b")["token"],"afa/whole/open",{"draft_revision":1})

@pytest.mark.parametrize("severity,question",[("severe_persistent",False),("recurrent",True)])
def test_eye_safety_precedes_generic_changes(bridge,tmp_path,severity,question):
    call,d=setup(bridge,tmp_path,{**CHANGE,"observations.r3~morning.skin.eye_stinging":severity})
    out=call("afa/whole/open",draft_revision=d["revision"])
    assert not out["decisions"]
    if question:
        assert out["question"]["cards"]==["B-P06"]
        out=send(call,d,out,"yes")
    assert out["reason"]=="safety" and any("안과" in t for t in out["withheld"])

def test_stop_after_known_exposure_action_without_sibling_question(bridge,tmp_path):
    call,d=setup(bridge,tmp_path,{"context.concern":"none","context.discomfort":"none",
                                 "observations.r3~morning.sun.outdoor_time":"prolonged"})
    out=call("afa/whole/open",draft_revision=d["revision"])
    for field,value in [("sun.reapplication","none"),("context.ordinary_sunscreen","ordinary")]:
        assert out["question"]["id"]=="r3~morning|"+field
        out=send(call,d,out,value)
    assert out["kind"]=="DECIDE" and out["question"] is None and out["decisions"][0]["id"]=="reapply_after_outdoor_time"

@pytest.mark.parametrize("answer",["none","unknown","skipped","declined","conflicting","not_applicable"])
def test_daylight_probe_does_not_expand_into_unrelated_habits(bridge,tmp_path,answer):
    call,d=setup(bridge,tmp_path,{"context.concern":"none","context.discomfort":"none"})
    out=call("afa/whole/open",draft_revision=d["revision"])
    assert out["question"]["id"]=="r3~morning|sun.outdoor_time"
    witness=out["audit"]["contrast"]
    assert witness["card"]=="B-P03" and witness["scope"]=="r3~morning"
    assert witness["actions"][0]!=witness["actions"][1]
    end=send(call,d,out,answer)
    assert end["question"] is None and not end["decisions"] and len(end["controls"])==1

def test_change_exposure_removes_unsupported_guidance(bridge,tmp_path):
    call,d=setup(bridge,tmp_path,{"context.concern":"none","context.discomfort":"none"})
    out=call("afa/whole/open",draft_revision=d["revision"])
    for value in ["prolonged","none","ordinary"]:
        assert out["audit"]["contrast"] and not out["decisions"]
        out=send(call,d,out,value)
    assert [a["id"] for a in out["decisions"]]==["reapply_after_outdoor_time"]
    out=send(call,d,out,"none","correct","r3~morning|sun.outdoor_time")
    assert not out["decisions"] and not out["question"]

@pytest.mark.parametrize("answer,want",[("exception",None),("skipped",None),("ordinary","keep_contextual_reapplication")])
def test_same_exposure_different_supported_endpoints(bridge,tmp_path,answer,want):
    call,d=setup(bridge,tmp_path,{"context.concern":"none","context.discomfort":"none"})
    out=call("afa/whole/open",draft_revision=d["revision"])
    for value in ["prolonged","matched_to_exposure_and_label",answer]:out=send(call,d,out,value)
    assert out["question"] is None and [x["id"] for x in out["decisions"]]==([want] if want else [])

def test_irrelevant_general_safety_question_cannot_release_held_scope(bridge,tmp_path):
    call,d=setup(bridge,tmp_path,{"context.concern":"dryness","context.discomfort":"current"})
    out=call("afa/whole/open",draft_revision=d["revision"])
    assert out["kind"]=="ABSTAIN" and not out["question"] and out["withheld"]

def test_candidate_needs_distinct_visible_action_not_just_status_or_id():
    from skin_engine.dev_afa.contrast import certify
    class SameAdvice:
        questions={"x":{"field":"x","choices":{"a":"A","b":"B"}}}
        card="same"
        def inspect(self,s):
            return {"decisions":[{"id":s["facts"]["x"]["value"],"text":"동일한 행동","evidence":["source"]}]}
    q={"id":"u|x"}
    assert certify(q,[(SameAdvice(),{"target":"u","facts":{}},"a",{"x":["a"]})],6)==(None,2,False)

@pytest.mark.parametrize("sun_position",[0,6,11])
def test_explicit_exposure_survives_large_routine_and_unrelated_supported_action(bridge,sun_position):
    judges={k:RoutineDecision(bridge,k) for k in TOPICS}
    ids=[p["id"] for p in bridge.engine.catalog.values() if "cleanser" in p["roles"]][:11]
    ids.insert(sun_position, IDS[2]);p=portfolio(ids);p["periods"]["pm"]=[]
    d=bridge.confirm(bridge.from_portfolio(dict(revision=1,portfolio=p)))
    uid=f"r{sun_position+1}~morning"
    e=prepare(judges,bridge,bridge.edit(d,{"context.concern":"none","context.discomfort":"none",
        }),date.today())
    other="r2~morning" if sun_position==0 else "r1~morning"
    known={uid+"|sun.outdoor_time":observation("prolonged",1),other+"|method.friction":observation("strong",1),
           other+"|context.ordinary_cleansing":observation("ordinary",2)}
    o=select(e,known,2)
    assert any(d["id"]=="reduce_rubbing" for d in o["decisions"])
    assert o["question"]["id"]==uid+"|sun.reapplication" and not o["audit"]["fallback"]

def test_whole_record_is_explicit_account_scoped_and_immutable(bridge,tmp_path):
    from skin_engine.kb_preview.app_store import Unauthorized
    call,d=setup(bridge,tmp_path,CHANGE)
    def save(out):
        return call("afa/whole/save",draft_revision=d["revision"],binding=out["binding"],revision=out["revision"])
    initial=call("afa/whole/open",draft_revision=d["revision"])
    with pytest.raises(Conflict):save(initial)
    ready=send(call,d,send(call,d,initial,"ordinary"),"new")
    assert not call("records/list")
    first=save(ready)
    assert save(ready)==first and len(call("records/list"))==1
    old=call("records/read",id=first["id"])
    assert old["result"]["decisions"]==ready["decisions"]
    fixed=send(call,d,ready,"frequency","correct","change")
    with pytest.raises(Conflict):save(ready)
    changed=save(fixed)
    assert changed!=first and len(call("records/list"))==2
    assert call("records/read",id=first["id"])==old
    assert call("records/read",id=changed["id"])["result"]["decisions"]==fixed["decisions"]
    store=DevelopmentStore(tmp_path,bridge,choice_only=True,afa_enabled=True)
    other=store.login("developer-b")["token"]
    assert store.call(other,"records/list",{})==[]
    with pytest.raises(Unauthorized):store.call(other,"records/read",first)
    with pytest.raises(Conflict):call("records/resume",id=first["id"])


def test_unknown_historic_frequency_keeps_actual_use_question_address(bridge):
    from datetime import date
    from skin_engine.dev_afa.whole import prepare,select
    from skin_engine.dev_afa.decision import RoutineDecision,TOPICS,observation
    d=bridge.draft([{'product_id':'SYN-M'}])
    d=bridge.edit(d,{'rows.r1.schedule':'both','rows.r1.frequency':'unknown',
                   'context.discomfort':'none','context.concern':'dryness','context.goal':'review'})
    d=bridge.confirm(d)
    judges={k:RoutineDecision(bridge,k) for k in TOPICS}
    env=prepare(judges,bridge,d,date.today(),review_dryness=True)
    result=select(env,{},4)
    assert result['question']['id'].startswith('actual_use:r1~')
    uid=result['question']['scope']
    result=select(env,{result['question']['id']:observation('no',1)},3)
    assert all(a.get('target')!=uid for a in result['decisions'])


def test_multiple_recent_changes_keep_two_supported_actions(bridge,tmp_path):
    call,d=setup(bridge,tmp_path,CHANGE)
    initial=call('afa/whole/open',draft_revision=d['revision'])
    safe=send(call,d,initial,'ordinary')
    multiple=send(call,d,safe,'multiple')
    assert multiple['question']['id']=='multiple_change'
    ready=send(call,d,multiple,'both')
    assert {a['id'] for a in ready['decisions']} >= {'separate_new_changes','compare_frequency_to_label'}


def test_one_change_keeps_two_products_with_same_action_id(bridge):
    from copy import deepcopy
    bridge=development_bridge(deepcopy(bridge))
    clone=deepcopy(bridge.engine.catalog['CLN-0002']);clone['id']='SYN-SECOND-CLEANSER'
    bridge.engine.catalog[clone['id']]=clone
    d=bridge.draft([{'product_id':'CLN-0002'},{'product_id':clone['id']}])
    d=bridge.edit(d,{**{f'rows.r{i}.{k}':v for i in (1,2) for k,v in {'schedule':'morning','frequency':'regular'}.items()},
        'context.discomfort':'none','context.goal':'one_change'})
    d=bridge.confirm(d)
    judges={k:RoutineDecision(bridge,k) for k in TOPICS}
    env=prepare(judges,bridge,d,date.today())
    answers={f'r{i}~morning|{f}':observation(v,1) for i in (1,2)
             for f,v in [('method.friction','strong'),('context.ordinary_cleansing','ordinary')]}
    result=select(env,answers,2)
    assert result['reason']=='feasibility'
    options=[k for k in result['question']['choices'] if k.startswith('reduce_rubbing')]
    assert len(options)==2 and len(set(options))==2
    answers[result['question']['id']]=observation(options[0],2)
    assert len(select(env,answers,1)['decisions'])==1


def test_unknown_frequency_needs_a_reachable_scoped_action(bridge):
    judges = {k:RoutineDecision(bridge,k) for k in TOPICS}
    doc = bridge.draft([{'product_id':'SYN-M'}])
    doc = bridge.confirm(bridge.edit(doc, {'rows.r1.schedule':'both','rows.r1.frequency':'unknown',
             'context.discomfort':'none','context.concern':'dryness','context.goal':'review'}))
    env = prepare(judges,bridge,doc,date.today(),review_dryness=True)
    env['explore_unknowns'] = True
    start = select(env,{},4)
    assert start['question']['id'].startswith('actual_use:') and not start['decisions']
    proof = start['audit']['contrast']
    assert proof['actions'][0] and not proof['actions'][1] and proof['if_also_confirmed']
    assert select(env,{},1)['question'] is None
    assert select(env,{},4,stopped=True)['question'] is None
    assert select(env,{},4,limit=0)['audit']['fallback']
    uid = start['question']['scope']
    use = {start['question']['id']:observation('yes',1)}
    followup = select(env,use,3)
    assert followup['question']['id'] == uid + '|moisturizing.after_wash_delay'
    assert not followup['decisions']
