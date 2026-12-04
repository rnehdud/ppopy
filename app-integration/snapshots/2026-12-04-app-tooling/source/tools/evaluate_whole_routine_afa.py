"""Compare actual local development policies with the same synthetic answer bank.
Run from the repo root. Writes only to the explicit output path."""
import argparse
import json
import math
import platform
import statistics
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from skin_engine.dev_afa.decision import RoutineDecision, TOPICS, observation
from skin_engine.dev_afa.whole import prepare, select, POLICY
from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.kb_preview.app_store import DevelopmentStore
from skin_engine.kb_preview.behavior_guidance_v1 import project

IDS=["CLN-0001","official-lead-celimax-52","official-lead-celimax-65"]
SCOPE="r1~morning"
# Outcome criteria are declared independently of the observed traces. Hold = no
# actionable supported adjustment to this concern, not diagnostic uncertainty in general.
CHANGE={"context.concern":"recent_breakout","context.discomfort":"current"}
CASES=[
 ("new_product", CHANGE, {"safety":"ordinary","change":"new"},"separate_new_changes"),
 ("frequency_only", CHANGE, {"safety":"ordinary","change":"frequency"},"compare_frequency_to_label"),
 ("cannot_recall", CHANGE, {"safety":"ordinary","change":"unknown"},None),
 ("needs_individual_review", CHANGE, {"safety":"exception"},None),
 ("prior_instruction", {**CHANGE,"uses.r2~morning.instruction":"individual_plan"},{},None),
 ("gear_confirmed", CHANGE, {"safety":"ordinary","change":"gear","gear":"yes"},"manage_contact"),
 ("gear_not_confirmed", CHANGE, {"safety":"ordinary","change":"gear","gear":"no"},None),
 ("skip", CHANGE, {"safety":"skipped"},None),
 ("rubbing", {"context.concern":"friction","context.discomfort":"none"},
  {"method.friction":"strong","context.ordinary_cleansing":"ordinary","method.drying":"pat_gently"},"reduce_rubbing"),
 ("known_outdoor_exposure",{"context.concern":"none","context.discomfort":"none","observations.r3~morning.sun.outdoor_time":"prolonged"},
  {"sun.reapplication":"none","context.ordinary_sunscreen":"ordinary"},"reapply_after_outdoor_time"),
 ("outdoor_exposure",{"context.concern":"none","context.discomfort":"none"},
  {"sun.outdoor_time":"prolonged","sun.reapplication":"none","context.ordinary_sunscreen":"ordinary"},"reapply_after_outdoor_time"),
]
def portfolio(ids):
    return {"version":"1.2.0","products":[dict(id=i,name=i,frequency="7") for i in ids],
            "periods":{"am":list(ids),"pm":ids[:2]}}
def setup(bridge,path,fields):
    store=DevelopmentStore(path,bridge,choice_only=True,afa_enabled=True)
    token=store.login("developer-a")["token"]
    call=lambda route,**p:store.call(token,route,p)
    call("portfolio/save",portfolio=portfolio(IDS),expectedRevision=0)
    doc=call("onboarding/confirm",input=call("onboarding/draft"))
    if fields:doc=call("onboarding/edit",input=doc,changes=fields)
    return call,doc

def reply(bank,field,choices):
    v=bank.get(field,"unknown")
    return v if v in choices else "unknown" if "unknown" in choices else "skip"

def trajectory(bridge,fields,bank,whole,directory):
    call,d=setup(bridge,directory,fields)
    qs=[]; actions=[]; visible=[]; scope_refs={}
    if whole:
        out=call("afa/whole/open",draft_revision=d["revision"])
        while out["question"] and len(qs)<POLICY["budget"]:
            q=out["question"];key=q["id"];v=reply(bank,key.split("|")[-1],q["choices"])
            qs.append((key,v))
            out=call("afa/whole/answer",draft_revision=d["revision"],question=key,value=v,
                     revision=out["revision"],binding=out["binding"],request_id=str(len(qs)))
        actions=[a["id"] for a in out["decisions"]];scope_refs={a["id"]:a["target"] for a in out["decisions"]};visible=[a["text"] for a in out["decisions"]]
        reason=out["reason"]
    else:
        out=call("onboarding/evaluate",input=d)
        while out["questions"] and len(qs)<POLICY["budget"]:
            q=out["questions"][0];key=q["path"];field=key.split(".",2)[-1]
            v=reply(bank,field,q["options"]);qs.append((key,v))
            out=call("onboarding/answer",input=out["input"],changes={key:v})
        projected=project(out);actions=[a["action_id"] for a in projected];scope_refs={a["action_id"]:a["use_ids"][0] for a in projected}
        visible=[g["text"] for g in out["guidance"] if g["bucket"] in ("maintain","adjust") and any(
            r["card_id"] in g["rule_ids"] and r["text"]==g["text"] and r["comparison_status"]!="unknown" for r in out["results"])]
        prior=out.get("action_review")
        if prior:actions.append(prior["kind"]);visible.append(prior["body"])
        reason="budget" if out["questions"] else out["question_stop_reason"]
    return dict(questions=qs,actions=actions,scopes=scope_refs,text=visible,reason=reason,
                duplicates=len(qs)-len(set(k for k,_ in qs)))

