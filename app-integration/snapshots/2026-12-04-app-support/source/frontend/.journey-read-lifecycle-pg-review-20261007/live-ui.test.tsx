/** Real React UI/loopback HTTP/admin PG; compiled temporary AES is not OS. */
import {StrictMode,useState} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,render,screen,waitFor} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {createHash} from "node:crypto";
import {writeFileSync} from "node:fs";
import {resolve} from "node:path";
import NativeAccountProviderReviewHost from "../src/NativeAccountProviderReviewHost";
import MirayTerminalNextReviewPanel from "../src/MirayTerminalNextReviewPanel";
import MirayClosedLoopPanel from "../src/MirayClosedLoopPanel";
import {createNativeAccountOwnerLocal} from "../src/nativeAccountOwnerLocal";
import {nativeRecoveryFixture,closeRecoveryFixtures} from "../src/__tests__/nativeRecoveryChannelFixture";
import {parseNextDecisionView,type NextDecisionContext} from "../src/mirayClosedLoopNext";
import {parseTerminalFreshView} from "../src/mirayClosedLoopTerminalFreshReview";
import {parseTerminalPromotionView} from "../src/mirayClosedLoopTerminalPromotionReview";
import type {ClosedLoopJourneyReviewStore} from "../src/mirayClosedLoopJourneyReview";
import type {TerminalUiReviewStore} from "../src/mirayClosedLoopTerminalUiReview";
import type {MemberStatusReadOptions} from "../src/memberStatusReadScope";
import {parseMirayRoutineDelivery} from "../src/mirayRoutineResult";
import consent from "../../skin_engine/config/app_history_consent.json";
import nextPolicy from "../../skin_engine/config/miray_closed_loop_next_review.json";
import freshPolicy from "../../skin_engine/config/miray_closed_loop_terminal_fresh_review.json";
import promotionPolicy from "../../skin_engine/config/miray_closed_loop_terminal_promotion_review.json";

