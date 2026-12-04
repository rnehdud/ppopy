import {act,fireEvent,render,screen,waitFor,within} from "@testing-library/react";
import {expect,it,vi} from "vitest";
import MemberKbPanel from "./MemberKbPanel";
import type {MemberKbClient} from "./memberKbReview";

const op="sha256:"+"a".repeat(64),hash="b".repeat(64);
const draft={member_scope:{version:"poppy-kb-signup-scope-v1",account_gate:"over_or_equal_14",source:"authenticated_signup_gate",separate_population_answer:false},
  portfolio_revision:1,portfolio_fingerprint:hash,catalog_sha256:hash,morning_water_only:false,
  rows:[{id:"r1",product_id:"synthetic-cleanser",temporary_name:"합성 세정제",stage_label:"세정",schedule:"both",frequency:"regular",site:"face",order:1}]};
const q1={path:"uses.r1~morning.mode",text:"어떻게 바르나요?",options:["single","skipped"],labels:{single:"한 제품씩",skipped:"건너뛰기"}};
const q2={path:"uses.r1~morning.friction",text:"어느 정도 문지르나요?",options:["gentle","skipped"],labels:{gentle:"가볍게",skipped:"건너뛰기"}};
const display={schema:"poppy-kb-choice-result-v1",action_review:null,questions:[],guidance:[],cards:[]};
const ready={operation_ref:op,status:"ready",step:0,answer_controls:[],action_controls:null,display};
function wire(handle:(p:Record<string,unknown>)=>unknown):MemberKbClient{
  return vi.fn(async(_,p)=>p.command==="draft"?structuredClone(draft):p.command==="active"?{records:[]}:handle(p));
}
async function start(client:MemberKbClient){
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  const startButton=await screen.findByRole("button",{name:"현재 루틴 확인하고 점검"});
  await act(async()=>fireEvent.click(startButton));
  // The context answer itself starts the review; no second start tap.
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'현재 루틴 확인'})));
}

it("renders one server question, re-evaluates each reply and saves only the final state",async()=>{
  const client=wire(p=>p.command==="start"?{...ready,display:{...display,questions:[q1,q2]}}:
    p.command==="answer"?{...ready,step:1,answer_controls:[{...q1,current:"single"}],display}:
    p.command==="finish"?{status:"completed",result:display}:Promise.reject(Error("unexpected")));
  await start(client);
  const question=await screen.findByRole("region",{name:"현재 질문"});
  expect(screen.getAllByRole("region",{name:"현재 질문"})).toHaveLength(1);
  expect(within(question).getByRole("heading",{name:q1.text})).toHaveFocus();
  expect(screen.queryByText(q2.text)).toBeNull();expect(screen.queryByText("점검 저장")).toBeNull();
  fireEvent.click(within(question).getByRole("button",{name:"한 제품씩"}));
  await screen.findByRole("button",{name:"점검 저장"});
  expect(screen.queryByRole("region",{name:"현재 질문"})).toBeNull();
  expect(screen.queryByRole("button",{name:"한 제품씩"})).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"점검 저장"}));
  await screen.findByText("저장했어요.");
  expect((client as ReturnType<typeof vi.fn>).mock.calls.map((c:unknown[])=> (c[1] as Record<string,unknown>).command)).toEqual(["draft","active","start","answer","finish"]);
});

it("does not ask a member to label an engine conflict or make nonanswers look like required choices",async()=>{
  const client=wire(()=>({...ready,display:{...display,questions:[{...q1,options:["single","unknown","skipped","conflicting"]}]}}));
  await start(client);
  expect(screen.queryByRole("button",{name:"정보가 서로 달라요"})).toBeNull();
  expect(screen.getByRole("button",{name:"잘 모르겠어요"})).toBeVisible();
  expect(screen.getByRole("button",{name:"건너뛰기"})).toBeVisible();
  expect(document.querySelectorAll('.kb-conversation-options button')).toHaveLength(1);
});

it("keeps explicit unknown answers distinct from no discomfort",async()=>{
  const client=wire(()=>ready);await start(client);
  await screen.findByText("점검 저장");
  const payload=(client as ReturnType<typeof vi.fn>).mock.calls.find((c:unknown[])=>(c[1] as Record<string,unknown>).command==="start")![1];
  expect(payload.context).toEqual({discomfort:"unknown",concern:"unknown",goal:"review"});
});

it("starts with the selected purpose without inventing a discomfort answer",async()=>{
  const client=wire(()=>ready);
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByRole("button",{name:"현재 루틴 확인하고 점검"}));
  expect(screen.getByRole("heading",{name:"점검 목적을 선택해 주세요"})).toBeVisible();
  expect(screen.queryByText("오늘 어떤 점이 신경 쓰이나요?")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"불편한 사용 살피기"}));
  expect(screen.queryByText("오늘 어떤 점이 신경 쓰이나요?")).toBeNull();
  expect(screen.queryByText("지금 피부에 불편감이 있나요?")).toBeNull();
  // Answering sends exactly one start with the answered context.
  await waitFor(()=>expect(client).toHaveBeenCalledTimes(3));
  expect((client as ReturnType<typeof vi.fn>).mock.calls[2][1].context).toEqual({discomfort:"unknown",concern:"unknown",goal:"comfort"});
});

