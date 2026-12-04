import {fireEvent,render,screen,waitFor} from "@testing-library/react";
import {expect,it,vi} from "vitest";
import MemberKbPanel from "./MemberKbPanel";
import type {MemberKbClient} from "./memberKbReview";
import type {MemberKbNavigation} from "./memberKbReview";
import {asDraft,MemberKbConflict} from "./memberKbReview";
const op="sha256:"+"a".repeat(64),hash="b".repeat(64);
const scope={version:"poppy-kb-adult-scope-v1",accepted_value:"adult",question:"성인 대상 루틴 점검에 해당하나요?",choices:{adult:"성인이에요",outside_scope:"성인이 아니에요",unknown:"잘 모르겠어요",skipped:"답하지 않을게요"},unavailable_message:"성인 대상 범위를 확인해야 점검할 수 있어요."};
const draft={population_scope:scope,portfolio_revision:1,portfolio_fingerprint:hash,catalog_sha256:hash,morning_water_only:false,
  rows:[{id:"r1",product_id:"synthetic",temporary_name:"검토용 클렌저",stage_label:"세정",schedule:"both",frequency:"regular",site:"face",order:1}]};
const q={path:"uses.r1~evening.mode",text:"어떻게 사용하나요?",options:["single","skipped"],labels:{single:"한 가지씩",skipped:"건너뛰기"}};
const display={schema:"poppy-kb-choice-result-v1",action_review:null,questions:[],guidance:[{bucket:"maintain",text:"현재 사용 방식을 유지해요."}],cards:[]};
const initial={operation_ref:op,status:"ready",step:0,answer_controls:[],action_controls:null,display:{...display,questions:[q]}};
it("reopens a scoped behavior and its actual observation instead of generic repeat copy",async()=>{
  const action={action_id:"reduce_rubbing",bucket:"adjust",action:"세안할 때 강하게 문지르는 힘을 줄여 보세요.",
    observations:[{field:"method.friction",value:"strong",text:"세안할 때 강하게 문지른다고 답했어요."}],
    use_ids:["r1~evening"],card_ids:["B-C02"],source_ids:["S03"],kb_version:"0.6"};
  const result={...display,behavior_guidance:{version:"poppy-behavior-guidance-v1",actions:[action]},
    uses:[{id:"r1~evening",product_id:"synthetic",temporary_name:"검토용 클렌저",session:"evening",site:"face"}]};
  const client:MemberKbClient=async(_,body)=>{
    if(body.command==="draft")return draft;
    if(body.command==="active")return {records:[]};
    if(body.command==="list_summaries")return {records:[{operation_ref:op,collected_at:"2026-11-13T00:00:00Z"}]};
    if(body.command==="read")return {status:"completed",result};
    throw Error("Unexpected command");
  };
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByText("저장한 점검 보기"));
  fireEvent.click(await screen.findByRole("button",{name:/11월.*상세/}));
  await screen.findByText(action.action);
  expect(screen.queryByText(action.observations[0].text)).toBeNull();
  fireEvent.click(screen.getByText("안내에 참고한 내용"));
  expect(await screen.findByText(action.observations[0].text)).toBeVisible();
  expect(screen.getByText("검토용 클렌저 · 저녁 · 얼굴")).toBeDefined();
  expect(screen.queryByText("확인한 내용만으로는 지금 루틴에서 바꿀 점을 정하기 어려워요.")).toBeNull();
});
it("shows the confirmed draft, finite answers, explicit save and the member's previously saved result",async()=>{
  const calls:Record<string,unknown>[]=[];
  const request:MemberKbClient=async(_,body)=>{
    calls.push(body);
    switch(body.command){
      case "draft":return draft;
      case "active":return {records:[]};
      case "preview":return {...draft,morning_water_only:true,rows:[{...draft.rows[0],schedule:"evening"}]};
      case "start":return initial;
      case "answer":return {...initial,step:1,display};
      case "finish":case "read":return {status:"completed",result:display};
      case "list_summaries":return {records:[{operation_ref:op,collected_at:"2026-11-09T00:00:00Z"}]};
      default:throw Error("Unexpected command");
    }
  };
  render(<MemberKbPanel client={request} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByLabelText("아침에는 물로만 세안해요"));
  expect(screen.queryByLabelText("사용하는 시간")).toBeNull();
  fireEvent.click(screen.getByText("루틴 수정"));
  fireEvent.click(await screen.findByText("사용 방식 수정"));
  await screen.findByLabelText("사용하는 시간");
  await waitFor(()=>expect((screen.getByLabelText("사용하는 시간") as HTMLSelectElement).value).toBe("evening"));
  fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  expect(await screen.findByText(q.text)).toBeDefined();
  fireEvent.click(screen.getByText("건너뛰기",{selector:"button"}));
  await waitFor(()=>expect(screen.queryByText(q.text)).toBeNull());
  fireEvent.click(screen.getByText("점검 저장"));
  await screen.findByText("저장했어요.");
  fireEvent.click(screen.getByText("저장한 점검 보기"));
  fireEvent.click(await screen.findByRole("button",{name:/11월.*상세/}));
  await waitFor(()=>expect(calls.at(-1)?.command).toBe("read"));
  expect(calls.find(c=>c.command==="start")).toMatchObject({confirmed:true,edits:{morning_water_only:true}});
  expect(calls.filter(c=>c.command==="start"||c.command==="finish")).toHaveLength(2);
});
it("reads the original submission after an uncertain response without sending a second start",async()=>{
  const wire=vi.fn<MemberKbClient>(async(_,body)=>{
    if(body.command==="draft")return draft;
    if(body.command==="active")return {records:[]};
    if(body.command==="lookup_start")return initial;
    throw Error("응답을 확인할 수 없어요.");
  });
  render(<MemberKbPanel client={wire} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(await screen.findByText("현재 루틴 확인하고 점검"));await confirmContext();
  await screen.findByRole("alert");
  fireEvent.click(screen.getByText("결과 확인"));
  await screen.findByText(q.text);
  const requests=wire.mock.calls.map(c=>c[1]);
  expect(requests.filter(x=>x.command==="start")).toHaveLength(1);
  expect(requests.at(-1)?.request_id).toBe(requests.find(x=>x.command==="start")?.request_id);
});

it("recovers an unfinished choice explicitly without submitting the answer again",async()=>{
  const commands:unknown[]=[];
  const client:MemberKbClient=async(_,body)=>{
    commands.push(body.command);
    switch(body.command){
      case "draft":return draft;
      case "active":return {records:[]};
      case "start":return {status:"selection_pending",operation_ref:op,pending_step:0};
      case "recover_selection":return initial;
      default:throw Error("Unexpected request");
    }
  };
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(await screen.findByText("현재 루틴 확인하고 점검"));await confirmContext();
  const resume=await screen.findByText("기본 점검 기준으로 계속하기");
  expect(commands).toEqual(["draft","active","start"]);
  fireEvent.click(resume);
  await screen.findByText(q.text);
  expect(commands).toEqual(["draft","active","start","recover_selection"]);
});

it("can end a stale reservation before loading a changed portfolio",async()=>{
  const commands:unknown[]=[];
  const client:MemberKbClient=async(_,body)=>{
    commands.push(body.command);
    if(body.command==="draft")return draft;
    if(body.command==="active")return {records:[{operation_ref:op,started_at:"2026-11-09T00:00:00Z"}]};
    if(body.command==="session")return {status:"portfolio_changed",operation_ref:op};
    if(body.command==="cancel")return {status:"cancelled",operation_ref:op};
    throw Error("Unexpected request");
  };
  render(<MemberKbPanel client={client} navigation={{operation:op}} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByText("결과 확인"));
  const discard=await screen.findByText("이전 점검 종료");
  expect(screen.queryByText("현재 루틴 확인하고 점검")).toBeNull();
  fireEvent.click(discard);
  await screen.findByText("현재 루틴 불러오기");
  expect(commands).toEqual(["session","cancel"]);
});

it("reopens saved evidence with product scope and public source links while rejecting unsafe links",async()=>{
  const result={...display,uses:[{id:"r1~evening",product_id:"synthetic",temporary_name:"검토용 클렌저",session:"evening",site:"face"}],
    cards:[{card:"B-C01",version:"0.6",status:"aligned",text:"미온수로 씻어요.",scope:["r1~evening"],sources:["S03","synthetic-unsafe"],
      source_details:[{id:"S03",title:"세안 안내 원문",url:"https://example.org/washing"},{id:"synthetic-unsafe",title:"사용 불가 링크",url:"javascript:alert(1)"}]}]};
  const client:MemberKbClient=async(_,body)=>{
    if(body.command==="draft")return draft;
    if(body.command==="active")return {records:[]};
    if(body.command==="list_summaries")return {records:[{operation_ref:op,collected_at:"2026-11-10T00:00:00Z"}]};
    if(body.command==="read")return {status:"completed",result};
    throw Error("Unexpected command "+body.command);
  };
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByText("저장한 점검 보기"));
  fireEvent.click(await screen.findByText(/11월.*오전/));
  fireEvent.click(await screen.findByText("안내에 참고한 내용"));
  await screen.findByText("검토용 클렌저 · 저녁 · 얼굴");
  expect(screen.getByRole("link",{name:"세안 안내 원문"}).getAttribute("href")).toBe("https://example.org/washing");
  expect(screen.queryByRole("link",{name:"사용 불가 링크"})).toBeNull();
});


