import AppStartupLoading from "./AppStartupLoading";
/**
 * Local design-review harness (2026-11-29).
 *
 * Renders the same MirayWorkspace that AppLaunchShell renders for the member
 * app (newNavigationEnabled), with in-memory synthetic stores. No network, no
 * real account, no engine call: every answer and result below is a synthetic
 * fixture shaped like the member wire contract, used only to review layout.
 * Query string selects a state: ?state=filled|empty|long|error|loading|plan
 */
import {StrictMode} from "react";
import {createRoot} from "react-dom/client";
import MirayWorkspace from "./MirayWorkspace";
import AppVisualFrame from "./AppVisualFrame";
import type {MirayPortfolio,MirayPortfolioStore} from "./mirayPortfolio";
import type {MemberKbClient} from "./memberKbReview";
import type {ProductCandidate} from "./productCatalog";
import "./nativeShell.css";

const state=new URLSearchParams(location.search).get("state")??"filled";
const base={evidence_status:"review_required" as const,match_source:"catalog" as const,frequency:"unknown",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null};
const cleanser={...base,id:"비플레인-260522",brand:"비플레인",name:"비플레인 녹두 약산성 클렌징폼 160ml 더블 기획",option:"폼 · 160mL",category:"cleanser" as const};
const ampoule={...base,id:"웰라쥬-히알루로닉블루100앰플-01",brand:"웰라쥬",name:"웰라쥬 리얼 히알루로닉 블루 100 앰플 100ml 기획 (+60ml 리필 + 수딩크림 30ml)",option:"액제 · 100mL",category:"serum" as const};
const lotion={...base,id:"라운드랩-161508",brand:"라운드랩",name:"라운드랩 1025 독도 로션 400ml",option:"로션제 · 400mL",category:"moisturizer" as const};
const retinol={...base,id:"SHEET-SKINCARE-CRM-0001-f6a12951a91dc2ce",brand:"코스알엑스",name:"코스알엑스 더 레티놀 0.3 크림",option:"크림 · 50mL",category:"moisturizer" as const};
const sun={...base,id:"라운드랩-171650",brand:"라운드랩",name:"라운드랩 자작나무 수분 선크림 50ml 더블 기획",option:"크림 · 50mL",category:"sunscreen" as const};
const all=[1,2,3,4,5,6,7];
const filled:MirayPortfolio={version:"1.3.0",morning_water_only:false,
  products:[cleanser,ampoule,lotion,retinol,sun],
  periods:{am:[cleanser.id,ampoule.id,lotion.id,sun.id],pm:[cleanser.id,ampoule.id,retinol.id,lotion.id]},
  weekly_plans:{[cleanser.id]:{mode:"daily",am:all,pm:all},[ampoule.id]:{mode:"daily",am:all,pm:all},
    [lotion.id]:{mode:"unset",am:[],pm:[]},[retinol.id]:{mode:"weekdays",am:[],pm:[1,3,5]},[sun.id]:{mode:"daily",am:all,pm:[]}}};
const empty:MirayPortfolio={version:"1.3.0",morning_water_only:false,products:[],periods:{am:[],pm:[]},weekly_plans:{}};
const longName={...base,id:"long-name-fixture",brand:"검토용",name:"검토용 아주긴이름의 저자극 약산성 수분 진정 시카 판테놀 세라마이드 장벽 크림 대용량 리필 포함 150ml",option:"크림 · 150mL",category:"moisturizer" as const};
const long:MirayPortfolio=structuredClone(filled);long.products.push(longName);long.periods.pm.push(longName.id);long.periods.am.splice(3,0,longName.id);long.weekly_plans![longName.id]={mode:"daily",am:all,pm:all};
let portfolio=structuredClone(state==="empty"?empty:state==="long"?long:filled),revision=3;
const wait=(ms:number)=>new Promise(r=>setTimeout(r,ms));
const store:MirayPortfolioStore={
  read:async()=>{if(state==="loading")await new Promise(()=>{});if(state==="error")throw Error("화장품 목록을 불러오지 못했어요.");await wait(60);return {revision,portfolio:structuredClone(portfolio)};},
  save:async(next,expected)=>{await wait(120);if(expected!==revision)throw Error("다른 기기에서 바뀌었어요.");portfolio=structuredClone(next);revision++;return {revision,portfolio:structuredClone(portfolio)};},
};
const catalog:ProductCandidate[]=[cleanser,ampoule,lotion,retinol,sun].map(p=>({id:p.id,brand:p.brand,name:p.name,option:p.option,evidenceStatus:"review_required",matchSource:"catalog",category:p.category} as ProductCandidate));
const memberCareClient={searchProducts:async(q:string)=>{await wait(150);const t=q.replace(/\s/g,"");return catalog.filter(p=>(p.brand+p.name).replace(/\s/g,"").includes(t));}};

