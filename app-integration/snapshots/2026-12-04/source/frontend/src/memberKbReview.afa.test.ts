import {describe,expect,it} from "vitest";
import {asDisplay,asTurn} from "./memberKbReview";

const display={schema:"poppy-kb-choice-result-v1",questions:[{path:"method",text:"어떻게 사용하나요?",options:["unknown"],labels:{unknown:"모름"}}],guidance:[],cards:[],action_review:null,
  behavior_guidance:{version:"poppy-behavior-guidance-v2",actions:[],unresolved_concerns:["확인한 범위에 한정돼요."]},
  afa_status:{version:"poppy-afa-public-v1",control:"STOP",stop_reason:"USER_REQUEST",judgment:"PARTIAL",all_required_resolved:false,all_target_resolved:false,plan_status:"NEEDS_INFO",assignments:[]}};

describe("AFA public result",()=>{
  it("accepts a partial user stop and keeps the questions, limits and correction controls",()=>{
    expect(asDisplay(display).afa_status?.judgment).toBe("PARTIAL");
    expect(asTurn({status:"ready",operation_ref:"sha256:"+"a".repeat(64),step:2,display,answer_controls:display.questions,action_controls:null}).answer_controls).toEqual(display.questions);
  });
  it("rejects an internal trace or an unrecognized public state",()=>{
    expect(()=>asDisplay({...display,afa_v5:{audit:{}}})).toThrow();
    expect(()=>asDisplay({...display,afa_status:{...display.afa_status,stop_reason:"MAYBE"}})).toThrow();
    expect(()=>asDisplay({...display,afa_status:{...display.afa_status,snapshot:{}}})).toThrow();
  });
  it("keeps the legacy display contract",()=>{
    const {afa_status:_,...legacy}=display;
    expect(asDisplay(legacy)).toEqual(legacy);
  });
});

it("validates execution planning separately from performance and internal trace",()=>{
  const plan={version:"poppy-afa-plan-v1",execution_observed:false,items:[{action_key:"moisture",text:"보습하기",placement:"NOW"}],unresolved:["축소 대안은 미확인"],burden_summary:"설계 부담"};
  expect(asDisplay({...display,afa_plan:plan}).afa_plan?.execution_observed).toBe(false);
  expect(()=>asDisplay({...display,afa_plan:{...plan,execution_observed:true}})).toThrow();
  expect(()=>asDisplay({...display,afa_plan:{...plan,audit:{}}})).toThrow();
  expect(()=>asDisplay({...display,afa_plan:{...plan,items:[{...plan.items[0],placement:"LATER"}]}})).toThrow();
});
