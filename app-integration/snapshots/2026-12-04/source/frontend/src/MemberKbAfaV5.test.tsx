import {act,fireEvent,render,screen} from "@testing-library/react";
import {expect,it,vi} from "vitest";
import MemberKbPanel from "./MemberKbPanel";
import type {MemberKbClient} from "./memberKbReview";
import {consumerBodyText} from "./memberKbPresentation";

it("ends v5 acquisition explicitly and preserves the partial result for saving",async()=>{
  const hash="b".repeat(64),op="sha256:"+"a".repeat(64);
  const draft={member_scope:{version:"poppy-kb-signup-scope-v1",account_gate:"over_or_equal_14",source:"authenticated_signup_gate",separate_population_answer:false},
    portfolio_revision:1,portfolio_fingerprint:hash,catalog_sha256:hash,morning_water_only:false,
    rows:[{id:"r1",product_id:"fixture",temporary_name:"합성 세정제",stage_label:"세정",schedule:"both",frequency:"regular",site:"face",order:1}]};
  const question={path:"r1~morning|method.friction",text:"세안할 때 어떻게 문지르나요?",options:["gentle"],labels:{gentle:"가볍게"}};
  const display={schema:"poppy-kb-choice-result-v1",action_review:null,questions:[question],guidance:[],cards:[]};
  const ready={operation_ref:op,status:"ready",step:0,action_controls:null,display,
    answer_controls:[{path:"afa.stop",text:"이번 점검 마치기",options:["stop"],labels:{stop:"확인한 내용으로 마칠게요"},current:"continue"}]};
  const client=vi.fn(async(_,p)=>p.command==="draft"?draft:p.command==="active"?{records:[]}:
    p.command==="start"?ready:p.command==="answer"?{...ready,step:1,answer_controls:[],display:{...display,questions:[],
      behavior_guidance:{version:"poppy-behavior-guidance-v2",actions:[],unresolved_concerns:["아직 확인하지 못한 조건이 있어 이번 안내는 확인된 범위에 한정돼요."]}}}:Promise.reject(Error("unexpected"))) as MemberKbClient;
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  const start=await screen.findByRole("button",{name:"현재 루틴 확인하고 점검"});
  await act(async()=>fireEvent.click(start));
  await act(async()=>fireEvent.click(screen.getByRole("button",{name:"현재 루틴 확인"})));
  fireEvent.click(await screen.findByRole("button",{name:"확인한 내용으로 마치기"}));
  await screen.findByRole("button",{name:"점검 저장"});
  expect((client as ReturnType<typeof vi.fn>).mock.calls.at(-1)?.[1]).toMatchObject({command:"answer",path:"afa.stop",value:"stop"});
  expect(screen.queryByText(question.text)).toBeNull();
});

it.each([
  [true,"READY","현재 유효한 기본안은 있지만, 부담을 줄일 대안은 일부 확인되지 않았어요."],
  [false,"NEEDS_INFO","현재 상태 때문에 기본안을 사용할 수 없어 확인을 보류해요."],
  [false,"PARTIAL","실행하기 어려운 행동도 필요한 안내에서 제외하지 않았어요."],
])("shows the plan and all recommendations with required resolution %s and status %s",async(required,planStatus,gap)=>{
  const op="sha256:"+"c".repeat(64);
  const action=(id:string,text:string)=>({action_id:id,action:text,bucket:"adjust",scope_label:"아침 얼굴",use_ids:[],card_ids:[],source_ids:[],observations:[],kb_version:"fixture"});
  const display={schema:"poppy-kb-choice-result-v1",questions:[],guidance:[],cards:[],action_review:null,
    behavior_guidance:{version:"poppy-behavior-guidance-v2",actions:[action("cleanse","부드러운 세정 유지"),action("protect","필요한 자외선 보호 유지")],unresolved_concerns:[]},
    afa_status:{version:"poppy-afa-public-v1",control:"STOP",stop_reason:"NO_ELIGIBLE_ACQUISITION",judgment:required?"COMPLETE":"PARTIAL",all_required_resolved:required,all_target_resolved:false,plan_status:planStatus,assignments:[]},
    afa_plan:{version:"poppy-afa-plan-v1",execution_observed:false,items:[{action_key:"moisture",text:"현재 보습 계획",placement:planStatus==="PARTIAL"?"BLOCKED":"NOW"}],unresolved:[gap],burden_summary:"설계 부담이며 실제 시간은 측정하지 않았어요."}};
  const client=vi.fn(async()=>({status:"completed",result:display})) as MemberKbClient;
  render(<MemberKbPanel initialHistory={op} client={client} close={()=>{}} editRoutine={()=>{}}/>);
  await screen.findByRole("heading",{name:"사용 계획"});
  expect(screen.getByText(consumerBodyText(gap))).toBeTruthy();
  expect(screen.getByText("부드러운 세정 유지")).toBeTruthy();
  expect(screen.getByText("필요한 자외선 보호 유지")).toBeTruthy();
  expect(screen.queryByText(/저장은 실제 이행 완료를 뜻하지 않아요/)).toBeNull();
  expect(screen.queryByText(display.afa_plan.burden_summary)).toBeNull();
  expect(display.afa_plan.execution_observed).toBe(false);
  expect(screen.queryByText("READY")).toBeNull();
});