# Minimum observations for these synthetic endpoints, declared separately from
# planner branches. An auditor can inspect raw questions, scopes and displayed copy.
REQUIRED={
    "separate_new_changes":{"change":"new","safety":"ordinary"},
    "compare_frequency_to_label":{"change":"frequency","safety":"ordinary"},
    "manage_contact":{"change":"gear","gear":"yes","safety":"ordinary"},
    "reduce_rubbing":{"method.friction":"strong"},
    "reapply_after_outdoor_time":{"sun.outdoor_time":"prolonged","sun.reapplication":"none"},
}
def audit(r,target,initial):
    early=[];other=[]
    for a in r["actions"]:
        if a not in REQUIRED:
            other.append(a); continue
        scope=r["scopes"][a]
        observed={**initial,**dict(r["questions"])}
        for key,v in REQUIRED[a].items():
            if key not in observed and scope:
                obs=observed.get("observations."+scope+"."+key,observed.get(scope+"|"+key))
            else:obs=observed.get(key)
            if obs!=v:
                early.append(a);break
    if early:status="premature"
    elif target in r["actions"]:status="supported"
    elif target:status="avoidable_hold"
    elif r["actions"]:status="review_extra_action"
    else:status="valid_hold"
    return dict(outcome=status,premature_actions=early,ungraded_actions=other)
def http_bench(bridge,repeats):
    from threading import Thread
    from urllib.request import build_opener, ProxyHandler, Request
    from skin_engine.kb_preview.app_server import make_server
    opener=build_opener(ProxyHandler({}))
    rows=[]
    with TemporaryDirectory() as tmp:
        server=make_server(0,tmp,choice_only=True,afa_enabled=True)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        root=f"http://127.0.0.1:{server.server_port}/api/kb-app/"
        try:
            with opener.open(root+"bootstrap",timeout=10) as r:csrf=json.load(r)["csrf"]
            headers={"Content-Type":"application/json","X-KB-Token":csrf}
            def call(route,**p):
                req=Request(root+route,data=json.dumps(p).encode(),headers=headers)
                with opener.open(req,timeout=10) as r:return json.load(r)
            headers["X-Dev-Session"]=call("login",account="developer-a")["token"]
            more=[p["id"] for p in bridge.engine.catalog.values() if p["id"] not in IDS and "cleanser" in p["roles"]]
            for revision,n in enumerate((1,3,6,12)):
                call("portfolio/save",portfolio=portfolio((IDS+more)[:n]),expectedRevision=revision)
                d=call("onboarding/confirm",input=call("onboarding/draft"))
                d=call("onboarding/edit",input=d,changes={"context.goal":"detail","context.discomfort":"none"})
                times=[];fb=0
                for idx in range(repeats+1):
                    t=perf_counter_ns();out=call("afa/whole/open",draft_revision=d["revision"]);dt=(perf_counter_ns()-t)/1e6
                    if idx:times.append(dt);fb+=out["audit"]["fallback"]
                rows.append(dict(products=n,runs=repeats,fallbacks=fb,
                    http_ms_p50_p95=[round(statistics.median(times),3),round(sorted(times)[math.ceil(len(times)*.95)-1],3)]))
        finally:server.shutdown();thread.join();server.server_close()
    return rows

def bench(bridge,judges,repeats):
    more=[p["id"] for p in bridge.engine.catalog.values() if p["id"] not in IDS and "cleanser" in p["roles"]]
    report=[]
    for n in (1,3,6,12):
        d=bridge.confirm(bridge.from_portfolio(dict(revision=1,portfolio=portfolio((IDS+more)[:n]))))
        d=bridge.edit(d,{"context.goal":"detail","context.discomfort":"none"})
        times=[];totals=[];fallback=0
        for i in range(repeats+1):
            t0=perf_counter_ns()
            env=prepare(judges,bridge,d,date.today())
            t=perf_counter_ns()
            out=select(env,{},POLICY["budget"])
            dt=perf_counter_ns()
            if i:
                times.append((dt-t)/1e6);totals.append((dt-t0)/1e6);fallback+=out["audit"]["fallback"]
        def stats(a):return [round(statistics.median(a),3),round(sorted(a)[math.ceil(len(a)*.95)-1],3)]
        report.append(dict(products=n,uses=len(env["names"]),candidate_questions=out["audit"]["candidates"],
                           candidate_actions=out["audit"]["action_candidates"],runs=repeats,fallbacks=fallback,
                           select_ms_p50_p95=stats(times),prepare_select_ms_p50_p95=stats(totals)))
    return report

def main():
    parser=argparse.ArgumentParser();parser.add_argument("--output",type=Path,required=True);parser.add_argument("--repeats",type=int,default=50)
    args=parser.parse_args();b=AppBridge();judges={k:RoutineDecision(b,k) for k in TOPICS}
    rows=[]
    with TemporaryDirectory() as tmp:
        for name,ctx,bank,target in CASES:
            row=dict(case=name,target=target,input=ctx,oracle=bank)
            for label in ("legacy","whole"):
                r=trajectory(b,ctx,bank,label=="whole",Path(tmp)/name/label)
                r.update(audit(r,target,ctx))
                row[label]=r
            rows.append(row)
    result=dict(environment=[platform.platform(),platform.machine(),sys.version.split()[0]],budget=POLICY["budget"],
                cases=rows,benchmark=bench(b,judges,args.repeats),loopback_http=http_bench(b,args.repeats))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    for r in rows: print(r["case"],[(r[k]["outcome"],len(r[k]["questions"]),r[k]["actions"]) for k in ("legacy","whole")])
    print(result["benchmark"])
if __name__=="__main__":main()