type Owner=ReturnType<typeof createNativeAccountOwnerLocal>;
const owners:Owner[]=[];
configure({asyncUtilTimeout:15000});
afterEach(async()=>{cleanup();for(const o of owners.splice(0))await o.dispose();await closeRecoveryFixtures();vi.restoreAllMocks();});
function OriginalTerminal({journey,terminal,context}:{journey:ClosedLoopJourneyReviewStore;terminal:TerminalUiReviewStore;context:NextDecisionContext}){
  const [ref,setRef]=useState<string|null>(null);
  return ref?<MirayClosedLoopPanel store={journey.episode(ref)} expectedDecisionRef={ref} active requestLifetime={journey} onClose={()=>{}}/>:
    <MirayTerminalNextReviewPanel store={terminal} terminalNextRef={context.next_ref} active requestLifetime={journey} onClose={()=>{}} onEpisode={setRef}/>;
}
it("new explicit terminal input preserves the same session and original committed result, or safely abstains",async()=>{
  const base=process.env.NATIVE_WORKSPACE_NEXT_PG_BASE,scenario=process.env.TERMINAL_UI_PG_SCENARIO;
  if(!base||!["navigation_close","terminal_close","unknown","user_refused","discomfort"].includes(scenario??""))throw new Error("Fresh isolated scenario required");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture();
  const metrics=async()=>JSON.parse(await (await network(origin+"/__fixture/metrics")).text());
  let context:NextDecisionContext|null=null,completed:unknown=null,resumeSignal:AbortSignal|null=null;
  f.fetcher.mockImplementation(async(input,init)=>{
    const u=new URL(String(input));
    if(u.origin===f.options.baseUrl&&u.pathname===consent.http.path){
      const r=await network(origin+u.pathname,init);
      if(r.redirected||r.url!==origin+u.pathname)throw new Error("Fixture mapping target changed");
      return new Response(r.body,{status:r.status,statusText:r.statusText,headers:r.headers});
    }
    if(u.origin!==origin)throw new Error("Explicit loopback egress only");
    if(u.pathname===promotionPolicy.routes.resume.path)resumeSignal=init?.signal??null;
    const r=await network(input,init);
    // Observe actual original replies solely for test assertions. Resume body
    // remains a real held network stream; no injected successful UI receipt.
    if(u.pathname===nextPolicy.routes.read.path){const v=parseNextDecisionView(await r.clone().json());if(v.status==="terminal_without_result")context=v.context;}
    if(u.pathname===promotionPolicy.routes.read.path){const v=await r.clone().json();if(v.status==="completed")completed=v;}
    return r;
  });
  const owner=createNativeAccountOwnerLocal("synthetic_test");owners.push(owner);
  const ciphertext=createHash("sha256").update(f.bytes()).digest("hex"),authority=f.authority();
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,loopbackBaseUrl:base}});
  const connection=owner.snapshot().connection!,c=connection.workspace,u=userEvent.setup(),before=await metrics();
  const trace:{name:string;options?:MemberStatusReadOptions;settled:boolean;released:boolean}[]=[];
  const record=<T,>(name:string,read:(o?:MemberStatusReadOptions)=>Promise<T>)=>async(o?:MemberStatusReadOptions)=>{
    const event={name,options:o,settled:false,released:false};trace.push(event);
    try{const result=await read(o);event.released=true;return result;}finally{event.settled=true;}
  };
  const open=c.journey.openJourney;
  c.journey.openJourney=async(...args)=>{
    const j=await open(...args);j.entry.read=record("entry",j.entry.read);
    const episode=j.episode,terminal=j.terminal;
    j.episode=ref=>{const port=episode(ref);port.read=record("episode",port.read);return port;};
    j.terminal=target=>{const port=terminal(target);port.fresh.read=record("terminal",port.fresh.read);return port;};return j;
  };
  render(<StrictMode><NativeAccountProviderReviewHost provider={owner} deploymentContext="synthetic_test" memberAndSensitiveConsentVerified logout={async()=>({state:"retryable_error"})}/></StrictMode>);
  expect(f.fetcher).not.toHaveBeenCalled();await u.click(screen.getByRole("button",{name:"루틴"}));
  await screen.findByText("상태·루틴 이력 저장에 동의했어요.");await u.click(screen.getByRole("button",{name:"저장된 이력으로 점검 열기"}));
  await u.click(await screen.findByRole("button",{name:"이후 실제 사용·상태 확인"}));
  await u.click(await screen.findByRole("button",{name:"다음 루틴 점검으로"}));
  await u.click(await screen.findByRole("button",{name:"새 입력 가능 여부 확인"}));
  await screen.findByRole("button",{name:"새 현재 상태 입력"});
  const initialTrace=trace.map(t=>({name:t.name,settled:t.settled,released:t.released,
    signal_aborted:t.options?.signal?.aborted??false,is_current:t.options?.isCurrent?.()??null}));
  writeFileSync(resolve(process.env.NATIVE_WORKSPACE_NEXT_PG_OUTPUT!,"terminal_fresh","read-lifecycle-trace.json"),JSON.stringify({trace:initialTrace,
    network:f.fetcher.mock.calls.map(([p,i])=>({method:i?.method,path:new URL(String(p)).pathname,signal_aborted:i?.signal?.aborted??false}))},null,2)+"\n");
  for(const name of ["entry","episode","terminal"])expect(trace.filter(t=>t.name===name)).toHaveLength(1);
  expect(trace.every(t=>t.settled && t.released && !t.options?.signal?.aborted)).toBe(true);
  for(const path of [consent.http.path,nextPolicy.routes.read.path])expect(f.fetcher.mock.calls.filter(([p])=>new URL(String(p)).pathname===path)).toHaveLength(1);
  await u.click(screen.getByRole("button",{name:"새 현재 상태 입력"}));
  expect(screen.getAllByRole("combobox")).toHaveLength(1);expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");
  const concern=["unknown","user_refused"].includes(scenario!)?scenario!:"reported";
  await u.selectOptions(screen.getByLabelText("피부 상태 여부"),concern);
  expect(screen.queryByLabelText("피부 상태 여부")).not.toBeInTheDocument();expect(screen.getAllByRole("combobox")).toHaveLength(1);
  await u.selectOptions(screen.getByLabelText("사용 후 불편감"),scenario==="discomfort"?"reported":"none_reported");
  if(scenario==="discomfort"){
    expect(screen.getByRole("button",{name:"다음"})).toBeDisabled();await u.click(screen.getByRole("checkbox",{name:"따가움"}));
    await u.click(screen.getByRole("button",{name:"다음"}));
  }
  expect(await metrics()).toEqual(before);await u.click(screen.getByRole("button",{name:"확인 마치기"}));
  const check=f.fetcher.mock.calls.find(([p])=>new URL(String(p)).pathname===freshPolicy.routes.precheck.path);
  await waitFor(()=>expect(f.fetcher.mock.calls.some(([p])=>new URL(String(p)).pathname===freshPolicy.routes.precheck.path)).toBe(true));
  const observation=JSON.parse(String((check??f.fetcher.mock.calls.find(([p])=>new URL(String(p)).pathname===freshPolicy.routes.precheck.path))![1]?.body)).observation;
  expect(observation).toMatchObject({concern_presence:concern,discomfort_presence:scenario==="discomfort"?"reported":"none_reported",
    discomfort_types:scenario==="discomfort"?["stinging"]:[],persistence:"not_asked",recent_change:"not_asked",sensitivity_history:"not_asked"});
  const writeProof=(v:object)=>writeFileSync(resolve(process.env.NATIVE_WORKSPACE_NEXT_PG_OUTPUT!,"terminal_fresh","ui-proof.json"),JSON.stringify({scenario,
    driver:"actual owner/React/Node fetch/loopback HTTP/admin PG/full engine/compiled Swift temporary AES",
    core_question_count:2,conditional_detail_count:scenario==="discomfort"?1:0,observation,
    native_ciphertext_preserved:createHash("sha256").update(f.bytes()).digest("hex")===ciphertext,
    native_authority_preserved:JSON.stringify(f.authority())===JSON.stringify(authority),
    requests:f.fetcher.mock.calls.map(([p,i])=>({method:i?.method,path:new URL(String(p)).pathname})),
    operational_member_device_OS_KMS_E2E:false,...v},null,2)+"\n");
  if(["unknown","user_refused","discomfort"].includes(scenario!)){
    await screen.findByRole("heading",{name:"현재 정보로는 조정을 보류해요"});
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();expect(screen.queryByRole("button",{name:"모두 등록했어요"})).not.toBeInTheDocument();
    expect(await metrics()).toEqual(before);
    const posts=f.fetcher.mock.calls.filter(([,i])=>i?.method==="POST").map(([p])=>new URL(String(p)).pathname);
    expect(posts.filter(p=>p===freshPolicy.routes.precheck.path)).toHaveLength(1);
    expect(posts.every(p=>[freshPolicy.routes.read.path,freshPolicy.routes.precheck.path].includes(p))).toBe(true);
    writeProof({abstention_before_extra_intake:true,no_new_save_quota_or_engine:true,read_requests:posts.filter(p=>p===freshPolicy.routes.read.path).length,final_metrics:before});return;
  }
  await u.click(await screen.findByRole("button",{name:"모두 등록했어요"}));
  for(let i=0;i<2;i++)await u.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
  for(const name of ["없어요","둘 다 사용하지 않아요","받지 않아요","0 — 느끼지 않아요"])await u.click(screen.getByRole("button",{name}));
  expect(await metrics()).toEqual(before);await u.click(screen.getByRole("button",{name:"확인한 입력 저장"}));
  await screen.findByRole("button",{name:"점검 요청 화면으로"});const saved=await metrics();expect(saved.counts).toEqual(before.counts);
  expect(saved.quota_count).toBe(before.quota_count);expect(saved.history_count).toBe(before.history_count+1);
  const saveCall=f.fetcher.mock.calls.find(([p])=>new URL(String(p)).pathname===freshPolicy.routes.save.path)!;
  const answers=JSON.parse(String(saveCall[1]?.body)).answers;
  await u.click(screen.getByRole("button",{name:"점검 요청 화면으로"}));await u.click(await screen.findByRole("button",{name:"저장한 입력으로 점검 준비"}));
  await screen.findByRole("button",{name:"확인한 입력으로 루틴 점검"});const prepared=await metrics();expect(prepared.counts).toEqual(saved.counts);expect(prepared.quota_count).toBe(saved.quota_count);
  await u.click(screen.getByRole("button",{name:"확인한 입력으로 루틴 점검"}));
  expect(JSON.parse(await (await network(origin+"/__fixture/held")).text())).toEqual({held:true});
  const committed=await metrics();expect(committed.counts).toEqual({decision:2,result:2,action:0});expect(committed.quota_count).toBe(before.quota_count+1);
  expect(screen.queryByRole("heading",{name:"저장된 새 점검 결과"})).not.toBeInTheDocument();
  await u.click(screen.getByRole("button",{name:scenario==="navigation_close"?"홈":"‹ 홈으로"}));
  // The native navigation leaves routine; the child close returns to its
  // consent/journey connection screen, preserving the same account workspace.
  await screen.findByRole("heading",{name:scenario==="navigation_close"?"내 루틴을 이어서 확인해요":"상태·루틴 점검"});
  await waitFor(()=>expect((resumeSignal as AbortSignal|null)?.aborted).toBe(true));
  await network(origin+"/__fixture/release");await act(async()=>{await c.settled();});
  expect(owner.snapshot().connection).toBe(connection);expect(owner.snapshot().state).toBe("ready");expect(c.isCurrent()).toBe(true);
  expect(screen.queryByRole("heading",{name:"저장된 새 점검 결과"})).not.toBeInTheDocument();expect(await metrics()).toEqual(committed);
  // Explicit recovery of the retained exact context in the SAME account/native
  // workspace. This optional review mount is not an operating app deep link.
  cleanup();const status=await c.journey.consent.read(),j=await c.journey.openJourney(status);
  if(!context)throw new Error("Original server-selected terminal context required");
  const target=context as NextDecisionContext,t=j.terminal(target),retained=parseTerminalFreshView(await t.fresh.read(),target.next_ref);
  expect(retained.observation).toEqual(observation);expect(retained.answers).toEqual(answers);
  render(<StrictMode><OriginalTerminal journey={j} terminal={t} context={target}/></StrictMode>);
  await screen.findByRole("heading",{name:"저장된 새 점검 결과"});expect(screen.queryByRole("button",{name:"새 현재 상태 입력"})).not.toBeInTheDocument();
  const done=parseTerminalPromotionView(completed,target.next_ref),result=parseMirayRoutineDelivery(done.result);
  expect(result.state).toBe("available");if(result.state!=="available")throw new Error("Original full result required");
  const section=result.result.result.sections.find(s=>s.type==="ingredient_plan");expect(section?.items).toHaveLength(6);
  expect(await metrics()).toEqual(committed);await u.click(screen.getByRole("button",{name:"이후 실제 사용·상태 확인"}));
  expect(await screen.findByLabelText("현재 실제 사용 빈도")).toHaveValue("");expect(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"})).toBeDisabled();
  expect(await metrics()).toEqual(committed);expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(ciphertext);expect(f.authority()).toEqual(authority);
  expect(await f.metrics()).toMatchObject({security_reads:0,operations:[],unsafe:false});expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  for(const path of [freshPolicy.routes.save.path,promotionPolicy.routes.promote.path,promotionPolicy.routes.resume.path])expect(f.fetcher.mock.calls.filter(([p])=>new URL(String(p)).pathname===path)).toHaveLength(1);
  writeProof({same_original_owner_and_workspace:true,original_input_exact:true,original_committed_result_recovered:true,
    response_aborted:true,automatic_retry:0,second_engine_dispatch:0,actual_use_count:0,actual_engine_result_ingredient_count:6,final_metrics:committed});
});
