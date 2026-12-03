import {fireEvent,render,screen,waitFor} from "@testing-library/react";
import {it,expect,vi} from "vitest";
import {createPublicAppTransport} from "./publicAppTransport";
import MemberKbPanel from "./MemberKbPanel";
import {createMemberKbClient,previewMemberDraft,type Draft,type MemberKbClient} from "./memberKbReview";
const hash="b".repeat(64);
const draft:Draft={portfolio_revision:1,portfolio_fingerprint:hash,catalog_sha256:hash,morning_water_only:false,
  population_scope:{version:"poppy-kb-adult-scope-v1",accepted_value:"adult",question:"성인 대상인가요?",choices:{adult:"성인",outside_scope:"아니요",unknown:"모름",skipped:"건너뛰기"},unavailable_message:"대상 확인 필요"},
  rows:[{id:"r1",product_id:"synthetic",temporary_name:"합성 세정제",stage_label:"세정",schedule:"both",frequency:"regular",site:"face",order:1,period_orders:{morning:1,evening:2}}]};
it("loads one explicitly supported overview and edits visible fields without network calls",async()=>{
  const requests:Record<string,unknown>[]=[];
  const client:MemberKbClient=async(_,payload)=>{requests.push(payload);throw Error("synthetic stop after start");};
  client.overview=vi.fn(async()=>({draft,active:{records:[]}}));
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByLabelText("아침에는 물로만 세안해요"));
  expect(screen.queryByLabelText("사용하는 시간")).toBeNull();
  fireEvent.click(screen.getByText("루틴 수정"));
  fireEvent.click(await screen.findByText("사용 방식 수정"));
  await screen.findByLabelText("사용하는 시간");
  expect((screen.getByLabelText("사용하는 시간") as HTMLSelectElement).value).toBe("evening");
  fireEvent.change(screen.getByLabelText("사용 빈도"),{target:{value:"occasional"}});
  fireEvent.change(screen.getByLabelText("저녁 순서"),{target:{value:"1"}});
  expect(requests).toEqual([]);expect(client.overview).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("성인 대상인가요?"),{target:{value:"adult"}});
  fireEvent.click(screen.getByText("현재 루틴 확인하고 점검"));
  fireEvent.click(await screen.findByRole("button",{name:"현재 루틴 확인"}));
  await screen.findByRole("alert");
  expect(requests).toHaveLength(1);
  expect(requests[0]).toMatchObject({command:"start",portfolio_revision:1,portfolio_hash:hash,edits:{morning_water_only:true,"rows.r1.frequency":"occasional","period_orders.r1.evening":1}});
  expect(draft.rows[0].period_orders).toEqual({morning:1,evening:2});
});
it("does not downgrade an uncertain overview into two automatic requests",async()=>{
  const client:MemberKbClient=vi.fn(async()=>{throw Error("Must not retry");});
  client.overview=vi.fn(async()=>{throw Error("읽기 결과 미확인");});
  render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
  expect(await screen.findByRole("alert")).toHaveTextContent("읽기 결과 미확인");
  expect(client).not.toHaveBeenCalled();expect(client.overview).toHaveBeenCalledTimes(1);
});
it("drops unmounted overview responses instead of displaying another member's draft",async()=>{
  let resolve!:(x:unknown)=>void;
  const old:MemberKbClient=async()=>null;old.overview=()=>new Promise(r=>{resolve=r;});
  const next:MemberKbClient=async()=>null;next.overview=async()=>({draft:{...draft,rows:[]},active:{records:[]}});
  const view=render(<MemberKbPanel client={old} close={()=>{}} editRoutine={()=>{}}/>);
  view.rerender(<MemberKbPanel client={next} close={()=>{}} editRoutine={()=>{}}/>);
  await screen.findByText("먼저 화장품 탭에서 사용하는 제품을 등록해 주세요.");
  resolve({draft,active:{records:[]}});
  await waitFor(()=>expect(screen.queryByText("합성 세정제")).toBeNull());
});
it("keeps overview unavailable on existing deployed bindings unless explicitly selected",async()=>{
  const member={loadToken:async()=>"t".repeat(43),onMemberChanged:()=>{}};
  const accepts:(string|undefined)[]=[];
  const base="https://abcdefghij.execute-api.ap-northeast-2.amazonaws.com";
  const transport=createPublicAppTransport({api_id:"abcdefghij",api_stage:"$default",origin:base,
    auth_version_arn:"arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-synthetic-auth:8",
    server_source_manifest_sha256:"a".repeat(64),binding_receipt_sha256:"b".repeat(64),route_contract_version:"poppy-kb-member-v1"},
    async req=>{accepts.push(req.headers.accept);return {url:req.url,status:200,body:"{}",
      headers:{"Content-Type":"application/json","Cache-Control":"no-store"}};},async()=>{});
  const fetcher=transport.fetcher;
  expect(createMemberKbClient(base,fetcher,member).overview).toBeUndefined();
  const client=createMemberKbClient(base,fetcher,member,{overview:true});
  const signal=new AbortController().signal;
  await client.overview!(signal);
  await client("read",{command:"list"},signal);
  expect(accepts).toEqual([undefined,undefined]);
});
it("keeps water-only and visible period orders consistent without confirming hidden behaviours",()=>{
  const visible=previewMemberDraft(draft,{morning_water_only:true,"period_orders.r1.evening":1});
  expect(visible.rows[0].schedule).toBe("evening");expect(visible.rows[0].period_orders).toEqual({evening:1});
  expect(visible).not.toHaveProperty("confirmed");expect(visible.rows[0]).not.toHaveProperty("mode");
  expect(()=>previewMemberDraft(draft,{morning_water_only:true,"rows.r1.schedule":"both"})).toThrow(/물세안/);
  expect(()=>previewMemberDraft(draft,{"period_orders.r1.evening":101})).toThrow();
  expect(()=>previewMemberDraft(draft,{"rows.r1.product_id":"made-up"})).toThrow();
});
it("shows already loaded product names while authority is pending, without enabling a stale draft",async()=>{
 let resolve!:(x:unknown)=>void;
 const client:MemberKbClient=async()=>null;client.overview=()=>new Promise(r=>{resolve=r;});
 render(<MemberKbPanel client={client} loadingProductNames={["이미 등록된 합성 제품"]} close={()=>{}} editRoutine={()=>{}}/>);
 expect(await screen.findByText("이미 등록된 합성 제품")).toBeInTheDocument();
 expect(screen.queryByText("현재 루틴 확인하고 점검")).toBeNull();
 resolve({draft,active:{records:[]}});
 await screen.findByText("현재 루틴 확인");
 expect(screen.queryByRole("region",{name:"등록한 화장품"})).toBeNull();
 expect(screen.queryByText("이미 등록된 합성 제품")).toBeNull();
});

