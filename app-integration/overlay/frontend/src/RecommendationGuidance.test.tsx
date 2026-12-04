import {afterEach,expect,it,vi} from "vitest";
import {cleanup,render,screen} from "@testing-library/react";
import {asDisplay,type MemberKbClient} from "./memberKbReview";
import {acceptPlanReceipt} from "./recommendationPlan";
import MemberKbPanel from "./MemberKbPanel";
import fixture from "../../tests/fixtures/recommendation/plan-display.json";
import {RecommendationGuidance} from "./RecommendationGuidance";
import {validRecommendation,type Recommendation} from "./recommendationPlan";
afterEach(cleanup);

function contextPlan():Recommendation{
  const plan=structuredClone(fixture.recommendation) as Recommendation;
  plan.core.items[0].execution_stage="LATER";
  plan.context={schema:"poppy-context-display-v2",groups:[{kind:"ALTERNATIVE",members:[
    {use_id:"a",label:"합성 보습 A · 아침",selected:true},{use_id:"b",label:"합성 보습 B · 아침",selected:false}]}],
    execution:plan.core.items.map((u,i)=>({unit_id:u.unit_id,selected:true,
      start_condition:i===0?"확인한 준비가 끝나면 시작해요.":null,reason:null}))};
  return plan;
}

it("shows alternatives and verified start conditions without exposing internal refs",()=>{
  const plan=contextPlan();expect(validRecommendation(plan)).toBe(true);
  render(<RecommendationGuidance plan={plan}/>);
  expect(screen.getByText("합성 보습 B · 아침 · 다른 선택지")).toBeInTheDocument();
  expect(screen.getByText("확인한 준비가 끝나면 시작해요.")).toBeInTheDocument();
  expect(screen.queryByText(plan.core.items[0].unit_id)).toBeNull();
});

it("rejects duplicate, foreign, private and malformed context bindings",()=>{
  const plan=contextPlan();
  plan.context!.execution[0].unit_id="foreign";expect(validRecommendation(plan)).toBe(false);
  const duplicate=contextPlan();duplicate.context!.execution[1]=duplicate.context!.execution[0];
  expect(validRecommendation(duplicate)).toBe(false);
  const privateValue=contextPlan();Object.assign(privateValue.context!,{facts:{private:true}});
  expect(validRecommendation(privateValue)).toBe(false);
  const bad=contextPlan();Object.assign(bad.context!.groups[0].members[0],{selected:"yes"});
  expect(validRecommendation(bad)).toBe(false);
});

it("renders the actual member result core once and keeps explanations separate",async()=>{
  const display=asDisplay(fixture),core=display.recommendation!.core;
  const client=vi.fn(async()=>({status:"completed",result:display})) as MemberKbClient;
  render(<MemberKbPanel initialHistory={"sha256:"+"a".repeat(64)} client={client} close={()=>{}} editRoutine={()=>{}}/>);
  await screen.findByRole("region",{name:"확인한 루틴 안내"});
  for(const text of new Set(core.items.map(u=>u.core_text))){
    expect(screen.getAllByText(text)).toHaveLength(core.items.filter(u=>u.core_text===text).length);
  }
  expect(screen.getAllByText("안내 이유와 근거")).toHaveLength(core.items.length);
  expect(screen.queryByText("TEMPLATE")).toBeNull();
});

it("rejects foreign explanation units and internal response fields",()=>{
  const bad=structuredClone(fixture);
  bad.recommendation.explanations[0].unit_id="foreign";
  expect(()=>asDisplay(bad)).toThrow();
  expect(()=>asDisplay({...fixture,afa_v5:{snapshot:{}}})).toThrow();
});

it("rejects late or mismatched plan revisions",()=>{
  expect(acceptPlanReceipt({step:3,revision:"new"},{step:2,revision:"old"})).toBe(false);
  expect(()=>acceptPlanReceipt({step:3,revision:"new"},{step:3,revision:"other"})).toThrow();
  expect(acceptPlanReceipt({step:3,revision:"new"},{step:4,revision:"latest"})).toBe(true);
});