// ---- synthetic member review wire (shape only; not engine output) ----
const hash="b".repeat(64),op=(c:string)=>"sha256:"+c.repeat(64);
const scope={version:"poppy-kb-signup-scope-v1",account_gate:"over_or_equal_14",source:"authenticated_signup_gate",separate_population_answer:false};
function draft(){
  const rows=portfolio.products.map((p,i)=>{
    const am=portfolio.periods.am.includes(p.id),pm=portfolio.periods.pm.includes(p.id);
    const stage={cleanser:"세정",serum:"세럼",moisturizer:"보습",sunscreen:"자외선차단"}[(p as {category?:string}).category??""]??"기타";
    const plan=portfolio.weekly_plans?.[p.id];
    return {id:"r"+(i+1),product_id:p.id,temporary_name:p.name,stage_label:stage,schedule:am&&pm?"both":am?"morning":pm?"evening":"unassigned",
      frequency:plan?.mode==="weekdays"?"occasional":plan?.mode==="daily"?"regular":"unknown",site:"face",order:i+1,
      period_orders:{...(am?{morning:portfolio.periods.am.indexOf(p.id)+1}:{}),...(pm?{evening:portfolio.periods.pm.indexOf(p.id)+1}:{})}};
  });
  return {portfolio_revision:revision,portfolio_fingerprint:hash,catalog_sha256:hash,morning_water_only:portfolio.morning_water_only,member_scope:scope,rows};
}
const uses=[{id:"r1~evening",product_id:cleanser.id,session:"evening",site:"face",temporary_name:cleanser.name},
  {id:"r3~morning",product_id:lotion.id,session:"morning",site:"face",temporary_name:lotion.name},
  {id:"r4~evening",product_id:retinol.id,session:"evening",site:"face",temporary_name:retinol.name}];
const questions=state==="clarity"?[{
  path:"state.face",text:"현재 얼굴 피부에 직접 느끼거나 보이는 상태는 무엇인가요?",
  options:["irritated","broken","bumps_only","none","unknown","skipped"],
  labels:{irritated:"따갑거나 가렵고 붉어지는 불편이 있어요",broken:"갈라지거나 벗겨져 상처 난 곳이 있어요",bumps_only:"올라온 것만 있고 이런 불편은 없어요",none:"해당하는 상태가 없어요"},
}]:[
  {path:"r1~evening|method.friction",text:"저녁에 세안할 때 얼굴을 어떻게 문지르나요?",options:["gentle","strong","unknown","skipped"],labels:{gentle:"손끝으로 가볍게",strong:"거품을 낸 뒤 힘주어 문질러요"}},
  {path:"r3~morning|use.amount",text:"아침에 독도 로션을 얼마나 바르나요?",options:["thin","normal","generous","unknown","skipped"],labels:{thin:"얇게 한 번",normal:"얼굴 전체에 한 번",generous:"두세 번 덧발라요"}},
];
const result={schema:"poppy-kb-choice-result-v1",action_review:null,questions:[],guidance:[],uses,
  cards:[{card:"B-C02",version:"0.6",status:"difference",text:"세안 마찰",sources:["S03"],scope:["r1~evening"],source_details:[{id:"S03",title:"세안 방법 참고 자료"}]}],
  behavior_guidance:{version:"poppy-behavior-guidance-v2",actions:[
    {action_id:"reduce_rubbing",bucket:"adjust",action:"세안할 때 문지르는 힘을 줄이고 거품으로 감싸듯 씻어 보세요.",observations:[{field:"method.friction",value:"strong",text:"세안할 때 힘주어 문지른다고 답했어요."}],use_ids:["r1~evening"],card_ids:["B-C02"],source_ids:["S03"],kb_version:"0.6"},
    {action_id:"keep_moisture",bucket:"maintain",action:"아침 보습은 지금처럼 얼굴 전체에 한 번 발라 주세요.",observations:[{field:"use.amount",value:"normal",text:"얼굴 전체에 한 번 바른다고 답했어요."}],use_ids:["r3~morning"],card_ids:[],source_ids:[],kb_version:"0.6"},
  ],unresolved_concerns:state==="clarity"?[
    ...["아침","저녁"].flatMap(time=>["보습감과 사용량","세안 후 보습 시점"].map(item=>`${lotion.name} · ${time}의 ${item}은 확인되지 않은 조건이 있어 일부 안내를 보류해요.`)),
    "아직 확인하지 못한 조건이 있어 이번 안내는 확인된 범위에 한정돼요.",
  ]:["레티놀 크림을 실제로 쓴 날은 이번 점검에서 확인하지 않았어요."]}};
