/** Actual AppAuth root and original TEST encrypted-store/full-engine ports. Synthetic session/KMS and disposable PG only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within,waitFor,act} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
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
import {createOriginalLoopTestFactory} from "../src/mirayOriginalLoopTest";
import {parseTestLoopStateView} from "../src/mirayClosedLoopStateTest";
import {intakeSteps} from "../src/mirayClosedLoopIntake";
configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.fetcher.mockReset();});
it("returns from explicit original correction to a canonical account read and a fresh engine decision",async()=>{
  const base=process.env.FREQUENCY_APP_UI_BASE,kind=process.env.FREQUENCY_APP_UI_CASE;
  if(!base || !kind)throw new Error("Disposable original TEST PG required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://auth-entry.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  const requests:{method:string;path:string}[]=[],states:unknown[]=[];let constructs=0,view:ReturnType<typeof render>|undefined;
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"SYNTHETIC_LOCAL_HTTP_BEARER_00000001",expires_at:"2099-01-01T00:00:00Z"});
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST"])vi.stubEnv(key,"true");
  const paths=["/api/v1/app/auth/session",consentPolicy.http.path,"/api/v1/app/portfolio","/api/v1/app/loop/test-state","/api/v1/app/loop/test-state/registration","/api/v1/app/loop/test-state/actual","/api/v1/app/loop/test-state/followup","/api/v1/app/loop/test-worker","/api/v1/app/loop/test-frequency"];
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));if(![origin,synthetic].includes(url.origin)||!paths.includes(url.pathname))throw new Error("Exact original TEST route required");
    requests.push({method:init?.method??"GET",path:url.pathname});const response=await network(origin+url.pathname,init);
    if(response.redirected || response.url!==origin+url.pathname)throw new Error("Original target changed");
    if(url.pathname.startsWith("/api/v1/app/loop/test-state") && response.status===200)states.push(await response.clone().json());
    if(url.pathname.endsWith("test-frequency") && init?.method==="POST"){
      if(kind==="member_changed_confirm")io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"replacement_"+"t".repeat(48),expires_at:"2099-01-01T00:00:00Z"});
      if(kind==="unmount_confirm")await act(async()=>{view!.unmount();});
    }
    return new Response(response.body,{status:response.status,headers:response.headers});
  };
  io.fetcher.mockImplementation(fetcher);const create=createOriginalLoopTestFactory({baseUrl:base,fetcher});
  const factory:typeof create=member=>{constructs++;return create(member);};
  const {default:Entry}=await import("../src/AppAuthTest"),user=userEvent.setup();
  view=render(<StrictMode><Entry routineReview={{original:factory}}/></StrictMode>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);const initial=await metrics();
  expect(initial.engine_calls).toBe(1);expect(initial.actual_actions).toBe(1);expect(initial.portfolio_revision).toBe(1);
  await user.click(screen.getByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));
  await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});const first=parseTestLoopStateView(states.at(-1)).episode!;
  expect(first.actual_actions[0].frequency).toBe("2");expect(first.portfolio_revision).toBe(1);
  await user.click(await screen.findByRole("button",{name:"확인한 사용 빈도와 입력값 비교"}));
  const check=await screen.findByRole("checkbox",{name:"직접 확인한 빈도를 현재 입력값에 반영할게요"});
  expect(await metrics()).toEqual(initial);expect(screen.getByRole("button",{name:"주 2일로 입력 빈도 정정"})).toBeDisabled();
  await user.click(check);expect(await metrics()).toEqual(initial);
  await user.click(screen.getByRole("button",{name:"주 2일로 입력 빈도 정정"}));
  if(kind==="member_changed_confirm"){
    await screen.findByRole("heading",{name:"로그인 상태를 다시 확인해 주세요"});
    expect(screen.queryByText("빈도 정정 기록을 저장했어요.")).not.toBeInTheDocument();
  }else if(kind==="unmount_confirm"){
    await waitFor(()=>expect(document.body.textContent).not.toContain("빈도 정정 기록을 저장했어요."));
  }else{
    if(kind==="ack_lost" || kind==="close_uncertain"){
      await screen.findByRole("alert");expect(screen.queryByText("빈도 정정 기록을 저장했어요.")).not.toBeInTheDocument();
      expect(requests.filter(r=>r.path.endsWith("test-frequency") && r.method==="POST")).toHaveLength(1);
      if(kind==="ack_lost"){
        await user.click(screen.getByRole("button",{name:"최신 빈도 정정 기록 확인"}));
        await screen.findByRole("heading",{name:"정정할 빈도 차이가 없어요"});
      }
    }else await screen.findByText("빈도 정정 기록을 저장했어요.");
    const corrected=await metrics();expect(corrected.engine_calls).toBe(1);expect(corrected.actual_actions).toBe(1);expect(corrected.corrections).toBe(1);
    const reads=requests.filter(r=>r.path==="/api/v1/app/portfolio").length;
    await user.click(await screen.findByRole("button",{name:kind==="close_uncertain"?"‹ 실제 사용·상태 확인으로":"홈에서 최신 루틴 확인"}));
    if(kind==="stale_read"){
      await screen.findByRole("alert");expect(screen.queryByRole("button",{name:"현재 상태로 루틴 점검"})).not.toBeInTheDocument();
      expect(requests.filter(r=>r.path==="/api/v1/app/portfolio")).toHaveLength(reads+1);
      await user.click(screen.getByRole("button",{name:"다시 불러오기"}));
    }
    await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
    expect(requests.filter(r=>r.path==="/api/v1/app/portfolio")).toHaveLength(reads+(kind==="stale_read"?2:1));
    expect(constructs).toBe(1);expect(await metrics()).toEqual(corrected);
    await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
    await user.click(screen.getByText("사용 정보 보기"));expect(screen.getByLabelText(/최근 7일 사용 빈도/)).toHaveValue(kind==="later_edit"?"3":"2");
    await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"홈"}));
    await user.click(screen.getByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});
    expect(constructs).toBe(2);const current=parseTestLoopStateView(states.at(-1));expect(current.context.portfolio_revision).toBe(kind==="later_edit"?3:2);
    expect(current.episode!.actual_actions).toEqual(first.actual_actions);
    await user.click(await screen.findByRole("button",{name:"현재 상태 확인으로 계속"}));await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"reported");
    await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");await user.click(screen.getByRole("button",{name:"확인 마치기"}));
    expect(await metrics()).toEqual(corrected);await user.click(screen.getByRole("button",{name:"후속 상태 이력 저장"}));
    if(kind==="later_edit"){
      await screen.findByRole("alert");expect((await metrics()).engine_calls).toBe(1);
    }else{
      await screen.findByRole("heading",{name:"후속 상태를 저장했어요"});const followed=await metrics();expect(followed.engine_calls).toBe(1);
      await user.click(screen.getByRole("button",{name:"다음 루틴 점검으로"}));
      for(const step of intakeSteps){await screen.findByRole("heading",{name:step.title});
        if(step.id==="priorities"){await user.click(screen.getByRole("checkbox",{name:"겉도는 유분"}));await user.click(screen.getByRole("button",{name:"선택한 답변 확인"}));}
        else if(step.id==="habits")await user.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
        else await user.click(screen.getByRole("button",{name:step.id==="products"?"모두 등록했어요":step.id==="history"?"없어요":step.id==="actives"?"둘 다 사용하지 않아요":step.id==="treatment"?"받지 않아요":"0 — 느끼지 않아요"}));
      }
      await user.click(await screen.findByRole("button",{name:"확인한 입력으로 점검 준비"}));expect(await metrics()).toEqual(followed);
      await user.click(await screen.findByRole("button",{name:"입력 확인·루틴 점검"}));await screen.findByRole("heading",{name:"6성분 케어 계획"});
      expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
      expect((await metrics()).engine_calls).toBe(2);expect((await metrics()).actual_actions).toBe(1);
    }
  }
  expect(requests.filter(r=>r.path.endsWith("test-frequency") && r.method==="POST")).toHaveLength(1);
  expect(requests.some(r=>r.path==="/api/v1/app/portfolio" && r.method!=="GET")).toBe(false);
  writeFileSync(process.env.FREQUENCY_APP_UI_PROOF!,JSON.stringify({result:"PASS",case:kind,requests,metrics:await metrics(),constructs,correction_confirms_actual_use:false,canonical_account_read:true,actual_member_server_kms_device_e2e:false},null,2)+"\n",{flag:"wx"});
  view?.unmount();
});
