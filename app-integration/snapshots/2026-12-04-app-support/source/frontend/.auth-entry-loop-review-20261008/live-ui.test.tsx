/** Actual AppAuthTest, shell, consent read, loop UI/adapters/engine. Authority/full intake are synthetic. */
import {StrictMode} from "react";
import {afterEach,expect,it} from "vitest";
import {cleanup,configure,render,screen,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import {parseClosedLoopEpisode} from "../src/mirayClosedLoop";
import {APP_SESSION_VAULT_VERSION} from "../src/appSessionVault";
import consentPolicy from "../../skin_engine/config/app_history_consent.json";
const io=vi.hoisted(()=>({raw:null as string|null,fetcher:vi.fn<typeof fetch>()}));
vi.mock("../src/iosProductTextRecognizer",()=>({recognizeProductText:vi.fn()}));
vi.mock("../src/iosAppleIdentity",()=>({getIOSAppleIDToken:vi.fn()}));
vi.mock("../src/iosGoogleIdentity",()=>({getIOSGoogleIDToken:vi.fn()}));
vi.mock("../src/iosKakaoIdentity",()=>({getIOSKakaoAccessToken:vi.fn()}));
vi.mock("../src/iosCatalogSearch",()=>({searchNativeIOSCatalog:vi.fn()}));
vi.mock("../src/iosProductWebSearch",()=>({nativeIOSWebSearchAvailable:()=>false,searchNativeIOSWebProducts:vi.fn()}));
vi.mock("../src/iosSessionVaultStore",()=>({createNativeIOSKeychainStore:()=>({get:async()=>io.raw,set:vi.fn(),remove:vi.fn()})}));
vi.mock("../src/iosAppAuthFetcher",()=>({APP_AUTH_TEST_API_ORIGIN:"https://auth-entry.invalid",createIOSAppAuthFetcher:()=>io.fetcher}));
import {createAccountEntryHttpReviewStore} from "../src/mirayClosedLoopEntryHttpReview";
import {createAccountEpisodeHttpReviewStore} from "../src/mirayClosedLoopEpisodeHttpReview";
import {parseLoopEntryView} from "../src/mirayClosedLoopEntry";
import policy from "../../skin_engine/config/miray_closed_loop_entry_http_review.json";
import episodePolicy from "../../skin_engine/config/miray_closed_loop_episode_http_review.json";

configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.fetcher.mockReset();});
it("binds the root entry to original consent/account, recovers a full result, and stores only explicit use/fresh state",async()=>{
  const base=process.env.AUTH_ENTRY_LOOP_UI_PG_BASE,kind=process.env.AUTH_ENTRY_LOOP_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PG case required; no mocked entry fallback");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://auth-entry.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  let active=true;
  const requests:{method:string;path:string}[]=[],responses:unknown[]=[],episodes:unknown[]=[];
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"r".repeat(48),expires_at:"2099-01-01T00:00:00Z"});
  vi.stubEnv("VITE_APP_PORTFOLIO_TEST","true");vi.stubEnv("VITE_APP_SKIN_STATE_TEST","true");vi.stubEnv("VITE_APP_HISTORY_CONSENT_TEST",kind==="flags_closed"?"false":"true");
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));
    if(!active||![synthetic,origin].includes(url.origin)||!["/api/v1/app/auth/session",consentPolicy.http.path,"/api/v1/app/portfolio",...Object.values(policy.routes).map(r=>r.path),...Object.values(episodePolicy.routes).map(r=>r.path)].includes(url.pathname))throw new Error("Exact synthetic local routes required");
    requests.push({method:init?.method??"GET",path:url.pathname});
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Mapping target changed");
    if(url.pathname===policy.routes.submit.path)responses.push(await response.clone().json());
    if(Object.values(episodePolicy.routes).some(r=>r.path===url.pathname))episodes.push(await response.clone().json());
    if(kind==="account_changed" && url.pathname===policy.routes.read.path)io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"replacement_"+"t".repeat(48),expires_at:"2099-01-01T00:00:00Z"});
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  io.fetcher.mockImplementation(fetcher);
  const ports=()=>({entry:createAccountEntryHttpReviewStore({baseUrl:base,fetcher,loadToken:async()=>active?"r".repeat(48):null,onMemberChanged:()=>{active=false;}}),
    episode:createAccountEpisodeHttpReviewStore({baseUrl:base,fetcher,loadToken:async()=>active?"r".repeat(48):null,onMemberChanged:()=>{active=false;}})});
  const {default:Entry}=await import("../src/AppAuthTest");
  const user=userEvent.setup();
  const open=async()=>{
    await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
    const before=await metrics();await user.click(await screen.findByRole("button",{name:"현재 상태로 루틴 점검"}));
    return before;
  };
  const view=render(<StrictMode><Entry routineReview={ports()}/></StrictMode>);
  if(["not_consented","flags_closed","history_read_failure"].includes(kind)){
    await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
    await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"마이"}));
    if(kind==="not_consented")await screen.findByText("이력 저장에 동의하지 않은 상태예요.");
    if(kind==="history_read_failure")await screen.findByText("이력 저장 동의를 확인하지 못했어요. 확인 전에는 답변을 계정 이력에 저장하지 않아요.");
    expect(screen.queryByRole("button",{name:"현재 상태로 루틴 점검"})).not.toBeInTheDocument();
    expect(screen.queryByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"})).not.toBeInTheDocument();
    expect(requests.some(r=>Object.values(policy.routes).some(p=>p.path===r.path))).toBe(false);
    expect(requests.some(r=>r.method==="POST")).toBe(false);
    expect((await metrics()).counts).toEqual({decision:0,result:0,action:0});
    expect((await metrics()).engine_calls).toBe(0);
    if(kind==="flags_closed")expect(requests.some(r=>r.path===consentPolicy.http.path)).toBe(false);
    writeFileSync(process.env.AUTH_ENTRY_LOOP_UI_PG_PROOF!,JSON.stringify({case:kind,requests,consent_or_closed_flag_holds_loop:true,operating_E2E:false},null,2)+"\n",{flag:"wx"});return;
  }
  const before=await open();
  if(kind==="account_changed"){
    await screen.findByRole("heading",{name:"로그인 상태를 다시 확인해 주세요"});
    expect(screen.queryByRole("button",{name:"현재 상태 입력 시작"})).not.toBeInTheDocument();
    expect(requests.some(r=>r.method==="POST")).toBe(false);expect((await metrics()).engine_calls).toBe(0);
    writeFileSync(process.env.AUTH_ENTRY_LOOP_UI_PG_PROOF!,JSON.stringify({case:kind,requests,original_member_retired:true,late_projection_withheld:true,operating_E2E:false},null,2)+"\n",{flag:"wx"});return;
  }
  if(kind==="revision_changed"){
    await screen.findByRole("alert");expect(screen.queryByRole("button",{name:"현재 상태 입력 시작"})).not.toBeInTheDocument();
    expect(screen.queryByRole("heading",{name:"6성분 케어 계획"})).not.toBeInTheDocument();
    const final=await metrics();expect(final.counts).toEqual(before.counts);expect(final.engine_calls).toBe(0);expect(final.quota_count).toBe(0);expect(final.portfolio_revision).toBe(2);
  }else{
    await user.click(await screen.findByRole("button",{name:"현재 상태 입력 시작"}));
    expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");
    await user.selectOptions(screen.getByLabelText("피부 상태 여부"),kind==="unknown_discomfort"?"unknown":kind==="user_refused"?"user_refused":"reported");
    await user.selectOptions(screen.getByLabelText("사용 후 불편감"),kind.includes("discomfort")?"reported":"none_reported");
    if(kind.includes("discomfort")){
      expect(screen.getByRole("button",{name:"다음"})).toBeDisabled();expect((await metrics()).counts).toEqual(before.counts);
      await user.click(screen.getByRole("checkbox",{name:"따가움"}));await user.click(screen.getByRole("button",{name:"다음"}));
    }
    expect(screen.queryByLabelText("지속 양상")).not.toBeInTheDocument();expect(screen.queryByLabelText("민감 경험")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(before);
    await user.click(screen.getByRole("button",{name:"현재 상태 저장·루틴 점검"}));
    const complete=kind==="reported";
    if(complete){
      await screen.findByRole("heading",{name:"점검 결과를 확인했어요"});
      expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
      expect(within(screen.getByRole("heading",{name:"현재 제품 평가"}).closest("section")!).getAllByRole("listitem")).toHaveLength(2);
      const done=parseLoopEntryView(responses[0]);expect(done.status).toBe("completed");expect(done.context?.portfolio_revision).toBe(1);
      const saved=await metrics();expect(saved.counts).toEqual({decision:1,result:1,action:0});expect(saved.engine_calls).toBe(1);
      view.unmount();const fresh=ports();render(<StrictMode><Entry routineReview={fresh}/></StrictMode>);await open();
      await user.click(await screen.findByRole("button",{name:"이후 실제 사용·상태 확인"}));
      await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});expect(await metrics()).toEqual(saved);
      expect(screen.getByLabelText("현재 실제 사용 빈도")).toHaveValue("");
      expect(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"})).toBeDisabled();
      const recovered=parseLoopEntryView(await fresh.entry.recover!(done.context!.entry_ref));
      expect(recovered).toEqual(done);expect(await metrics()).toEqual(saved);
      expect(screen.queryByRole("button",{name:"현재 상태 입력 시작"})).not.toBeInTheDocument();
      let current=parseClosedLoopEpisode(episodes.at(-1));
      expect(current.actual_actions).toHaveLength(0);expect(current.actual_use_questions.length).toBeGreaterThan(0);
      while(current.actual_use_questions.length){
        const question=current.actual_use_questions[0];
        expect(screen.getByLabelText("현재 실제 사용 빈도")).toHaveValue("");
        const prior=await metrics();await user.selectOptions(screen.getByLabelText("현재 실제 사용 빈도"),question.previous_frequency);
        expect(await metrics()).toEqual(prior);
        await user.click(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"}));
        await vi.waitFor(()=>{expect(parseClosedLoopEpisode(episodes.at(-1)).actual_use_questions.length).toBeLessThan(current.actual_use_questions.length);});
        current=parseClosedLoopEpisode(episodes.at(-1));
        await vi.waitFor(()=>expect(screen.queryByRole("status",{name:"이력을 확인하는 중이에요."})).not.toBeInTheDocument());
      }
      expect((await metrics()).counts.action).toBeGreaterThan(0);
      await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));
      expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");
      await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"none_reported");
      await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
      const prior=await metrics();await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(prior);
      await user.click(screen.getByRole("button",{name:"후속 상태 이력 저장"}));await screen.findByRole("heading",{name:"후속 상태를 저장했어요"});
      expect(parseClosedLoopEpisode(episodes.at(-1)).followup).not.toBeNull();expect((await metrics()).engine_calls).toBe(1);

    }else{
      await screen.findByText("현재 정보로는 조정안을 확정하지 않았어요.");
      expect(screen.queryByRole("heading",{name:"6성분 케어 계획"})).not.toBeInTheDocument();
      expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
      const held=await metrics();expect(held.counts).toEqual({decision:0,result:0,action:0});expect(held.engine_calls).toBe(kind==="reported_discomfort"?1:0);
      const deferred=parseLoopEntryView(responses[0]);expect(deferred.status).toBe("deferred");
      if(kind==="reported_discomfort")expect(deferred.reason).toBe("decision_abstained");
    }
  }
  expect(requests.filter(r=>r.method==="POST")).toHaveLength(kind==="reported"?3+parseClosedLoopEpisode(episodes.at(-1)).actual_actions.length:kind==="revision_changed"?0:1);
  expect(requests.some(r=>r.method==="PUT")).toBe(false);
  writeFileSync(process.env.AUTH_ENTRY_LOOP_UI_PG_PROOF!,JSON.stringify({case:kind,requests,final_metrics:await metrics(),
    core_questions:2,conditional_detail:kind.includes("discomfort")?1:0,actual_use_only_after_explicit_confirmation:kind==="reported",
    full_two_product_engine:kind==="reported",safe_engine_abstention:kind==="reported_discomfort",separate_explicit_final_confirmation:true,
    actual_membership_consent_native_store_device_E2E:false},null,2)+"\n",{flag:"wx"});
  active=false;
});
