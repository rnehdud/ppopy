const object=(x:unknown):x is Record<string,unknown>=>x!==null&&typeof x==="object"&&!Array.isArray(x);

type Source={id:string;kind:string;title:string|null;url:string|null};
export type Recommendation={core:{schema:"poppy-recommendation-plan-v1";plan_id:string;plan_revision:string;
  termination:string|null;judgment:{status:string};unresolved:string[];
  items:{unit_id:string;action_id:string;core_text:string;scope_label:string;must_display:boolean;decision_status:string;
    execution_stage:"NOW"|"LATER"|"BLOCKED"|"DECLINED";target:unknown[];
    relations:{kind:string;action_key:string;review_ref:string}[]}[]};
  explanations:{unit_id:string;status:"TEMPLATE"|"GENERATED";text:string;sources:Source[]}[]};

export function validRecommendation(x:unknown):x is Recommendation{
  if(!object(x)||Object.keys(x).sort().join(",")!=="core,explanations"||!object(x.core))return false;
  const c=x.core;
  if(Object.keys(c).sort().join(",")!=="items,judgment,plan_id,plan_revision,schema,termination,unresolved"||
    c.schema!=="poppy-recommendation-plan-v1"||typeof c.plan_id!=="string"||!/^plan:[a-f0-9]{64}$/.test(c.plan_id)||
    typeof c.plan_revision!=="string"||!(/^[a-f0-9]{64}$/).test(c.plan_revision)||
    !(c.termination===null||typeof c.termination==="string")||!object(c.judgment)||typeof c.judgment.status!=="string"||
    !Array.isArray(c.unresolved)||!c.unresolved.every(v=>typeof v==="string")||!Array.isArray(c.items))return false;
  const ids=new Set<string>();
  for(const u of c.items){
    if(!object(u)||Object.keys(u).sort().join(",")!=="action_id,core_text,decision_status,execution_stage,must_display,relations,scope_label,target,unit_id"||
      ![u.unit_id,u.action_id,u.core_text,u.scope_label,u.decision_status].every(v=>typeof v==="string")||typeof u.must_display!=="boolean"||
      !["NOW","LATER","BLOCKED","DECLINED"].includes(String(u.execution_stage))||!Array.isArray(u.target)||!Array.isArray(u.relations)||
      !u.relations.every(r=>object(r)&&[r.kind,r.action_key,r.review_ref].every(v=>typeof v==="string")))return false;
    if(ids.has(String(u.unit_id)))return false;ids.add(String(u.unit_id));
  }
  const explained=new Set<string>();
  if(!Array.isArray(x.explanations)||x.explanations.length!==ids.size)return false;
  return x.explanations.every(e=>{
    if(!object(e)||Object.keys(e).sort().join(",")!=="sources,status,text,unit_id"||typeof e.unit_id!=="string"||
      !ids.has(e.unit_id)||explained.has(e.unit_id)||!["TEMPLATE","GENERATED"].includes(String(e.status))||typeof e.text!=="string"||
      !Array.isArray(e.sources)||!e.sources.every(s=>object(s)&&typeof s.id==="string"&&typeof s.kind==="string"&&
        (s.title===null||typeof s.title==="string")&&(s.url===null||typeof s.url==="string")))return false;
    explained.add(e.unit_id);return true;
  });
}

export type PlanReceipt={step:number;revision:string};
export function acceptPlanReceipt(previous:PlanReceipt|undefined,next:PlanReceipt):boolean{
  if(previous&&next.step<previous.step)return false;
  if(previous&&next.step===previous.step&&next.revision!==previous.revision)throw new Error("점검 결과의 버전이 달라 다시 확인해 주세요.");
  return true;
}
