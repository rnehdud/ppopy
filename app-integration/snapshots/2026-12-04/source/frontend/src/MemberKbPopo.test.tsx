import {act,fireEvent,render,screen,within} from "@testing-library/react";
import {expect,it,vi} from "vitest";
import MemberKbPanel from "./MemberKbPanel";
import type {MemberKbClient} from "./memberKbReview";
const hash="a".repeat(64),op="sha256:"+hash;
const draft={member_scope:{version:"poppy-kb-signup-scope-v1",account_gate:"over_or_equal_14",source:"authenticated_signup_gate",separate_population_answer:false},portfolio_revision:1,portfolio_fingerprint:hash,catalog_sha256:hash,morning_water_only:false,rows:[{id:"r1",product_id:"synthetic",temporary_name:"합성 크림",stage_label:"보습",schedule:"evening",frequency:"regular",site:"face",order:1}]};
const q={path:"observations.r1~evening.skin.dryness",text:"건조함이 남아 있나요?",options:["none","persistent","skipped"],labels:{none:"없어요",persistent:"있어요",skipped:"건너뛰기"}};
const display={schema:"poppy-kb-choice-result-v1",action_review:null,questions:[],guidance:[],cards:[]};
const ready={operation_ref:op,status:"ready",step:0,answer_controls:[],action_controls:null,display:{...display,questions:[q]}};
async function open(handle:(p:Record<string,unknown>)=>unknown){
 const client=vi.fn(async(_:unknown,p:Record<string,unknown>)=>p.command==="draft"?structuredClone(draft):p.command==="active"?{records:[]}:handle(p)) as MemberKbClient;
 render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
 const button=await screen.findByRole("button",{name:"현재 루틴 확인하고 점검"});
 await act(async()=>fireEvent.click(button));
 await confirmContext();
 return client;
}
it("shows the question without the removed character, extra requests or speech content",async()=>{
 const client=await open(()=>ready);
 const section=await screen.findByRole("region",{name:"현재 질문"});
 // The Popo companion was removed at the owner's request (2026-11-29).
 expect(section.querySelector('img')).toBeNull();
 expect(screen.queryByText("포포")).toBeNull();
 expect(within(section).getByRole("heading",{name:q.text})).toHaveFocus();
 expect(screen.queryByText("답변을 반영했어요.")).toBeNull();
 expect(client).toHaveBeenCalledTimes(3);
});
it("acknowledges only a server-confirmed newer answer and distinguishes an available result from saving",async()=>{
 const client=await open(p=>p.command==="start"?ready:p.command==="answer"?{...ready,step:1,display}: {status:"completed",result:display});
 fireEvent.click(await screen.findByRole("button",{name:"없어요"}));
 expect(await screen.findByText("답변을 반영했어요.")).toBeVisible();
 expect(screen.queryByText("저장된 점검이에요.")).toBeNull();
 fireEvent.click(screen.getByRole("button",{name:"점검 저장"}));
 expect(await screen.findByText("저장했어요.")).toBeVisible();
 expect(screen.queryByText("저장된 점검이에요.")).toBeNull();
 expect(screen.queryByText("답변을 반영했어요.")).toBeNull();
 expect((client as ReturnType<typeof vi.fn>).mock.calls.map(c=>c[1].command)).toEqual(["draft","active","start","answer","finish"]);
});
it("does not announce success while a reply is outstanding or after transport failure",async()=>{
 let rejectReply!:(e:Error)=>void;
 await open(p=>p.command==="start"?ready:new Promise((_,reject)=>{rejectReply=reject;}));
 fireEvent.click(await screen.findByRole("button",{name:"없어요"}));
 expect(screen.queryByText("답변을 반영했어요.")).toBeNull();
 expect(await screen.findByText("답변을 보내고 있어요. 잠시만 기다려 주세요.")).toBeVisible();
 expect(screen.getByLabelText("보내는 답변")).toHaveTextContent("없어요");
 expect(screen.queryByRole("button",{name:"결과 확인"})).toBeNull();
 expect(screen.getByRole("button",{name:"없어요"})).toBeDisabled();
 await act(async()=>rejectReply(new Error("응답을 확인하지 못했어요.")));
 expect(await screen.findByRole("alert")).toHaveTextContent("응답을 확인하지 못했어요.");
 expect(screen.queryByText("답변을 반영했어요.")).toBeNull();expect(screen.queryByText("저장된 점검이에요.")).toBeNull();
});
it("does not turn an old-step reply into an answer acknowledgment",async()=>{
 await open(()=>ready);fireEvent.click(await screen.findByRole("button",{name:"없어요"}));
 await act(async()=>{});expect(screen.queryByText("답변을 반영했어요.")).toBeNull();
});
it("keeps urgent safety text and choices unobstructed",async()=>{
 const card={kind:"eye",scope:["r1~evening"],title:"눈 주변 안내",body:"눈 주변 사용을 피하고 안전 안내를 확인해 주세요.",question:"심한 통증이나 시야 변화가 있나요?",message:null,answer:null};
 await open(()=>({...ready,display:{...display,action_review:card}}));
 const region=await screen.findByRole("region",{name:"현재 질문"});
 expect(region.querySelector('img')).toBeNull();
 expect(screen.getByText(card.body)).toBeVisible();expect(within(region).getByRole("button",{name:"하나라도 있어요"})).toBeVisible();
});

async function confirmContext(){
 if(!screen.queryByRole('heading',{name:'점검 목적을 선택해 주세요'}))return;
 // Answering the context question starts the review directly (one tap).
 fireEvent.click(screen.getByRole('button',{name:'현재 루틴 확인'}));
 await Promise.resolve();
}
