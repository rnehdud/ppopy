/** Original React/native transports, loopback and synthetic credentials only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import {APP_SESSION_VAULT_VERSION} from "../src/appSessionVault";
import {intakeSteps} from "../src/mirayClosedLoopIntake";
import {parseTestLoopStateView} from "../src/mirayClosedLoopStateTest";

const io=vi.hoisted(()=>({raw:null as string|null,nativeRequest:vi.fn(),remove:vi.fn()}));
vi.mock("../src/iosProductTextRecognizer",()=>({recognizeProductText:vi.fn()}));
vi.mock("../src/iosAppleIdentity",()=>({getIOSAppleIDToken:vi.fn()}));
vi.mock("../src/iosGoogleIdentity",()=>({getIOSGoogleIDToken:vi.fn()}));
vi.mock("../src/iosKakaoIdentity",()=>({getIOSKakaoAccessToken:vi.fn()}));
vi.mock("../src/iosCatalogSearch",()=>({searchNativeIOSCatalog:vi.fn()}));
vi.mock("../src/iosProductWebSearch",()=>({nativeIOSWebSearchAvailable:()=>false,searchNativeIOSWebProducts:vi.fn()}));
vi.mock("../src/iosSessionVaultStore",()=>({createNativeIOSKeychainStore:()=>({get:async()=>io.raw,set:vi.fn(),remove:io.remove})}));
vi.mock("@capacitor/core",async importActual=>{
  const actual=await importActual<typeof import("@capacitor/core")>();
  return {...actual,Capacitor:{...actual.Capacitor,isNativePlatform:()=>true,getPlatform:()=>"ios"},
    CapacitorHttp:{...actual.CapacitorHttp,request:io.nativeRequest}};
});
configure({asyncUtilTimeout:15000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.nativeRequest.mockReset();io.remove.mockReset();});

it("refreshes explicit current state, reads a lost ACK and saves/reopens the next full result once",async()=>{
  const base=process.env.REFRESH_NATIVE_BASE,kind=process.env.REFRESH_NATIVE_CASE;
  if(!base||!kind)throw new Error("Isolated native refresh fixture required");
  const origin=new URL(base).origin,network=globalThis.fetch;
  const fixedOrigin="https://api.example.invalid";
  const requests:{method:string;path:string;status:number}[]=[],states:unknown[]=[];
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,
    session_token:"SYNTHETIC_LOCAL_HTTP_BEARER_00000001",expires_at:"2099-01-01T00:00:00Z"});
  const credential=io.raw;
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST",
    "VITE_APP_LOOP_NATIVE_TEST_REVIEW","VITE_APP_CORE_TEST_REVIEW"])vi.stubEnv(key,"true");
  vi.stubEnv("VITE_APP_MODE","app_auth_test");
  io.nativeRequest.mockImplementation(async(request)=>{
    const {url,method,headers,data,responseType}=request,target=new URL(url);
    if(target.origin!==fixedOrigin)throw new Error("Only fixed TEST native origin");
    expect(request.disableRedirects).toBe(true);
    expect(headers.authorization).toBe("Bearer SYNTHETIC_LOCAL_HTTP_BEARER_00000001");
    const response=await network(origin+target.pathname,{method,headers,
      body:data===undefined?undefined:JSON.stringify(data),redirect:"error"});
    const text=await response.text();requests.push({method,path:target.pathname,status:response.status});
    if(target.pathname.includes("test-state")&&response.status===200)states.push(JSON.parse(text));
    return {url,status:response.status,headers:Object.fromEntries(response.headers.entries()),
      // Capacitor iOS parses JSON Content-Type even for responseType:"text".
      data:response.headers.get("content-type")?.includes("application/json")||responseType==="json"?JSON.parse(text):text};
  });
  const {default:Entry}=await import("../src/AppAuthLoopNativeTestReview"),user=userEvent.setup();
  const mount=()=>render(<StrictMode><Entry/></StrictMode>);let view=mount();
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  await user.click(screen.getByRole("button",{name:"현재 상태로 루틴 점검"}));
  await screen.findByRole("heading",{name:"저장한 상태 이후 루틴이 다시 저장됐어요"});
  const old=parseTestLoopStateView(states.at(-1)),before=await metrics();
  expect(before).toEqual({engine_calls:1,actual_actions:1,decisions:1,quota_count:1});
  expect(old.worker_view?.reason).toBe("portfolio_changed");
  await user.click(screen.getByRole("button",{name:"현재 상태와 루틴 다시 확인"}));
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"reported");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(await metrics()).toEqual(before);
  expect(requests.filter(r=>r.method==="POST")).toHaveLength(0);
  await user.click(screen.getByRole("button",{name:"현재 상태 저장·점검 입력 확인"}));
  if(kind==="ack_lost"){
    await screen.findByRole("alert");
    await user.click(screen.getByRole("button",{name:"저장·점검 상태 확인"}));
  }
  await screen.findByRole("heading",{name:intakeSteps[0].title});
  const refreshed=parseTestLoopStateView(states.at(-1));
  expect(refreshed.snapshot!.snapshot_ref).not.toBe(old.snapshot!.snapshot_ref);
  expect(refreshed.episode!.actual_actions).toEqual(old.episode!.actual_actions);
  expect(refreshed.episode!.unconfirmed_answers).toEqual(old.episode!.unconfirmed_answers);
  expect(refreshed.context.portfolio_revision).toBe(2);
  expect(await metrics()).toEqual(before);
  expect(requests.filter(r=>r.method==="POST"&&r.path.endsWith("/followup"))).toHaveLength(1);
  for(const step of intakeSteps){
    await screen.findByRole("heading",{name:step.title});
    if(step.id==="priorities"){
      await user.click(screen.getByRole("checkbox",{name:"겉도는 유분"}));
      await user.click(screen.getByRole("button",{name:"선택한 답변 확인"}));
    }else if(step.id==="habits")await user.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
    else await user.click(screen.getByRole("button",{name:step.id==="products"?"모두 등록했어요":step.id==="history"?"없어요":
      step.id==="actives"?"둘 다 사용하지 않아요":step.id==="treatment"?"받지 않아요":"0 — 느끼지 않아요"}));
  }
  await user.click(screen.getByRole("button",{name:"확인한 입력으로 점검 준비"}));
  await screen.findByRole("button",{name:"입력 확인·루틴 점검"});expect(await metrics()).toEqual(before);
  await user.click(screen.getByRole("button",{name:"입력 확인·루틴 점검"}));
  const heading=await screen.findByRole("heading",{name:"6성분 케어 계획"});
  expect(within(heading.closest("section")!).getAllByRole("listitem")).toHaveLength(6);
  const completed=await metrics();expect(completed).toEqual({engine_calls:2,actual_actions:1,decisions:2,quota_count:2});
  view.unmount();view=mount();await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  await user.click(screen.getByRole("button",{name:"현재 상태로 루틴 점검"}));
  await screen.findByRole("heading",{name:"6성분 케어 계획"});
  expect(await metrics()).toEqual(completed);
  expect(requests.filter(r=>r.method==="POST")).toHaveLength(2);
  expect(io.raw).toBe(credential);expect(io.remove).not.toHaveBeenCalled();
  writeFileSync(process.env.REFRESH_NATIVE_PROOF!,JSON.stringify({status:"PASS",kind,requests,metrics:completed,
    actual_member_AWS_KMS_Apple_iPhone_E2E:false,native_ABI_is_a_test_double:true},null,2)+"\n",{flag:"wx"});
  view.unmount();
});
