import {RecommendationGuidance} from "./RecommendationGuidance";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,render,screen} from "@testing-library/react";
import {asDisplay,type MemberKbClient} from "./memberKbReview";
import {acceptPlanReceipt} from "./recommendationPlan";
import MemberKbPanel from "./MemberKbPanel";
import fixture from "../../tests/fixtures/recommendation/plan-display.json";
afterEach(cleanup);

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

it("groups missing conditions in the current saved recommendation format",()=>{
 const plan=asDisplay(fixture).recommendation!;
 const unresolved=["아침","저녁"].flatMap(period=>["보습감과 사용량","세안 후 보습 시점"].map(item=>`독도 로션 · ${period}의 ${item}은 확인되지 않은 조건이 있어 일부 안내를 보류해요.`));
 render(<RecommendationGuidance plan={{...plan,core:{...plan.core,unresolved}}}/>);
 expect(screen.getByRole("heading",{name:"아직 확인하지 못한 점"})).toBeVisible();
 expect(screen.getAllByText("독도 로션")).toHaveLength(1);
 expect(screen.getAllByText("보습감과 사용량 / 세안 후 보습 시점")).toHaveLength(2);
});
