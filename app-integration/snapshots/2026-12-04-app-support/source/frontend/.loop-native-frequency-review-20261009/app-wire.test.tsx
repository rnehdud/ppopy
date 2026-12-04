/** Held native entry → original AppAuth frequency/home → mock CapacitorHttp → real loopback HTTP/disposable PG. No OS/TLS/member/iPhone E2E. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within,waitFor,act} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import {APP_SESSION_VAULT_VERSION} from "../src/appSessionVault";
import consentPolicy from "../../skin_engine/config/app_history_consent.json";
const io=vi.hoisted(()=>({raw:null as string|null,fetcher:vi.fn<typeof fetch>(),nativeRequest:vi.fn(),constructs:0}));
vi.mock("../src/iosProductTextRecognizer",()=>({recognizeProductText:vi.fn()}));
vi.mock("../src/iosAppleIdentity",()=>({getIOSAppleIDToken:vi.fn()}));
vi.mock("../src/iosGoogleIdentity",()=>({getIOSGoogleIDToken:vi.fn()}));
vi.mock("../src/iosKakaoIdentity",()=>({getIOSKakaoAccessToken:vi.fn()}));
vi.mock("../src/iosCatalogSearch",()=>({searchNativeIOSCatalog:vi.fn()}));
vi.mock("../src/iosProductWebSearch",()=>({nativeIOSWebSearchAvailable:()=>false,searchNativeIOSWebProducts:vi.fn()}));
vi.mock("../src/iosSessionVaultStore",()=>({createNativeIOSKeychainStore:()=>({get:async()=>io.raw,set:vi.fn(),remove:vi.fn()})}));
vi.mock("../src/iosAppAuthFetcher",()=>({APP_AUTH_TEST_API_ORIGIN:"https://api.example.invalid",createIOSAppAuthFetcher:()=>io.fetcher}));
vi.mock("@capacitor/core",async importActual=>{
  const actual=await importActual<typeof import("@capacitor/core")>();
  return {...actual,Capacitor:{...actual.Capacitor,isNativePlatform:()=>true,getPlatform:()=>"ios"},CapacitorHttp:{...actual.CapacitorHttp,request:io.nativeRequest}};
});
vi.mock("../src/mirayOriginalLoopTest",async importActual=>{
  const original=await importActual<typeof import("../src/mirayOriginalLoopTest")>();
  return {...original,createOriginalLoopTestFactory:(options:Parameters<typeof original.createOriginalLoopTestFactory>[0])=>{
    const factory=original.createOriginalLoopTestFactory(options);return (member:Parameters<typeof factory>[0])=>{io.constructs++;return factory(member);};
  }};
});
import {parseTestLoopStateView} from "../src/mirayClosedLoopStateTest";
import {intakeSteps} from "../src/mirayClosedLoopIntake";
configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.fetcher.mockReset();io.nativeRequest.mockReset();});
it("returns through held native transport from explicit correction to canonical home and a fresh full engine decision",async()=>{
  const base=process.env.FREQUENCY_APP_UI_BASE,kind=process.env.FREQUENCY_APP_UI_CASE;
  if(!base || !kind)throw new Error("Disposable original TEST PG required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://api.example.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  const requests:{method:string;path:string}[]=[],states:unknown[]=[];io.constructs=0;
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"SYNTHETIC_LOCAL_HTTP_BEARER_00000001",expires_at:"2099-01-01T00:00:00Z"});
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST"])vi.stubEnv(key,"true");
  vi.stubEnv("VITE_APP_MODE","app_auth_test");vi.stubEnv("VITE_APP_LOOP_NATIVE_TEST_REVIEW","true");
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
  io.fetcher.mockImplementation(fetcher);
  io.nativeRequest.mockImplementation(async({url,method,headers,data}:{url:string;method:string;headers:Record<string,string>;data:unknown})=>{
    const response=await fetcher(url,{method,headers,body:data===undefined?undefined:JSON.stringify(data),credentials:"omit",cache:"no-store",redirect:"error"});
    return {url,status:response.status,headers:Object.fromEntries(response.headers.entries()),data:await response.text()};
  });
  const {default:Entry}=await import("../src/AppAuthLoopNativeTestReview"),user=userEvent.setup();
  const view=render(<StrictMode><Entry/></StrictMode>);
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
    expect(io.constructs).toBe(1);expect(await metrics()).toEqual(corrected);
    if(kind.startsWith("withdraw_")){
      const navigate=async(name:string)=>user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name}));
      await navigate("마이");
      await user.click(await screen.findByRole("button",{name:"이력 저장 동의 철회"}));
      expect(await metrics()).toEqual(corrected);
      await user.click(screen.getByRole("button",{name:"철회하고 이력 파기 시작"}));
      if(kind==="withdraw_ack_lost"){
        await screen.findByText("철회 처리 결과를 확인하지 못했어요. 자동으로 다시 요청하지 않아요. 이력 저장 동의를 다시 확인해 주세요.");
        expect(requests.filter(r=>r.path===consentPolicy.http.path && r.method==="POST")).toHaveLength(1);
        await user.click(screen.getByRole("button",{name:"이력 저장 동의 다시 확인"}));
      }
      await screen.findByText("이력 저장에 동의하지 않은 상태예요.");
      const after=await metrics(),nativeCalls=io.nativeRequest.mock.calls.length;
      expect(after.engine_calls).toBe(1);expect(after.quota_count).toBe(1);
      expect(after.actual_actions).toBe(1);expect(after.corrections).toBe(1);
      expect(after.history_consent_state).toBe("not_consented");expect(after.history_end_events).toBe(1);
      expect(after.pending_delete_records).toBe(after.history_count);
      await navigate("홈");
      expect(screen.queryByRole("button",{name:"현재 상태로 루틴 점검"})).not.toBeInTheDocument();
      expect(screen.queryByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"})).not.toBeInTheDocument();
      expect(io.nativeRequest.mock.calls.length).toBe(nativeCalls);expect(await metrics()).toEqual(after);
      expect(requests.filter(r=>r.path===consentPolicy.http.path && r.method==="POST")).toHaveLength(1);
    }else{
    await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
    await user.click(screen.getByText("사용 정보 보기"));expect(screen.getByLabelText(/최근 7일 사용 빈도/)).toHaveValue(kind==="later_edit"?"3":"2");
    await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"홈"}));
    await user.click(screen.getByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});
    expect(io.constructs).toBe(2);const current=parseTestLoopStateView(states.at(-1));expect(current.context.portfolio_revision).toBe(kind==="later_edit"?3:2);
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
  }
  expect(requests.filter(r=>r.path.endsWith("test-frequency") && r.method==="POST")).toHaveLength(1);
  expect(requests.some(r=>r.path==="/api/v1/app/portfolio" && r.method!=="GET")).toBe(false);
  const loopRequests=requests.filter(r=>r.path.startsWith("/api/v1/app/loop/"));
  expect(io.nativeRequest.mock.calls.length).toBe(loopRequests.length);
  expect(io.nativeRequest.mock.calls.filter(([request])=>request.url.endsWith("test-frequency") && request.method==="POST")).toHaveLength(1);
  expect(io.nativeRequest.mock.calls.every(([request])=>request.url.startsWith(synthetic+"/api/v1/app/loop/"))).toBe(true);
  writeFileSync(process.env.FREQUENCY_APP_UI_PROOF!,JSON.stringify({result:"PASS",case:kind,requests,metrics:await metrics(),constructs:io.constructs,native_sdk_calls:io.nativeRequest.mock.calls.length,loop_requests:loopRequests.length,native_frequency_post_calls:1,correction_confirms_actual_use:false,canonical_account_read:true,actual_member_server_kms_device_e2e:false},null,2)+"\n",{flag:"wx"});
  view?.unmount();
});
