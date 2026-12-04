import {UnresolvedContext} from "./MemberKbContext";
import type {Recommendation} from "./recommendationPlan";

function sourceUrl(value:string|null){
  if(!value)return null;
  try{const u=new URL(value);return u.protocol==="https:"&&!u.username&&!u.password?u.href:null;}catch{return null;}
}

export function RecommendationGuidance({plan}:{plan:Recommendation}){
  const explanations=new Map(plan.explanations.map(e=>[e.unit_id,e]));
  const stopped=plan.core.termination==="USER_REQUEST";
  return <section aria-label="확인한 루틴 안내" className="kb-result-group">
    <h2 className="kb-result-title">현재 루틴 안내</h2>
    {stopped&&<p>여기까지 답한 내용으로 안내해요. 아직 확인하지 않은 부분은 아래에 남겨 두었어요.</p>}
    {(["NOW","LATER","BLOCKED","DECLINED"] as const).map(stage=>{
      const items=plan.core.items.filter(u=>u.execution_stage===stage);
      return items.length>0&&<section key={stage}><h3>{{NOW:"지금 할 일",LATER:"조건이 갖춰지면 할 일",BLOCKED:"지금 하기 어려운 일",DECLINED:"하지 않기로 한 일"}[stage]}</h3>
        {items.map(u=>{const e=explanations.get(u.unit_id);return <div className="kb-result-item" key={u.unit_id}>
          {u.scope_label&&<p className="kb-result-scope">{u.scope_label}</p>}
          <p className="kb-result-action"><strong>{u.core_text}</strong></p>
          {stage==="LATER"&&<p>시작 조건을 확인한 뒤 진행해 주세요.</p>}
          {e&&<details><summary>안내 이유와 근거</summary><p>{e.text}</p>{e.sources.map(s=>{
            const href=sourceUrl(s.url);return <p key={s.id}>{href?<a href={href} target="_blank" rel="noopener noreferrer">{s.title??"참고 자료"}</a>:s.title??"제품 표시·사용 기준"}</p>;
          })}</details>}
        </div>;})}</section>;
    })}
    {plan.core.unresolved.length>0&&<UnresolvedContext entries={plan.core.unresolved}/>}
    {!plan.core.items.length&&!plan.core.unresolved.length&&<p>확인한 내용만으로는 지금 루틴에서 바꿀 점을 정하기 어려워요.</p>}
  </section>;
}
