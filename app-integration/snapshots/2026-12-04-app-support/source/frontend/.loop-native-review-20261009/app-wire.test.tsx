/** Actual original app with held native entry and mocked CapacitorHttp → real loopback HTTP/PG. No OS/TLS/member/iPhone E2E. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within,waitFor} from "@testing-library/react";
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
it("connects held native entry through original app/member/consent/full engine and disposable PG",async()=>{
  const base=process.env.ORIGINAL_LOOP_UI_BASE,kind=process.env.ORIGINAL_LOOP_UI_CASE;
  if(!base||!kind)throw new Error("Disposable original TEST PG required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://api.example.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  const requests:{method:string;path:string}[]=[],states:unknown[]=[];io.constructs=0;
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"SYNTHETIC_LOCAL_HTTP_BEARER_00000001",expires_at:"2099-01-01T00:00:00Z"});
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST"])vi.stubEnv(key,"true");
  vi.stubEnv("VITE_APP_MODE","app_auth_test");vi.stubEnv("VITE_APP_LOOP_NATIVE_TEST_REVIEW","true");
  const paths=["/api/v1/app/auth/session",consentPolicy.http.path,"/api/v1/app/portfolio","/api/v1/app/loop/test-state","/api/v1/app/loop/test-state/registration","/api/v1/app/loop/test-state/actual","/api/v1/app/loop/test-state/followup","/api/v1/app/loop/test-worker"];
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));if(![origin,synthetic].includes(url.origin)||!paths.includes(url.pathname))throw new Error("Exact original TEST route required");
    requests.push({method:init?.method??"GET",path:url.pathname});const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Original target changed");
    if(url.pathname.startsWith("/api/v1/app/loop/test-state") && response.status===200){states.push(await response.clone().json());writeFileSync(process.env.ORIGINAL_LOOP_UI_PROOF!+".responses.json",JSON.stringify(states,null,2)+"\n");}
    if(kind==="member_changed_submit" && url.pathname.endsWith("test-worker") && init?.method==="POST")io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,session_token:"replacement_"+"t".repeat(48),expires_at:"2099-01-01T00:00:00Z"});
    return new Response(response.body,{status:response.status,headers:response.headers});
  };
  io.fetcher.mockImplementation(fetcher);
  io.nativeRequest.mockImplementation(async({url,method,headers,data}:{url:string;method:string;headers:Record<string,string>;data:unknown})=>{
    const response=await fetcher(url,{method,headers,body:data===undefined?undefined:JSON.stringify(data),credentials:"omit",cache:"no-store",redirect:"error"});
    return {url,status:response.status,headers:Object.fromEntries(response.headers.entries()),data:await response.text()};
  });
  const {default:Entry}=await import("../src/AppAuthLoopNativeTestReview"),user=userEvent.setup();
  const mount=()=>render(<StrictMode><Entry/></StrictMode>);let view=mount();
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);expect(io.constructs).toBe(0);const initial=await metrics();
  await user.click(screen.getByRole("button",{name:"현재 상태로 루틴 점검"}));
  if(kind==="revision_changed"){
    await screen.findByRole("alert");expect(screen.queryByLabelText("피부 상태 여부")).not.toBeInTheDocument();expect(await metrics()).toEqual(initial);expect(requests.some(r=>r.method==="POST")).toBe(false);
  }else{
    await user.selectOptions(await screen.findByLabelText("피부 상태 여부"),"reported");await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
    await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(initial);
    await user.click(screen.getByRole("button",{name:"상태 저장·점검 입력 확인"}));
    if(kind==="registration_ack_lost"){
      await screen.findByRole("alert");expect((await metrics()).engine_calls).toBe(0);await user.click(screen.getByRole("button",{name:"저장·점검 상태 확인"}));
    }
    const fill=async(second=false)=>{
      for(const step of intakeSteps){await screen.findByRole("heading",{name:step.title});
        if(step.id==="priorities"){await user.click(screen.getByRole("checkbox",{name:second?"겉도는 유분":"피부결과 오돌토돌함"}));await user.click(screen.getByRole("button",{name:"선택한 답변 확인"}));}
        else if(step.id==="habits")await user.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
        else await user.click(screen.getByRole("button",{name:step.id==="products"?"모두 등록했어요":step.id==="history"?"없어요":step.id==="actives"?"둘 다 사용하지 않아요":step.id==="treatment"?"받지 않아요":"0 — 느끼지 않아요"}));
      }
      const before=await metrics();await user.click(await screen.findByRole("button",{name:"확인한 입력으로 점검 준비"}));
      await screen.findByRole("button",{name:"입력 확인·루틴 점검"});expect(await metrics()).toEqual(before);
    };
    await fill();expect((await metrics()).engine_calls).toBe(0);await user.click(screen.getByRole("button",{name:"입력 확인·루틴 점검"}));
    if(kind==="member_changed_submit"){
      await screen.findByRole("heading",{name:"로그인 상태를 다시 확인해 주세요"});expect(screen.queryByRole("heading",{name:"6성분 케어 계획"})).not.toBeInTheDocument();expect((await metrics()).engine_calls).toBe(1);
    }else{
      await screen.findByRole("heading",{name:"6성분 케어 계획"});expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
      const saved=await metrics();expect(saved.engine_calls).toBe(1);expect(saved.actual_actions).toBe(0);const first=saved.decision_refs[0];
      view.unmount();view=mount();await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);expect(io.constructs).toBe(1);
      await user.click(screen.getByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});expect(io.constructs).toBe(2);expect(await metrics()).toEqual(saved);
      let e=parseTestLoopStateView(states.at(-1)).episode!;expect(e.decision_ref).toBe(first);
      while(e.actual_use_questions.length){const before=await metrics();await user.selectOptions(screen.getByLabelText("현재 실제 사용 빈도"),e.actual_use_questions[0].previous_frequency);expect(await metrics()).toEqual(before);
        await user.click(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"}));await waitFor(()=>expect(parseTestLoopStateView(states.at(-1)).episode!.actual_use_questions.length).toBeLessThan(e.actual_use_questions.length));e=parseTestLoopStateView(states.at(-1)).episode!;
      }
      await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));await user.selectOptions(screen.getByLabelText("피부 상태 여부"),kind==="unknown_followup"?"unknown":kind==="refused_followup"?"user_refused":"reported");await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
      await user.click(screen.getByRole("button",{name:"확인 마치기"}));await user.click(screen.getByRole("button",{name:"후속 상태 이력 저장"}));await screen.findByRole("heading",{name:"후속 상태를 저장했어요"});const followed=await metrics();expect(followed.engine_calls).toBe(1);
      const followupSnapshot=parseTestLoopStateView(states.at(-1)).snapshot!.snapshot_ref;
      expect(followupSnapshot).not.toBe(parseTestLoopStateView(states.find(v=>parseTestLoopStateView(v).snapshot!==null)).snapshot!.snapshot_ref);
      await user.click(screen.getByRole("button",{name:"다음 루틴 점검으로"}));
      if(kind==="unknown_followup" || kind==="refused_followup"){
        await screen.findByRole("heading",{name:"현재 정보로는 점검을 진행하지 않아요"});expect(screen.queryByRole("heading",{name:intakeSteps[0].title})).not.toBeInTheDocument();expect(await metrics()).toEqual(followed);
      }else{
        await fill(true);await user.click(screen.getByRole("button",{name:"입력 확인·루틴 점검"}));
        if(kind==="free"){
          await screen.findByRole("heading",{name:"현재 이용 한도로 점검을 시작하지 못했어요"});expect((await metrics()).engine_calls).toBe(1);
        }else{
          await screen.findByRole("heading",{name:"6성분 케어 계획"});const advanced=await metrics();expect(advanced.engine_calls).toBe(2);expect(advanced.decision_refs).toHaveLength(2);
          await user.click(screen.getByRole("button",{name:"실제 사용·현재 상태 확인"}));await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});
          const next=parseTestLoopStateView(states.at(-1)).episode!;expect(next.decision_ref).not.toBe(first);expect(next.actual_actions).toHaveLength(0);expect(next.followup).toBeNull();expect(parseTestLoopStateView(states.at(-1)).snapshot!.snapshot_ref).toBe(followupSnapshot);expect(await metrics()).toEqual(advanced);
        }
      }
    }
  }
  expect(requests.filter(r=>r.path.endsWith("/registration") && r.method==="POST")).toHaveLength(kind==="revision_changed"?0:1);
  writeFileSync(process.env.ORIGINAL_LOOP_UI_PROOF!,JSON.stringify({case:kind,requests,metrics:await metrics(),constructs:io.constructs,native_sdk_calls:io.nativeRequest.mock.calls.length,core_questions:2,intake_review_dispatches_engine:false,original_test_account_consent_portfolio:true,actual_member_server_kms_device_e2e:false},null,2)+"\n",{flag:"wx"});view.unmount();
});
