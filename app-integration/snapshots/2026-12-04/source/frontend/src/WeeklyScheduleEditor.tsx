import {useId,useRef,useEffect,useState} from "react";
import {distributeWeekly,moveOffConflictingDays,localRoutineDate,scheduleLabel,validateWeeklyPlan,weeklyCount,type WeeklyPlan} from "./weeklySchedule";
import "./weeklySchedule.css";
export default function WeeklyScheduleEditor({productName,value,initialPeriod,activeRole,companions=[],disabled=false,onSave,onCancel}:{productName:string;value?:WeeklyPlan;initialPeriod?:string;activeRole?:{role:string;ingredient:string};companions?:{id:string;name:string;role:string;ingredient:string;days:number[]}[];disabled?:boolean;onSave(plan:WeeklyPlan):void;onCancel():void}){
  const [plan,setPlan]=useState<WeeklyPlan>(()=>value?structuredClone(value):{mode:"unset",am:[],pm:[]});
  const [period,setPeriod]=useState<"am"|"pm"|"both">(value?.am.length&&value?.pm.length?"both":value?.am.length?"am":value?.pm.length?"pm":(initialPeriod==="am"||initialPeriod==="both"?initialPeriod:"pm"));
  const [error,setError]=useState("");
  const id=useId(),heading=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{heading.current?.focus();},[]);
  const choosePeriod=(next:typeof period)=>{
    setPeriod(next);
    const days=plan.mode==="daily"?[1,2,3,4,5,6,7]:[...new Set([...plan.am,...plan.pm])].sort((a,b)=>a-b);
    setPlan({...plan,am:next!=="pm"?days:[],pm:next!=="am"?days:[]});
  };
  const toggle=(p:"am"|"pm",day:number)=>setPlan(old=>({...old,[p]:old[p].includes(day)?old[p].filter(d=>d!==day):[...old[p],day].sort((a,b)=>a-b)}));
  const plannedDays = [...new Set([...plan.am,...plan.pm])];
  const overlaps = companions.filter(other=>other.days.some(day=>plannedDays.includes(day)));
  const alternative = overlaps.length ? moveOffConflictingDays(plan, new Set(companions.flatMap(p=>p.days))) : undefined;
  const retinolOverlap = activeRole?.role === "레티놀" || overlaps.some(other=>other.role==="레티놀");
  return <section className="weekly-schedule-editor" aria-labelledby={id}>
    <h3 ref={heading} tabIndex={-1} id={id}>{productName} 사용 일정</h3>
    <fieldset disabled={disabled}><legend>반복 일정</legend>
      {([['daily','매일'],['weekdays','요일 정하기'],['as_needed','필요할 때'],['unset','아직 정하지 않음']] as const).map(([mode,label])=><label key={mode}><input type="radio" checked={plan.mode===mode} onChange={()=>{setError("");setPlan(mode==="daily"?{mode,am:period!=="pm"?[1,2,3,4,5,6,7]:[],pm:period!=="am"?[1,2,3,4,5,6,7]:[]}:{mode,am:[],pm:[]});}}/>{label}</label>)}
    </fieldset>
    {(plan.mode==="daily"||plan.mode==="weekdays")&&<fieldset disabled={disabled}><legend>사용하는 시간</legend>{(['am','pm','both'] as const).map(p=><label key={p}><input type="radio" checked={period===p} onChange={()=>choosePeriod(p)}/>{p==='am'?'아침':p==='pm'?'저녁':'아침과 저녁'}</label>)}</fieldset>}
    {plan.mode==="weekdays"&&<>
      <label>주간 사용 횟수<select aria-label="주간 사용 횟수" value={weeklyCount(plan)||""} onChange={e=>{setError("");setPlan(distributeWeekly(Number(e.target.value),period));}}><option value="" disabled>횟수로 요일 초안 만들기</option>{Array.from({length:period==="both"?14:7},(_,i)=>i+1).map(n=><option key={n} value={n}>{n}회</option>)}</select></label>
      <p>아침과 저녁을 각각 1회로 세어요. 요일은 직접 바꿀 수 있어요.</p>
      {(['am','pm'] as const).map(p=><fieldset disabled={disabled} key={p}><legend>{p==='am'?'아침':'저녁'} 요일</legend><div className="weekly-days">{['월','화','수','목','금','토','일'].map((day,i)=><button type="button" key={day} aria-label={`${day}요일 ${p==='am'?'아침':'저녁'}`} aria-pressed={plan[p].includes(i+1)} onClick={()=>toggle(p,i+1)}>{day}</button>)}</div></fieldset>)}
    </>}
    <p aria-live="polite">{scheduleLabel(plan)}</p>
    {(plan.am.length+plan.pm.length)>0&&<p>오늘 {localRoutineDate().label}부터 이 요일과 시간에 표시돼요.</p>}
    {overlaps.length>0&&<aside aria-live="polite"><strong>{retinolOverlap ? "레티놀과 각질관리 제품의 사용일이 겹쳐요" : "AHA와 BHA 각질관리 제품의 사용일이 겹쳐요"}</strong>
      {activeRole&&<p>이 제품 {activeRole.role} ({activeRole.ingredient})</p>}
      {overlaps.map(other=><p key={other.id}>{other.name} {other.role} ({other.ingredient}) {other.days.filter(day=>plannedDays.includes(day)).map(day=>["월","화","수","목","금","토","일"][day-1]).join(", ")}요일</p>)}
      <p>같은 부위에 바른다면 사용일을 나눌 수 있어요. 각 제품의 사용법과 따로 받은 진료 지시를 먼저 따라 주세요.</p>
      {alternative ? <button type="button" disabled={disabled} onClick={()=>{setPlan(alternative);setError("");}}>횟수 유지하고 요일 옮기기 {scheduleLabel(alternative)}</button>
        : <p>지금 횟수를 그대로 옮길 빈 요일이 부족해요. 사용 횟수나 다른 제품의 요일을 직접 조정할 수 있어요.</p>}
    </aside>}
    {error&&<p role="alert">{error}</p>}
    <button type="button" disabled={disabled} onClick={()=>{try{onSave(validateWeeklyPlan(plan));}catch(e){setError(e instanceof Error?e.message:'일정을 확인해 주세요.');}}}>사용 일정 저장</button>
    <button type="button" disabled={disabled} onClick={onCancel}>취소</button>
  </section>;
}