it("requires an explicit cancellation before restarting an unavailable old v10",async()=>{
  const op="sha256:"+"d".repeat(64);
  const client=vi.fn(async(_,p)=>p.command==="session"?{status:"policy_restart_required",operation_ref:op,step:3}:p.command==="cancel"?{status:"cancelled",operation_ref:op}:Promise.reject(Error("unexpected"))) as MemberKbClient;
  render(<MemberKbPanel navigation={{operation:op}} client={client} close={()=>{}} editRoutine={()=>{}}/>);
  await act(async()=>fireEvent.click(screen.getByRole("button",{name:"결과 확인"})));
  await screen.findByText(/이 점검의 이전 실행 버전/);
  expect((client as ReturnType<typeof vi.fn>).mock.calls.some(c=>c[1].command==="start")).toBe(false);
  await act(async()=>fireEvent.click(screen.getByRole("button",{name:"이전 점검 종료"})));
  await screen.findByRole("button",{name:"현재 루틴 불러오기"});
});


it("keeps unresolved and deferred actions while collapsing only the same confirmed action and scope",async()=>{
  const gap="필수 조건이나 실행할 방법이 아직 확인되지 않은 부분이 있어요. 확인된 다른 안내는 함께 볼 수 있어요.";
  const action={action_id:"keep",action:"보습을 이어가세요.",scope_label:"아침 얼굴",bucket:"maintain",use_ids:["r1~morning"],card_ids:[],source_ids:[],observations:[],kb_version:"fixture"};
  const display={schema:"poppy-kb-choice-result-v1",questions:[],guidance:[],cards:[],action_review:null,
    behavior_guidance:{version:"poppy-behavior-guidance-v2",actions:[action],unresolved_concerns:[gap]},
    afa_status:{version:"poppy-afa-public-v1",control:"STOP",stop_reason:"QUESTION_BUDGET_REACHED",judgment:"PARTIAL",all_required_resolved:false,all_target_resolved:false,plan_status:"PARTIAL",assignments:[]},
    afa_plan:{version:"poppy-afa-plan-v1",execution_observed:false,items:[
      {action_key:"r1~morning:keep",text:"아침 얼굴 · 보습을 이어가세요.",placement:"NOW"},
      {action_key:"r2~evening:keep",text:"아침 얼굴 · 보습을 이어가세요.",placement:"NOW"},
      {action_key:"later",text:"나중에 검토할 관리",placement:"LATER",next_step_trigger_ref:"internal:trigger:123",delay_permission_ref:"policy:123"},
      {action_key:"blocked",text:"하기 어려운 관리",placement:"BLOCKED"},
      {action_key:"declined",text:"선택하지 않은 관리",placement:"DECLINED",selected:false},
    ],unresolved:[gap],burden_summary:"내부 부담 설명"}};
  const original=JSON.stringify(display);
  render(<MemberKbPanel initialHistory={"sha256:"+"d".repeat(64)} client={vi.fn(async()=>({status:"completed",result:display})) as MemberKbClient} close={()=>{}} editRoutine={()=>{}}/>);
  await screen.findByRole("heading",{name:"사용 계획"});
  expect(screen.getAllByText("아침 얼굴 · 보습을 이어가세요.")).toHaveLength(1);
  expect(screen.getAllByText(consumerBodyText(gap))).toHaveLength(1);
  for(const name of ["나중에 할 일","지금 하기 어려운 일","하지 않기로 한 일"])expect(screen.getByRole("heading",{name})).toBeVisible();
  expect(screen.getByText("시작할 조건은 이 화면에서 확인할 수 없어요.")).toBeVisible();
  expect(screen.queryByText(/internal:trigger|policy:123|질문 한도/)).toBeNull();
  expect(JSON.stringify(display)).toBe(original);
});
