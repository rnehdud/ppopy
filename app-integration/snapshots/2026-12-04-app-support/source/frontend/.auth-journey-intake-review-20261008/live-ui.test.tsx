/** Actual AppAuth root and retained full-input providers, with synthetic session/AES/admin PG. */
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
import {createClosedLoopJourneyHttpReviewStore} from "../src/mirayClosedLoopJourneyReview";

import {parseLoopEntryView} from "../src/mirayClosedLoopEntry";
import policy from "../../skin_engine/config/miray_closed_loop_entry_http_review.json";
import episodePolicy from "../../skin_engine/config/miray_closed_loop_episode_http_review.json";

configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.fetcher.mockReset();});
import entryInputPolicy from "../../skin_engine/config/miray_closed_loop_entry_intake_http_review.json";
import nextPolicy from "../../skin_engine/config/miray_closed_loop_next_review.json";
import intakePolicy from "../../skin_engine/config/miray_closed_loop_intake_ui_review.json";
import precheckPolicy from "../../skin_engine/config/miray_closed_loop_next_precheck_review.json";
import {intakeSteps} from "../src/mirayClosedLoopIntake";
it("keeps explicit full intake and subsequent decisions in the original account/consent journey",async()=>{
  const base=process.env.AUTH_JOURNEY_INTAKE_PG_BASE,kind=process.env.AUTH_JOURNEY_INTAKE_PG_CASE;
  if(!base||!kind)throw new Error("Disposable PG required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://auth-entry.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  const paths=["/api/v1/app/auth/session",consentPolicy.http.path,"/api/v1/app/portfolio",precheckPolicy.route.path,
    ...[policy,episodePolicy,entryInputPolicy,nextPolicy,intakePolicy].flatMap(c=>Object.values(c.routes).map(r=>r.path))];
  const requests:{method:string;path:string}[]=[],entries:unknown[]=[],episodes:unknown[]=[],nextReplies:unknown[]=[];
  let active=true,constructs=0;
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"r".repeat(48),expires_at:"2099-01-01T00:00:00Z"});
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST"])vi.stubEnv(key,"true");
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));if(!active||![origin,synthetic].includes(url.origin)||!paths.includes(url.pathname))throw new Error("Exact local route required: "+url.pathname);
    requests.push({method:init?.method??"GET",path:url.pathname});
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Target changed");
    if(url.pathname===policy.routes.submit.path)entries.push(await response.clone().json());
    if(Object.values(episodePolicy.routes).some(r=>r.path===url.pathname))episodes.push(await response.clone().json());
    if(Object.values(nextPolicy.routes).some(r=>r.path===url.pathname))nextReplies.push(await response.clone().json());
    if(kind==="next_account_changed" && url.pathname===precheckPolicy.route.path)io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"replacement_"+"t".repeat(48),expires_at:"2099-01-01T00:00:00Z"});
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  io.fetcher.mockImplementation(fetcher);
  const factory=()=>{constructs++;return createClosedLoopJourneyHttpReviewStore({baseUrl:base,fetcher,loadToken:async()=>active?"r".repeat(48):null,onMemberChanged:()=>{active=false;}});};
  const {default:Entry}=await import("../src/AppAuthTest");const user=userEvent.setup();
  const mount=()=>render(<StrictMode><Entry routineReview={{journey:factory}}/></StrictMode>);
  let view=mount();await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);expect(constructs).toBe(0);
  const initial=await metrics();await user.click(screen.getByRole("button",{name:"현재 상태로 루틴 점검"}));
  if(kind==="revision_changed"){
    await user.click(await screen.findByRole("button",{name:"점검 입력 확인"}));
    await screen.findByRole("alert");expect(screen.queryByRole("button",{name:"점검 입력 확인"})).not.toBeInTheDocument();
    expect(await metrics()).toEqual(initial);expect(requests.some(r=>r.method==="POST")).toBe(false);
  }else{
    await user.click(await screen.findByRole("button",{name:"점검 입력 확인"}));
    await screen.findByLabelText("피부 상태 여부");expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");
    await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"reported");await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
    await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(initial);
    const fill=async(second=false)=>{
      for(const step of intakeSteps){
        await screen.findByRole("heading",{name:step.title});
        if(step.id==="priorities"){
          await user.click(screen.getByRole("checkbox",{name:second?"겉도는 유분":"피부결과 오돌토돌함"}));
          await user.click(screen.getByRole("button",{name:"선택한 답변 확인"}));
        }else if(step.id==="habits")await user.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
        else await user.click(screen.getByRole("button",{name:step.id==="products"?"모두 등록했어요":step.id==="history"?"없어요":step.id==="actives"?"둘 다 사용하지 않아요":step.id==="treatment"?"받지 않아요":"0 — 느끼지 않아요"}));
      }
      await screen.findByRole("heading",{name:"점검 입력을 확인했어요"});
      const before=await metrics();await user.click(screen.getByRole("button",{name:"확인한 입력 저장"}));
      await screen.findByRole("heading",{name:"이번 상태에 연결된 입력을 확인했어요"});
      const saved=await metrics();expect(saved.engine_calls).toBe(before.engine_calls);expect(saved.counts).toEqual(before.counts);
      await user.click(screen.getByRole("button",{name:"점검 요청 화면으로"}));
    };
    await fill();await user.click(await screen.findByRole("button",{name:"현재 상태 저장·루틴 점검"}));
    await screen.findByRole("heading",{name:"점검 결과를 확인했어요"});
    expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
    expect(within(screen.getByRole("heading",{name:"현재 제품 평가"}).closest("section")!).getAllByRole("listitem")).toHaveLength(2);
    const done=parseLoopEntryView(entries.at(-1)),saved=await metrics();expect(saved.engine_calls).toBe(1);expect(saved.counts.action).toBe(0);
    // Reopen the real root without reusing the retired journey or fabricating answers.
    view.unmount();view=mount();await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
    expect(constructs).toBe(1);await user.click(screen.getByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));
    await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});expect(constructs).toBe(2);expect(await metrics()).toEqual(saved);
    let current=parseClosedLoopEpisode(episodes.at(-1));expect(current.decision_ref).toBe(done.decision_ref);
    while(current.actual_use_questions.length){
      expect(screen.getByLabelText("현재 실제 사용 빈도")).toHaveValue("");const before=await metrics();
      await user.selectOptions(screen.getByLabelText("현재 실제 사용 빈도"),current.actual_use_questions[0].previous_frequency);
      expect(await metrics()).toEqual(before);await user.click(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"}));
      await vi.waitFor(()=>expect(parseClosedLoopEpisode(episodes.at(-1)).actual_use_questions.length).toBeLessThan(current.actual_use_questions.length));
      current=parseClosedLoopEpisode(episodes.at(-1));
    }
    await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));
    await user.selectOptions(screen.getByLabelText("피부 상태 여부"),kind==="unknown_followup"?"unknown":kind==="refused_followup"?"user_refused":"reported");
    await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");await user.click(screen.getByRole("button",{name:"확인 마치기"}));
    await user.click(screen.getByRole("button",{name:"후속 상태 이력 저장"}));await screen.findByRole("heading",{name:"후속 상태를 저장했어요"});
    const followup=await metrics();expect(followup.engine_calls).toBe(1);
    await user.click(screen.getByRole("button",{name:"다음 루틴 점검으로"}));
    await user.click(await screen.findByRole("button",{name:"점검 입력 확인"}));
    if(kind==="next_account_changed"){
      await screen.findByRole("heading",{name:"로그인 상태를 다시 확인해 주세요"});
      expect(requests.some(r=>r.path===intakePolicy.routes.read.path)).toBe(false);expect(await metrics()).toEqual(followup);
    }else if(kind!=="complete"){
      await screen.findByRole("heading",{name:"현재 정보로는 다음 점검을 보류해요"});
      expect(screen.queryByRole("heading",{name:intakeSteps[0].title})).not.toBeInTheDocument();
      expect(screen.queryByLabelText("피부 상태 여부")).not.toBeInTheDocument();expect(await metrics()).toEqual(followup);
      expect(requests.some(r=>r.path===intakePolicy.routes.read.path)).toBe(false);
    }else{
      await fill(true);await user.click(await screen.findByRole("button",{name:"정보 확인 후 다음 점검 요청"}));
      await screen.findByRole("heading",{name:"다음 루틴 점검을 저장했어요"});const completed=nextReplies.at(-1) as {decision_ref:string};
      expect(completed.decision_ref).not.toBe(done.decision_ref);const advanced=await metrics();expect(advanced.engine_calls).toBe(2);expect(advanced.counts.decision).toBe(2);
      await user.click(screen.getByRole("button",{name:"새 점검 이력으로"}));
      await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});
      await vi.waitFor(()=>expect(parseClosedLoopEpisode(episodes.at(-1)).decision_ref).toBe(completed.decision_ref));
      expect(parseClosedLoopEpisode(episodes.at(-1)).actual_actions).toHaveLength(0);expect(parseClosedLoopEpisode(episodes.at(-1)).followup).toBeNull();
      expect(await metrics()).toEqual(advanced);expect(constructs).toBe(2);
      await user.click(screen.getByRole("button",{name:"‹ 홈으로"}));
      await user.click(await screen.findByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));
      await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});expect(constructs).toBe(3);expect(await metrics()).toEqual(advanced);
    }
  }
  writeFileSync(process.env.AUTH_JOURNEY_INTAKE_PG_PROOF!,JSON.stringify({case:kind,requests,final:await metrics(),constructs,
    core_questions:2,full_intake_retained_before_dispatch:true,actual_use_requires_explicit_confirmation:true,
    next_decision_has_fresh_episode_port:kind==="complete",operating_member_server_device_E2E:false},null,2)+"\n",{flag:"wx"});
  view.unmount();active=false;
});