it("opens a twenty-product draft without building hidden order menus; expanding only one stays local",async()=>{
 const rows=Array.from({length:20},(_,i)=>({...draft.rows[0],id:"r"+i,product_id:"p"+i,
   temporary_name:"합성 제품 "+i,order:i+1,period_orders:{morning:i+1,evening:i+1}}));
 const client:MemberKbClient=vi.fn(async()=>{throw Error("unexpected network");});
 client.overview=vi.fn(async()=>({draft:{...draft,rows},active:{records:[]}}));
 render(<MemberKbPanel client={client} close={()=>{}} editRoutine={()=>{}}/>);
 await screen.findByText("현재 루틴 확인");
 expect(screen.queryByText("사용 방식 수정")).toBeNull();
 fireEvent.click(screen.getByText("루틴 수정"));
 const summaries=await screen.findAllByText("사용 방식 수정");
 expect(summaries).toHaveLength(rows.length);
 const orderOptionCount=()=>document.querySelectorAll(".miray-card select option").length;
 expect(orderOptionCount()).toBe(0);
 fireEvent.click(summaries[9]);
 await screen.findByLabelText("아침 순서");
 expect(screen.getAllByLabelText("아침 순서")).toHaveLength(1);
 expect((screen.getByLabelText("아침 순서") as HTMLSelectElement).options).toHaveLength(21);
 fireEvent.change(screen.getByLabelText("사용 빈도"),{target:{value:"occasional"}});
 fireEvent.click(summaries[9]);await waitFor(()=>expect(orderOptionCount()).toBe(0));
 fireEvent.click(summaries[9]);expect(await screen.findByLabelText("사용 빈도")).toHaveValue("occasional");
 expect(client.overview).toHaveBeenCalledTimes(1);expect(client).not.toHaveBeenCalled();
});