let step=0;
const planFixture=state==="plan"?{
  afa_status:{version:"poppy-afa-public-v1",control:"STOP",stop_reason:"QUESTION_BUDGET_REACHED",judgment:"PARTIAL",all_required_resolved:false,all_target_resolved:false,plan_status:"PARTIAL",assignments:[]},
  afa_plan:{version:"poppy-afa-plan-v1",execution_observed:false,items:[
    {action_key:"deferred",text:"사용 조건을 확인한 뒤 추가 관리 시작",placement:"LATER",next_step_trigger_ref:"fixture:condition",delay_permission_ref:"fixture:permission"},
    {action_key:"blocked",text:"사용하기 어려운 제품의 대안 확인",placement:"BLOCKED"},
  ],unresolved:["필수 조건이나 실행할 방법이 아직 확인되지 않은 부분이 있어요. 확인된 다른 안내는 함께 볼 수 있어요."],burden_summary:"합성 검토용 부담 설명"},
}:{};
const ready=(s:number)=>({operation_ref:op("a"),status:"ready",step:s,action_controls:null,
  answer_controls:questions.slice(0,s).map((q,i)=>({...q,current:["strong","normal"][i]})),
  display:{...(state==="clarity"&&s===0?{reused_context:[
    `이전 확인 (2026-11-29) · ${lotion.name} · 저녁 · 이 회차에서 보습제를 언제 바르나요? · 잘 모르겠어요`,
    `이전 확인 (2026-11-29) · ${lotion.name} · 아침 · 이 회차에서 보습제를 언제 바르나요? · 지금은 건너뛸게요`,
  ]}:{}),schema:"poppy-kb-choice-result-v1",action_review:null,guidance:[],cards:s>=questions.length?result.cards:[],questions:s<questions.length?[questions[s]]:[],...(s>=questions.length?{uses,behavior_guidance:result.behavior_guidance,...planFixture}:{})}});
const summaries={records:[
  {operation_ref:op("c"),collected_at:"2026-11-28T23:20:00+00:00",summary:{concern:"불편감 없음",routine:"아침·저녁",result:"세안 마찰 줄이기"}},
  {operation_ref:op("d"),collected_at:"2026-11-28T11:05:00+00:00",summary:{concern:"건조함",routine:"저녁",result:"보습 시점 확인"}},
  {operation_ref:op("e"),collected_at:"2026-11-20T12:40:00+00:00"},
],next_cursor:null};
const kb:MemberKbClient=Object.assign(async(_c:"read"|"intake",body:Record<string,unknown>)=>{
  await wait(200);
  switch(body.command){
    case "draft":return draft();
    case "active":return {records:[]};
    case "start":case "start_afa":step=0;return ready(0);
    case "answer":step=Math.min(step+1,questions.length);return ready(step);
    case "finish":return {status:"completed",result};
    case "list_summaries":return summaries;
    case "read":return {status:"completed",result};
    case "latest_summary":return {records:[summaries.records[0]]};
    case "cancel":return {status:"cancelled"};
    default:throw Error("검토용 응답이 없는 요청이에요: "+String(body.command));
  }
},{latestSummary:async()=>({records:[summaries.records[0]]})});

const settings=<main className="miray-main"><h1>마이</h1><p>계정·동의 화면은 별도 캡처로 확인해요.</p></main>;
createRoot(document.getElementById("root")!).render(<StrictMode><AppVisualFrame>
  {state==="startup"?<AppStartupLoading/>:<MirayWorkspace settings={settings} portfolioStore={store} memberCareClient={memberCareClient as never}
    memberKbClient={kb} sensitiveConsentVerified historyStorageConsented localFirstReads/>}
</AppVisualFrame></StrictMode>);