it("never treats account admission or routine confirmation as adult scope",async()=>{
  const calls:Record<string,unknown>[]=[];
  const client:MemberKbClient=async(_,p)=>{calls.push(p);if(p.command==="draft")return draft;if(p.command==="active")return {records:[]};throw Error("Must not start");};
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  const start=await screen.findByText("현재 루틴 확인하고 점검") as HTMLButtonElement;
  expect(start.disabled).toBe(true);
  for(const value of ["outside_scope","unknown","skipped"]){
    fireEvent.change(screen.getByLabelText(scope.question),{target:{value}});
    expect(start.disabled).toBe(true);fireEvent.click(start);
    expect(screen.getByText(scope.unavailable_message)).toBeDefined();
  }
  expect(calls.map(x=>x.command)).toEqual(["draft","active"]);
});

it("keeps new assessments closed when the server lacks the scope contract",async()=>{
  const oldDraft={...draft,population_scope:undefined};
  const client:MemberKbClient=async(_,p)=>p.command==="draft"?oldDraft:{records:[]};
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  expect((await screen.findByText("현재 루틴 확인하고 점검") as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText("점검 대상 확인 기능을 준비 중이에요. 새 점검은 아직 시작할 수 없어요.")).toBeDefined();
});


it("requires an explicit restart for a questionnaire without scope evidence",async()=>{
  const calls:string[]=[];
  const client:MemberKbClient=async(_,p)=>{
    calls.push(String(p.command));
    if(p.command==="draft")return draft;
    if(p.command==="active")return {records:[{operation_ref:op,started_at:"2026-11-10T00:00:00Z"}]};
    if(p.command==="session")return {status:"scope_confirmation_required",operation_ref:op};
    if(p.command==="cancel")return {status:"cancelled",operation_ref:op};
    throw Error("Unexpected request");
  };
  render(<MemberKbPanel client={client} navigation={{operation:op}} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByText("결과 확인"));
  await screen.findByText("이전 점검에는 대상 범위 확인이 없어요. 이전 점검을 종료한 뒤 대상 범위를 확인하고 다시 시작해 주세요.");
  expect(screen.queryByText("점검 저장")).toBeNull();
  fireEvent.click(screen.getByText("이전 점검 종료"));
  await screen.findByText("미완료 점검을 종료했어요. 점검 횟수는 차감되지 않았어요.");
  expect(calls).toEqual(["session","cancel"]);
});

it("shows the existing device routine while the authenticated overview is pending, without enabling submission",async()=>{
  const client:MemberKbClient=Object.assign(vi.fn(),{overview:vi.fn(()=>new Promise<never>(()=>{}))});
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}} loadingProductNames={["합성 A","합성 B"]} loadingOrder={{am:["합성 A","합성 B"],pm:[]}}/>);
  expect(await screen.findByText("아침: 합성 A → 합성 B")).toBeVisible();
  expect(screen.getByText("저녁: 등록한 순서 없음")).toBeVisible();
  expect(client.overview).toHaveBeenCalledOnce();
  expect(client).not.toHaveBeenCalled();
  expect(screen.queryByRole("button",{name:"현재 루틴 확인하고 점검"})).not.toBeInTheDocument();
});

