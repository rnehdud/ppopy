import policy from "../../skin_engine/config/routine_weekly_schedule.json";
import {catalogRecords,canonicalRecord} from "./canonicalCatalog";
const roleLabels={roles:Object.fromEntries(Object.values(catalogRecords).filter(row=>row.scheduleRole).map(row=>[row.id,{...row.scheduleRole!,name:row.name}]))};
import type {ProductCandidate} from "./productCatalog";

type ScheduleRole = {name:string; role:string; ingredient:string; version:string};
export function scheduleRole(product: ProductCandidate) {
  const records: Record<string, ScheduleRole> = roleLabels.roles;
  const record = records[product.id];
  const source = product.matchSource ?? (product.evidenceStatus === "fixture_only" ? "manual" : "catalog");
  if (product.evidenceStatus === "fixture_only" || source !== "catalog" || !record ||
      (record.name !== product.name && !canonicalRecord({...product,option:undefined})) ||
      (product.provenanceHash && product.provenanceHash !== record.version)) return undefined;
  return record;
}

export function separateScheduleDays(current: ProductCandidate, products: ProductCandidate[], plans: WeeklyPlans) {
  const active = scheduleRole(current);
  if (!active) return [];
  return products.flatMap(other => {
    const role = scheduleRole(other);
    const plan = plans[other.id];
    if (!role || !plan || other.id === current.id || role.name === active.name || role.role === active.role) return [];
    const days = [...new Set([...plan.am, ...plan.pm])].sort((a,b)=>a-b);
    return days.length ? [{id:other.id, name:other.name, role:role.role, ingredient:role.ingredient, days}] : [];
  });
}

export function moveOffConflictingDays(plan: WeeklyPlan, blocked: Set<number>): WeeklyPlan | undefined {
  const available = policy.iso_weekdays.filter(day => !blocked.has(day));
  if (Math.max(plan.am.length, plan.pm.length) > available.length) return undefined;
  function move(scheduled: number[]) {
    const kept = scheduled.filter(day => !blocked.has(day));
    for (const original of scheduled.filter(day => blocked.has(day))) {
      const next = available.filter(day => !kept.includes(day))
        .sort((a,b) => (a-original+7)%7 - (b-original+7)%7)[0];
      kept.push(next);
    }
    return kept.sort((a,b)=>a-b);
  }
  return {mode:"weekdays", am:move(plan.am), pm:move(plan.pm)};
}

export type WeeklyPlan={mode:"daily"|"weekdays"|"as_needed"|"unset";am:number[];pm:number[]};
export type WeeklyPlans=Record<string,WeeklyPlan>;
const days=["월","화","수","목","금","토","일"];
export function validateWeeklyPlan(value:unknown):WeeklyPlan {
  if(!value||typeof value!=="object"||Array.isArray(value))throw Error("사용 일정을 확인해 주세요.");
  const p=value as WeeklyPlan;
  if(Object.keys(p).sort().join()!=="am,mode,pm"||!policy.modes.includes(p.mode))throw Error("사용 일정을 확인해 주세요.");
  for(const key of ["am","pm"] as const){
    if(!Array.isArray(p[key])||p[key].some(x=>!Number.isInteger(x)||!policy.iso_weekdays.includes(x))||new Set(p[key]).size!==p[key].length)throw Error("요일을 확인해 주세요.");
  }
  const count=p.am.length+p.pm.length;
  if((p.mode==="unset"||p.mode==="as_needed")&&count!==0)throw Error("사용 일정을 확인해 주세요.");
  if(p.mode==="weekdays"&&count===0)throw Error("사용할 요일을 골라 주세요.");
  if(p.mode==="daily"&&(!count||[p.am,p.pm].some(a=>a.length!==0&&a.length!==7)))throw Error("매일 사용할 시간을 골라 주세요.");
  return {mode:p.mode,am:[...p.am].sort((a,b)=>a-b),pm:[...p.pm].sort((a,b)=>a-b)};
}
const routineCalendar = new Intl.DateTimeFormat("en-CA",{timeZone:policy.timezone,year:"numeric",month:"2-digit",day:"2-digit"});
export function localRoutineDate(date=new Date()){
  const parts=routineCalendar.formatToParts(date);
  const get=(type:string)=>parts.find(p=>p.type===type)!.value;
  const key=`${get("year")}-${get("month")}-${get("day")}`;
  const weekday=((new Date(key+"T00:00:00Z").getUTCDay()+6)%7)+1;
  return {date:key,weekday,label:`${Number(get("month"))}월 ${Number(get("day"))}일 ${days[weekday-1]}요일`};
}
export function scheduledOn(plan:WeeklyPlan|undefined,period:"am"|"pm",date:Date){return !!plan&&plan[period].includes(localRoutineDate(date).weekday);}
export function weeklyCount(plan:WeeklyPlan){return plan.am.length+plan.pm.length;}
export function scheduleLabel(plan?:WeeklyPlan){
  if(!plan||plan.mode==="unset")return "사용 일정 설정";
  if(plan.mode==="as_needed")return "필요할 때";
  const period=plan.am.length&&plan.pm.length?"아침과 저녁":plan.am.length?"아침":"저녁";
  if(plan.mode==="daily")return `매일 ${period}`;
  const same=plan.am.join()===plan.pm.join();
  const labels=(values:number[])=>values.map(d=>days[d-1]).join(", ");
  const detail=same?`${labels(plan.am)} 아침과 저녁`:[plan.am.length?`${labels(plan.am)} 아침`:"",plan.pm.length?`${labels(plan.pm)} 저녁`:""].filter(Boolean).join(" / ");
  return `주 ${weeklyCount(plan)}회 ${detail}`;
}
export function distributeWeekly(count:number,period:"am"|"pm"|"both"):WeeklyPlan{
  const periods=period==="both"?["am","pm"] as const:[period];
  if(!Number.isInteger(count)||count<1||count>periods.length*7)throw Error("주간 횟수를 확인해 주세요.");
  const plan:WeeklyPlan={mode:"weekdays",am:[],pm:[]};
  for(let i=0;i<count;i++){
    const day=Math.floor(Math.floor(i/periods.length)*7/Math.ceil(count/periods.length))+1;
    plan[periods[i%periods.length]].push(day);
  }
  return validateWeeklyPlan(plan);
}