it("edits one earlier answer without displaying the next question beside it",async()=>{
  const client=wire(p=>p.command==="start"?{...ready,answer_controls:[{...q1,current:"single"}],display:{...display,questions:[q2]}}:
    {...ready,step:1,answer_controls:[{...q1,current:"skipped"}],display});
  await start(client);await screen.findByText(q2.text);
  fireEvent.click(screen.getByText("이전 답변 수정"));
  fireEvent.click(await screen.findByRole("button",{name:q1.text+" · 한 제품씩"}));
  const question=screen.getByRole("region",{name:"현재 질문"});
  expect(within(question).getByRole("heading",{name:q1.text})).toBeVisible();
  expect(screen.queryByText(q2.text)).toBeNull();
  fireEvent.click(within(question).getByRole("button",{name:"건너뛰기"}));
  await screen.findByText("점검 저장");
  expect(screen.queryByRole("region",{name:"현재 질문"})).toBeNull();
  expect((client as ReturnType<typeof vi.fn>).mock.calls.at(-1)?.[1]).toMatchObject({command:"answer",path:q1.path,value:"skipped",step:0,operation_ref:op});
});

it("puts the required safety question first and does not reopen it after a confirmed answer",async()=>{
  const card={kind:"eye",title:"눈 주변 사용 안내",body:"눈 주변 사용을 멈추고 씻어 주세요.",message:null,question:"심한 통증이나 시야 변화가 있나요?",answer:null};
  const client=wire(p=>p.command==="start"?{...ready,display:{...display,questions:[q1],action_review:card}}:
    {...ready,step:1,action_controls:{can_revise:true,editing:false,allow_change:false},display:{...display,action_review:{...card,question:null,answer:"no"}}});
  await start(client);
  expect(await screen.findByText(card.body)).toBeVisible();
  expect(screen.getByRole("heading",{name:card.question})).toBeVisible();expect(screen.queryByText(q1.text)).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"모두 없어요"}));
  await screen.findByText("점검 저장");expect(screen.queryByRole("region",{name:"현재 질문"})).toBeNull();
  expect(screen.queryByRole("button",{name:"모두 없어요"})).toBeNull();
});

it.each([["예","exception"],["아니오","ordinary"]])("submits %s as %s after checking a remembered answer",async(label,value)=>{
  const path="r1~morning|context.product_discomfort";
  const confirm={path,text:"지난번에는 이 제품을 쓸 때 불편감이 없다고 하셨어요. 지금도 같은가요?",options:["same","changed","unknown","skipped"],labels:{same:"같아요",changed:"달라졌어요",unknown:"잘 모르겠어요",skipped:"건너뛰기"}};
  const direct={path,text:"이 제품을 쓸 때 따갑거나 아픈가요?",options:["ordinary","exception","unknown","skipped"],labels:{ordinary:"없어요",exception:"있어요",unknown:"잘 모르겠어요",skipped:"건너뛰기"}};
  const client=wire(p=>p.command==="start"?{...ready,display:{...display,policy:"member-whole-afa-v12",questions:[confirm]}}:
    p.command==="answer"&&p.value==="changed"?{...ready,step:1,display:{...display,questions:[direct]}}:
    p.command==="answer"&&p.value===value?{...ready,step:2,answer_controls:[{...direct,current:value}],display}:
    Promise.reject(Error("unexpected")));
  await start(client);
  let region=await screen.findByRole('region',{name:'현재 질문'});
  expect(within(region).getByRole('button',{name:'같아요'})).toBeVisible();
  expect(screen.queryByRole('button',{name:'둘 다 없어요'})).toBeNull();
  expect(screen.queryByRole('button',{name:'해당 없어요'})).toBeNull();
  fireEvent.click(within(region).getByRole('button',{name:'달라졌어요'}));
  await screen.findByRole('heading',{name:direct.text});
  region=screen.getByRole('region',{name:'현재 질문'});
  expect(within(region).getAllByRole('button').map(button=>button.textContent))
    .toEqual(['예','아니오','잘 모르겠어요','건너뛰기']);
  fireEvent.click(within(region).getByRole('button',{name:label}));
  await screen.findByRole('button',{name:'점검 저장'});
  expect((client as ReturnType<typeof vi.fn>).mock.calls.filter((c:unknown[])=>(c[1] as Record<string,unknown>).command==='answer').map((c:unknown[])=>[ (c[1] as Record<string,unknown>).path,(c[1] as Record<string,unknown>).value])).toEqual([[path,'changed'],[path,value]]);
});
