import type {Recommendation} from "./recommendationPlan";

function sourceUrl(value:string|null){
  if(!value)return null;
  try{const u=new URL(value);return u.protocol==="https:"&&!u.username&&!u.password?u.href:null;}catch{return null;}
}

export function RecommendationGuidance({plan}:{plan:Recommendation}){
  const explanations=new Map(plan.explanations.map(e=>[e.unit_id,e]));
  const stopped=plan.core.termination==="USER_REQUEST";
  const execution=new Map(plan.context?.execution.map(e=>[e.unit_id,e])??[]);
  return <section aria-label="확인한 루틴 안내" className="kb-result-group">
    <h2 className="kb-result-title">현재 루틴 안내</h2>
    {stopped&&<p>여기까지 답한 내용으로 안내해요. 아직 확인하지 않은 부분은 아래에 남겨 두었어요.</p>}
    {plan.context?.groups.map((g,i)=><section key={i} aria-label="안내 관계">
      <h3>{g.kind==="ALTERNATIVE"?"이 중 선택한 방법으로 사용해요":"함께 사용하는 단계예요"}</h3>
      <ul>{g.members.map(m=><li key={m.use_id}>{m.label}{g.kind==="ALTERNATIVE"&&(m.selected?" · 이번 계획에 포함":" · 다른 선택지")}</li>)}</ul>
    </section>)}
    {(["NOW","LATER","BLOCKED","DECLINED"] as const).map(stage=>{
      const items=plan.core.items.filter(u=>u.execution_stage===stage);
      return items.length>0&&<section key={stage}><h3>{{NOW:"지금 할 일",LATER:"조건이 갖춰지면 할 일",BLOCKED:"지금 하기 어려운 일",DECLINED:"하지 않기로 한 일"}[stage]}</h3>
        {items.map(u=>{const e=explanations.get(u.unit_id);return <div className="kb-result-item" key={u.unit_id}>
          {u.scope_label&&<p className="kb-result-scope">{u.scope_label}</p>}
          <p className="kb-result-action"><strong>{u.core_text}</strong></p>
          {execution.get(u.unit_id)?.selected===false&&<p>이번 사용 계획에는 포함하지 않았어요.</p>}
          {execution.get(u.unit_id)?.reason&&<p>{execution.get(u.unit_id)!.reason}</p>}
          {stage==="LATER"&&<p>{execution.get(u.unit_id)?.start_condition??"시작 조건을 확인한 뒤 진행해 주세요."}</p>}
          {e&&<details><summary>안내 이유와 근거</summary><p>{e.text}</p>{e.sources.map(s=>{
            const href=sourceUrl(s.url);return <p key={s.id}>{href?<a href={href} target="_blank" rel="noopener noreferrer">{s.title??"참고 자료"}</a>:s.title??"제품 표시·사용 기준"}</p>;
          })}</details>}
        </div>;})}</section>;
    })}
    {plan.core.unresolved.length>0&&<section className="kb-result-check"><h3>추가로 확인할 점</h3>{plan.core.unresolved.map(t=><p key={t}>{t}</p>)}</section>}
    {!plan.core.items.length&&!plan.core.unresolved.length&&<p>확인한 내용만으로는 지금 루틴에서 바꿀 점을 정하기 어려워요.</p>}
  </section>;
}
