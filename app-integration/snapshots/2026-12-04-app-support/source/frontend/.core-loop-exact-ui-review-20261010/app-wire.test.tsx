/** Exact native entry/transport ABI with synthetic credential and local HTTP. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import {APP_SESSION_VAULT_VERSION} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";
import withdrawal from "../../skin_engine/config/app_account_withdrawal.json";
import consent from "../../skin_engine/config/app_history_consent.json";
import {intakeSteps} from "../src/mirayClosedLoopIntake";

const io=vi.hoisted(()=>({raw:null as string|null,nativeRequest:vi.fn(),search:vi.fn(),remove:vi.fn()}));
vi.mock("../src/iosProductTextRecognizer",()=>({recognizeProductText:vi.fn()}));
vi.mock("../src/iosAppleIdentity",()=>({getIOSAppleIDToken:vi.fn()}));
vi.mock("../src/iosGoogleIdentity",()=>({getIOSGoogleIDToken:vi.fn()}));
vi.mock("../src/iosKakaoIdentity",()=>({getIOSKakaoAccessToken:vi.fn()}));
vi.mock("../src/iosCatalogSearch",()=>({searchNativeIOSCatalog:io.search}));
vi.mock("../src/iosProductWebSearch",()=>({nativeIOSWebSearchAvailable:()=>false,searchNativeIOSWebProducts:vi.fn()}));
vi.mock("../src/iosSessionVaultStore",()=>({createNativeIOSKeychainStore:()=>({get:async()=>io.raw,set:vi.fn(),remove:io.remove})}));
vi.mock("@capacitor/core",async importActual=>{
  const actual=await importActual<typeof import("@capacitor/core")>();
  return {...actual,Capacitor:{...actual.Capacitor,isNativePlatform:()=>true,getPlatform:()=>"ios"},
    CapacitorHttp:{...actual.CapacitorHttp,request:io.nativeRequest}};
});
configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.nativeRequest.mockReset();io.search.mockReset();io.remove.mockReset();});

it("preserves native request contracts and same-account saved candidate/loop/quota state",async()=>{
  const base=process.env.CORE_LOOP_NATIVE_UI_BASE,kind=process.env.CORE_LOOP_NATIVE_UI_CASE;
  if(!base||!kind)throw new Error("Isolated core-loop PG required");
  const origin=new URL(base).origin,network=globalThis.fetch;
  const synthetic="https://api.example.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  const requests:{method:string;path:string;responseType:string}[]=[];
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,
    session_token:"SYNTHETIC_LOCAL_HTTP_BEARER_00000001",expires_at:"2099-01-01T00:00:00Z"});
  const originalCredential=io.raw;
  io.remove.mockImplementation(async()=>{io.raw=null;});
  io.search.mockResolvedValue([{id:"catalog:c1",brand:"검증 브랜드",name:"후보 크림",option:"50 mL",
    evidenceStatus:"automation_verified",sourceUrl:null,provenanceHash:null}]);
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST",
                    "VITE_APP_LOOP_NATIVE_TEST_REVIEW","VITE_APP_CORE_TEST_REVIEW"])vi.stubEnv(key,"true");
  vi.stubEnv("VITE_APP_MODE","app_auth_test");
  io.nativeRequest.mockImplementation(async(request)=>{
    const {url,method,headers,data,responseType}=request;
    const target=new URL(url);if(target.origin!==synthetic)throw new Error("Only fixed synthetic native TEST origin");
    expect(request.disableRedirects).toBe(true);
    expect(headers.authorization).toBe("Bearer SYNTHETIC_LOCAL_HTTP_BEARER_00000001");
    expect(["json","text"]).toContain(responseType);
    requests.push({method,path:target.pathname,responseType});
    const response=await network(origin+target.pathname,{method,headers,
      body:data===undefined?undefined:JSON.stringify(data),redirect:"error"});
    if(response.redirected||response.url!==origin+target.pathname)throw new Error("Local fixture target changed");
    const text=await response.text();
    return {url,status:response.status,headers:Object.fromEntries(response.headers.entries()),
      data:responseType==="json"?JSON.parse(text):text};
  });
  const {default:Entry}=await import("../src/AppAuthLoopNativeTestReview"),user=userEvent.setup();
  const view=render(<StrictMode><Entry/></StrictMode>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  const initial=await metrics(),nav=()=>screen.getByRole("navigation",{name:"주요 화면"});
  const my=async()=>{await user.click(within(nav()).getByRole("button",{name:"마이"}));await screen.findByRole("heading",{name:"남은 이용 횟수"});};
  await my();expect(screen.getByText("1회 중 1회 남았어요")).toBeInTheDocument();expect(await metrics()).toEqual(initial);
  await user.click(within(nav()).getByRole("button",{name:"탐색"}));
  await screen.findByText("아직 저장한 후보가 없어요.");
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"크림");
  await user.click(screen.getByRole("button",{name:"검색"}));await user.click(await screen.findByRole("button",{name:/후보 크림/}));
  await user.click(screen.getByRole("button",{name:"후보로 저장"}));await screen.findByRole("button",{name:"저장됨"});
  const candidateSaved=await metrics();expect(candidateSaved).toEqual({...initial,candidate_revision:{revision:1}});
  await user.click(within(nav()).getByRole("button",{name:"홈"}));
  await user.click(screen.getByRole("button",{name:"현재 상태로 루틴 점검"}));
  await user.selectOptions(await screen.findByLabelText("피부 상태 여부"),"reported");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(candidateSaved);
  await user.click(screen.getByRole("button",{name:"상태 저장·점검 입력 확인"}));
  if(kind==="registration_ack_lost"){
    await screen.findByRole("alert");expect((await metrics()).engine_calls).toBe(0);
    expect(requests.filter(r=>r.method==="POST"&&r.path.endsWith("/registration"))).toHaveLength(1);
    await user.click(screen.getByRole("button",{name:"저장·점검 상태 확인"}));
  }
  for(const step of intakeSteps){
    await screen.findByRole("heading",{name:step.title});
    if(step.id==="priorities"){
      await user.click(screen.getByRole("checkbox",{name:"피부결과 오돌토돌함"}));
      await user.click(screen.getByRole("button",{name:"선택한 답변 확인"}));
    }else if(step.id==="habits")await user.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
    else await user.click(screen.getByRole("button",{name:step.id==="products"?"모두 등록했어요":step.id==="history"?"없어요":
      step.id==="actives"?"둘 다 사용하지 않아요":step.id==="treatment"?"받지 않아요":"0 — 느끼지 않아요"}));
  }
  const confirmed=await metrics();await user.click(screen.getByRole("button",{name:"확인한 입력으로 점검 준비"}));
  await screen.findByRole("button",{name:"입력 확인·루틴 점검"});expect(await metrics()).toEqual(confirmed);
  await user.click(screen.getByRole("button",{name:"입력 확인·루틴 점검"}));
  await screen.findByRole("heading",{name:"6성분 케어 계획"});
  expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
  const completed=await metrics();expect(completed).toMatchObject({engine_calls:1,decisions:1,actual_actions:0,quota_count:1});
  await user.click(screen.getByRole("button",{name:/홈으로/}));await my();
  expect(screen.getByText("1회 중 0회 남았어요")).toBeInTheDocument();
  expect(await metrics()).toEqual(completed);
  await user.click(screen.getByRole("button",{name:"횟수 다시 확인"}));
  await screen.findByText("1회 중 0회 남았어요");expect(await metrics()).toEqual(completed);
  if(kind.startsWith("history_withdraw")){
    await screen.findByText("상태·루틴 이력 저장에 동의했어요.");
    await user.click(screen.getByRole("button",{name:"이력 저장 동의 철회"}));
    expect(requests.filter(r=>r.method==="POST"&&r.path===consent.http.path)).toHaveLength(0);
    await user.click(screen.getByRole("button",{name:"철회하고 이력 파기 시작"}));
    if(kind==="history_withdraw_ack_lost"){
      await screen.findByText(/철회 처리 결과를 확인하지 못했어요/);
      expect(screen.queryByText("상태·루틴 이력 저장에 동의했어요.")).not.toBeInTheDocument();
      expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
      expect(requests.filter(r=>r.method==="POST"&&r.path===consent.http.path)).toHaveLength(1);
      await user.click(screen.getByRole("button",{name:"이력 저장 동의 다시 확인"}));
    }
    await screen.findByText("이력 저장에 동의하지 않은 상태예요.");
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(screen.getByRole("button",{name:"선택 동의 저장"})).toBeDisabled();
    expect(io.raw).toBe(originalCredential);expect(io.remove).not.toHaveBeenCalled();
    expect(requests.filter(r=>r.method==="POST"&&r.path===consent.http.path)).toHaveLength(1);
    expect(await metrics()).toEqual(completed);
    await user.click(screen.getByRole("button",{name:"횟수 다시 확인"}));
    await screen.findByText("1회 중 0회 남았어요");
    await user.click(within(nav()).getByRole("button",{name:"탐색"}));
    await screen.findByText("계정에 저장한 후보를 불러왔어요.");
    expect(screen.getByText(/후보 크림/)).toBeInTheDocument();
    expect(await metrics()).toEqual(completed);
  }
  if(kind==="account_close"||kind==="closure_ack_lost"){
    await user.click(screen.getByRole("button",{name:"탈퇴 확인"}));
    expect(requests.filter(r=>r.method==="DELETE")).toHaveLength(0);
    await user.click(screen.getByRole("button",{name:"탈퇴 요청"}));
    if(kind==="account_close"){
      await screen.findByLabelText("탈퇴 접수 상태");
      expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
      expect(screen.getByText(/전체 데이터 삭제 완료는 아직 확인되지/)).toBeInTheDocument();
      expect(io.raw).toBeNull();expect(io.remove).toHaveBeenCalledOnce();
    }else{
      await screen.findByText(/탈퇴 접수를 확인하지 못했어요/);
      expect(io.raw).toBe(originalCredential);expect(io.remove).not.toHaveBeenCalled();
      expect(nav()).toBeInTheDocument();
      await user.click(screen.getByRole("button",{name:"횟수 다시 확인"}));
      await screen.findByRole("heading",{name:"이용 횟수를 확인할 수 없어요"});
      expect(screen.queryByText("1회 중 0회 남았어요")).not.toBeInTheDocument();
    }
    expect(requests.filter(r=>r.method==="DELETE"&&r.path===withdrawal.http.path)).toHaveLength(1);
    expect(await metrics()).toEqual(completed);
  }
  expect(requests.filter(r=>r.method==="POST"&&r.path.endsWith("/registration"))).toHaveLength(1);
  expect(requests.filter(r=>r.method==="POST"&&r.path.endsWith("test-worker"))).toHaveLength(1);
  expect(requests.filter(r=>r.path===navigation.quota_status_http.path)).toHaveLength(kind==="closure_ack_lost"||kind.startsWith("history_withdraw")?4:3);
  expect(requests.filter(r=>r.path.startsWith("/api/v1/app/loop")).every(r=>r.responseType==="text")).toBe(true);
  expect(requests.filter(r=>!r.path.startsWith("/api/v1/app/loop")).every(r=>r.responseType==="json")).toBe(true);
  writeFileSync(process.env.CORE_LOOP_NATIVE_UI_PROOF!,JSON.stringify({status:"PASS",kind,requests,
    metrics:completed,real_auth_and_loop_fetchers:true,mocked_native_ABI:true,core_questions:2,
    synthetic_credential_clear_count:io.remove.mock.calls.length,
    actual_member_AWS_KMS_Apple_iPhone_E2E:false},null,2)+"\n",{flag:"wx"});
  view.unmount();
});