it("opens the last known operation without overview and asks the server before showing its contents",async()=>{
  const navigation={operation:null as string|null};
  const overview=vi.fn(async()=>({draft,active:{records:[{operation_ref:op,started_at:"2026-11-11T00:00:00Z"}]}}));
  const client=Object.assign(vi.fn<MemberKbClient>(async()=>{throw Error("권한을 다시 확인해 주세요.");}),{overview});
  const panel=()=> <MemberKbPanel client={client} navigation={navigation} loadingProductNames={["합성 A"]} close={()=>{}} editRoutine={()=>{}}/>;
  const first=render(panel());await screen.findByText("현재 루틴 확인");
  expect(screen.getByText("진행 중인 점검 이어서 보기")).toBeVisible();first.unmount();
  // A known uncertain operation retains its explicit receipt lookup.
  navigation.operation=op;
  render(panel());
  expect(screen.getByText("합성 A")).toBeVisible();
  const resume=screen.getByRole("button",{name:"결과 확인"});
  expect(overview).toHaveBeenCalledTimes(1);
  expect(client).not.toHaveBeenCalled();
  fireEvent.click(resume);
  await screen.findByRole("alert");
  expect(client.mock.calls.map(c=>c.slice(0,2))).toEqual([["read",{command:"session",operation_ref:op}]]);
  expect(navigation.operation).toBeNull();
  expect(screen.queryByText(q.text)).toBeNull();
  fireEvent.click(screen.getByText("현재 루틴 불러오기"));
  await screen.findByText("현재 루틴 확인");
  expect(screen.getByText("진행 중인 점검 이어서 보기")).toBeVisible();
  expect(overview).toHaveBeenCalledTimes(2);
});

it("submits each answer and finish once during delayed replies",async()=>{
  let resolve!: (value:unknown)=>void;
  const delayed=()=>new Promise<unknown>(r=>{resolve=r;});
  const client=vi.fn<MemberKbClient>(async(_,p)=>{
    if(p.command==="draft")return draft;
    if(p.command==="active")return {records:[]};
    if(p.command==="start")return initial;
    return delayed();
  });
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  const answer=await screen.findByText("한 가지씩",{selector:"button"});
  fireEvent.click(answer);fireEvent.click(answer);
  resolve({...initial,step:1,display});
  await waitFor(()=>expect(screen.getByText("점검 저장")).toBeEnabled());
  const save=screen.getByText("점검 저장");
  fireEvent.click(save);fireEvent.click(save);
  resolve({status:"completed",result:display});
  await screen.findByText("저장했어요.");
  expect(client.mock.calls.map(c=>c[1].command)).toEqual(["draft","active","start","answer","finish"]);
});

it("reopens a display-only draft immediately without a new read, and still submits to the server",async()=>{
  const navigation:MemberKbNavigation={operation:null};
  const overview=vi.fn(async()=>({draft,active:{records:[]}}));
  const client=Object.assign(vi.fn<MemberKbClient>(async(_,p)=>{
    if(p.command==="start")return initial;
    throw Error("Unexpected request");
  }),{overview});
  const panel=()=> <MemberKbPanel client={client} navigation={navigation} close={()=>{}} editRoutine={()=>{}}/>;
  const first=render(panel());
  await screen.findByText("현재 루틴 확인");first.unmount();
  render(panel());
  expect(screen.getByText("현재 루틴 확인")).toBeVisible();
  expect(overview).toHaveBeenCalledTimes(1);
  expect(screen.queryByLabelText("점검 목적")).toBeNull();
  expect(navigation.draft).toEqual(draft);
  fireEvent.change(screen.getByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  await screen.findByText(q.text);
  expect(client).toHaveBeenCalledOnce();
  expect(client.mock.calls[0][1]).toMatchObject({command:"start",context:{goal:"review"}});
  // Only a confirmed turn may repopulate the base draft; never cache answers.
  expect(navigation.draft).toEqual(draft);
  expect(navigation.active).toBeUndefined();
  expect(draft.rows[0].temporary_name).toBe("검토용 클렌저");
});

it("invalidates a stale cached draft after definite conflict, checks receipt, and explicitly reloads without resubmission",async()=>{
  const navigation:MemberKbNavigation={operation:null,draft:asDraft(structuredClone(draft)),active:{records:[]}};
  const overview=vi.fn(async()=>({draft:{...draft,portfolio_revision:2},active:{records:[]}}));
  const client=Object.assign(vi.fn<MemberKbClient>(async(_,p)=>{
    if(p.command==="start")throw new MemberKbConflict("루틴이나 답변이 바뀌었어요.");
    if(p.command==="lookup_start")return {status:"not_started"};
    throw Error("Unexpected request");
  }),{overview});
  render(<MemberKbPanel client={client} navigation={navigation} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.change(screen.getByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  await screen.findByRole("alert");
  expect(screen.queryByText("현재 루틴 확인하고 점검")).toBeNull();
  expect(navigation.draft).toBeUndefined();
  fireEvent.click(screen.getByText("결과 확인"));
  fireEvent.click(await screen.findByText("현재 루틴 불러오기"));
  await screen.findByText("현재 루틴 확인하고 점검");
  expect(navigation.draft?.portfolio_revision).toBe(2);
  expect(overview).toHaveBeenCalledOnce();
  expect(client.mock.calls.map(([,p])=>p.command)).toEqual(["start","lookup_start"]);
});

it("uses product display names throughout questions, drafts and saved evidence without exposing codes",async()=>{
  const sale="웰라쥬 리얼 히알루로닉 블루 100 앰플 100ml 기획 (+60ml 리필 + 수딩크림 30ml)";
  const base="웰라쥬 리얼 히알루로닉 블루 100 앰플 100ml";
  const source={id:"S03",title:"세안 안내 원문",url:"https://example.org/washing"};
  const scopedDisplay={...display,uses:[{id:"r1~evening",product_id:"RAW-ITEM-INTERNAL",temporary_name:sale,session:"evening",site:"face"}],
    questions:[{...q,text:sale+" · 저녁 · 어떻게 사용하나요?"}],
    cards:[{card:"B-C02",version:"internal-v0.6",title:"원본 비교 스펙 내부 제목",status:"difference",text:"미온수로 씻어요.",scope:["r1~evening"],sources:["S03","D03","U02","F01"],source_details:[source,{id:"D03",title:"내부 정책 설계"},{id:"U02",title:"사용자 제안 원문"},{id:"F01",title:"cosmetic_thread_research.md"}]}]};
  const client:MemberKbClient=async(_,p)=>{
    if(p.command==="draft")return {...draft,rows:[{...draft.rows[0],temporary_name:sale}]};
    if(p.command==="active")return {records:[]};
    if(p.command==="start")return {...initial,display:scopedDisplay};
    throw Error("Unexpected request");
  };
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  expect(await screen.findByRole("heading",{name:base})).toBeVisible();
  expect(screen.queryByText(sale)).toBeNull();
  fireEvent.change(screen.getByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  expect(await screen.findByRole("heading",{name:base+" · 저녁 · 어떻게 사용하나요?"})).toBeVisible();
  fireEvent.click(screen.getByText("확인된 안내 보기"));
  fireEvent.click(await screen.findByText("안내에 참고한 내용"));
  expect(await screen.findByText("세안 도구와 문지르는 정도")).toBeVisible();
  expect(screen.getByText(base+" · 저녁 · 얼굴")).toBeVisible();
  expect(screen.queryByText(/B-C02|internal-v0.6|RAW-ITEM-INTERNAL|원본 비교 스펙 내부 제목/)).toBeNull();
  expect(screen.getByRole("link",{name:source.title}).getAttribute("href")).toBe(source.url);
  expect(screen.getByText("뽀피의 루틴 점검 기준")).toBeVisible();
  expect(screen.getByText("점검 기준을 정할 때 참고한 사용 의견")).toBeVisible();
  expect(screen.queryByText(/cosmetic_thread_research|내부 정책 설계|사용자 제안 원문/)).toBeNull();
  expect(scopedDisplay.uses[0].temporary_name).toBe(sale);
});

it("uses the existing signup gate without a purpose or adult question when the paired server supports it",async()=>{
  const member_scope={version:"poppy-kb-signup-scope-v1",account_gate:"over_or_equal_14",source:"authenticated_signup_gate",separate_population_answer:false};
  const client=vi.fn<MemberKbClient>(async(_,p)=>{
    if(p.command==="draft")return {...draft,member_scope};
    if(p.command==="active")return {records:[]};
    if(p.command==="start")return initial;
    throw Error("Unexpected command");
  });
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  const start=await screen.findByText("현재 루틴 확인하고 점검");
  expect(start).toBeEnabled();
  expect(screen.queryByLabelText(scope.question)).toBeNull();
  expect(screen.queryByLabelText("점검 목적")).toBeNull();
  fireEvent.click(start);await confirmContext();await screen.findByText(q.text);
  const payload=client.mock.calls.find(([,p])=>p.command==="start")![1];
  expect(payload.context).toEqual({discomfort:"unknown",concern:"unknown",goal:"review"});
  expect(payload).not.toHaveProperty("population");
});

it("reopens the unchanged base routine after acknowledged save without fetching or displaying the saved result",async()=>{
  const navigation:MemberKbNavigation={operation:null};
  const overview=vi.fn(async()=>({draft,active:{records:[]}}));
  const client=Object.assign(vi.fn<MemberKbClient>(async(_,p)=>{
    if(p.command==="start")return {...initial,display};
    if(p.command==="finish")return {status:"completed",result:display};
    throw Error("Unexpected request");
  }),{overview});
  const panel=()=> <MemberKbPanel client={client} navigation={navigation} close={()=>{}} editRoutine={()=>{}}/>;
  const first=render(panel());
  fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  fireEvent.click(await screen.findByText("점검 저장"));
  await screen.findByText("저장했어요.");
  first.unmount();render(panel());
  expect(screen.getByText("현재 루틴 확인")).toBeVisible();
  expect(screen.queryByText("저장했어요.")).toBeNull();
  expect(screen.queryByText("진행 중인 점검 확인")).toBeNull();
  expect(screen.getByText("현재 루틴 확인하고 점검")).toBeVisible();
  expect(overview).toHaveBeenCalledTimes(1);
  expect(client.mock.calls.map(([,body])=>body.command)).toEqual(["start","finish"]);
});

it('closing a ready unsaved review exits immediately and only cancels, never saves it',async()=>{
 const navigation:MemberKbNavigation={operation:null},close=vi.fn();
 const client=Object.assign(vi.fn<MemberKbClient>(async(_,p)=>{
  if(p.command==='start')return initial;
  if(p.command==='cancel')return new Promise<never>(()=>{});
  throw Error('Unexpected write');
 }),{overview:vi.fn(async()=>({draft,active:{records:[{operation_ref:op,started_at:'2026-11-13T00:00:00Z'}]}}))});
 render(<MemberKbPanel client={client} navigation={navigation} close={close} editRoutine={()=>{}}/>);
 fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:'adult'}});
 expect(screen.getByText('진행 중인 점검 이어서 보기')).toBeVisible();
 fireEvent.click(screen.getByText('현재 루틴 확인하고 점검'));await confirmContext();await screen.findByText(q.text);
 fireEvent.click(screen.getByText('닫기'));
 expect(close).toHaveBeenCalledOnce();expect(navigation.operation).toBeNull();
 expect(client.mock.calls.map(([,p])=>p.command)).toEqual(['start','cancel']);
});

async function confirmContext(){
 if(!screen.queryByRole('heading',{name:'점검 목적을 선택해 주세요'}))return;
 // Answering the context question starts the review directly (one tap).
 fireEvent.click(screen.getByRole('button',{name:'현재 루틴 확인'}));
 await Promise.resolve();
}

it('recovers an unsaved operation after cold launch using the existing overview and a read only session lookup',async()=>{
 const overview=vi.fn(async()=>({draft,active:{records:[{operation_ref:op,started_at:'2026-11-29T04:00:00Z'}]}}));
 const client=Object.assign(vi.fn<MemberKbClient>(async(kind,p)=>{
  if(kind==='read'&&p.command==='session'&&p.operation_ref===op)
   return {...initial,step:7,display:{...initial.display,reused_context:['아침 보습 시점 · 지금은 건너뛸게요']}};
  throw Error('Recovery must not start, answer, cancel or save');
 }),{overview});
 render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
 fireEvent.click(await screen.findByRole('button',{name:'진행 중인 점검 이어서 보기'}));
 await screen.findByText('아침 보습 시점 · 지금은 건너뛸게요');
 expect(overview).toHaveBeenCalledOnce();
 expect(client.mock.calls.map(([kind,p])=>[kind,p])).toEqual([['read',{command:'session',operation_ref:op}]]);
 expect(screen.queryByRole('button',{name:'현재 루틴 확인하고 점검'})).toBeNull();
});

it("shows dated reused context and submits an explicit correction through the existing answer path",async()=>{
  const remembered={path:"r1~morning|method.friction",text:"이전 확인 (2026-11-26) · 세안할 때 힘",options:["strong","gentle","unknown"],labels:{strong:"강하게",gentle:"부드럽게",unknown:"잘 모르겠어요"},current:"strong"};
  const summary=remembered.text+" · 강하게";
  const concern={path:"context.concern",text:"오늘 어떤 점이 신경 쓰이나요?",options:["unknown","dryness"],labels:{unknown:"잘 모르겠어요",dryness:"건조함"},current:"unknown"};
  const turn={...initial,answer_controls:[remembered,concern],display:{...display,reused_context:[summary]}};
  const client=vi.fn<MemberKbClient>(async(_,p)=>{
    if(p.command==="draft")return draft;
    if(p.command==="active")return {records:[]};
    if(p.command==="start")return turn;
    if(p.command==="answer")return {...turn,step:1,answer_controls:[{...remembered,current:"gentle"}],display:{...display,reused_context:[]}};
    throw Error("Unexpected request");
  });
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.change(await screen.findByLabelText(scope.question),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));await confirmContext();
  expect(await screen.findByRole("region",{name:"이전 점검에서 이어온 내용"})).toHaveTextContent(summary);
  expect(screen.queryByRole("button",{name:"QA 시간 기록"})).toBeNull();
  fireEvent.click(screen.getByText("이전 답변 수정"));
  fireEvent.click(await screen.findByRole("button",{name:summary}));
  expect(screen.queryByText(/오늘 어떤 점이 신경 쓰이나요/)).toBeNull();
  fireEvent.click(await screen.findByRole("button",{name:"부드럽게"}));
  await waitFor(()=>expect(client.mock.calls.at(-1)?.[1]).toMatchObject({command:"answer",path:remembered.path,value:"gentle",operation_ref:op,step:0}));
  await waitFor(()=>expect(screen.queryByRole("region",{name:"이전 점검에서 이어온 내용"})).toBeNull());
});

it.each(['review','comfort','combination','detail'])('starts with the explicitly selected purpose %s',async goal=>{
 const names:Record<string,string>={review:'현재 루틴 확인',comfort:'불편한 사용 살피기',combination:'함께 쓰는 방법 확인',detail:'선택적 상세 점검'};
 const client=vi.fn<MemberKbClient>(async(_,p)=>{
  if(p.command==='draft')return {...draft,member_scope:{version:'poppy-kb-signup-scope-v1',account_gate:'over_or_equal_14',source:'authenticated_signup_gate',separate_population_answer:false}};
  if(p.command==='active')return {records:[]};
  if(p.command==='start')return initial;
  throw Error('Unexpected command');
 });
 render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
 fireEvent.click(await screen.findByText('현재 루틴 확인하고 점검'));
 expect(screen.getByRole('heading',{name:'점검 목적을 선택해 주세요'})).toBeVisible();
 expect(screen.queryByRole('textbox')).toBeNull();
 expect(client.mock.calls.some(([,p])=>p.command==='start')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:names[goal]}));
 await screen.findByText(q.text);
 expect(client.mock.calls.find(([,p])=>p.command==='start')?.[1].context).toEqual({discomfort:'unknown',concern:'unknown',goal});
});
