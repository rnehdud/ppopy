/** Real native transports with local-only HTTP ABI, synthetic credentials/answers. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within,waitFor} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import {APP_SESSION_VAULT_VERSION} from "../src/appSessionVault";
import {parseTestLoopStateView} from "../src/mirayClosedLoopStateTest";
import {intakeSteps} from "../src/mirayClosedLoopIntake";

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
configure({asyncUtilTimeout:60000});
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.resetModules();io.nativeRequest.mockReset();io.remove.mockReset();});

it("joins explicit actual use and fresh followup to the next real engine target without inferred use",async()=>{
  const base=process.env.LOOP_NATIVE_FOLLOWUP_BASE,kind=process.env.LOOP_NATIVE_FOLLOWUP_CASE;
  if(!base||!kind)throw new Error("Isolated native followup PG required");
  const origin=new URL(base).origin,network=globalThis.fetch;
  const synthetic="https://api.example.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  const requests:{method:string;path:string;responseType:string}[]=[],states:unknown[]=[];
  io.raw=JSON.stringify({contract_version:APP_SESSION_VAULT_VERSION,
    session_token:"SYNTHETIC_LOCAL_HTTP_BEARER_00000001",expires_at:"2099-01-01T00:00:00Z"});
  const originalCredential=io.raw;
  for(const key of ["VITE_APP_PORTFOLIO_TEST","VITE_APP_SKIN_STATE_TEST","VITE_APP_HISTORY_CONSENT_TEST",
                    "VITE_APP_LOOP_NATIVE_TEST_REVIEW","VITE_APP_CORE_TEST_REVIEW"])vi.stubEnv(key,"true");
  vi.stubEnv("VITE_APP_MODE","app_auth_test");
  io.nativeRequest.mockImplementation(async(request)=>{
    const {url,method,headers,data,responseType}=request;
    const target=new URL(url);if(target.origin!==synthetic)throw new Error("Only fixed native TEST origin");
    expect(request.disableRedirects).toBe(true);
    expect(headers.authorization).toBe("Bearer SYNTHETIC_LOCAL_HTTP_BEARER_00000001");
    expect(["json","text"]).toContain(responseType);
    requests.push({method,path:target.pathname,responseType});
    const response=await network(origin+target.pathname,{method,headers,
      body:data===undefined?undefined:JSON.stringify(data),redirect:"error"});
    if(response.redirected||response.url!==origin+target.pathname)throw new Error("Local fixture target changed");
    const text=await response.text();
    if(target.pathname.startsWith("/api/v1/app/loop/test-state")&&response.status===200)states.push(JSON.parse(text));
    return {url,status:response.status,headers:Object.fromEntries(response.headers.entries()),
      // Mirror installed Capacitor iOS buildResponse: JSON Content-Type wins
      // over responseType:"text". Earlier string-only loop mocks missed this.
      data:response.headers.get("content-type")?.toLowerCase().includes("application/json") || responseType==="json"?JSON.parse(text):text};
  });
  const {default:Entry}=await import("../src/AppAuthLoopNativeTestReview"),user=userEvent.setup();
  const mount=()=>render(<StrictMode><Entry/></StrictMode>);let view=mount();
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  const initial=await metrics();
  await user.click(screen.getByRole("button",{name:"현재 상태로 루틴 점검"}));
  await user.selectOptions(await screen.findByLabelText("피부 상태 여부"),"reported");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(initial);
  await user.click(screen.getByRole("button",{name:"상태 저장·점검 입력 확인"}));
  const fill=async(second=false)=>{
    for(const step of intakeSteps){
      await screen.findByRole("heading",{name:step.title});
      if(step.id==="priorities"){
        await user.click(screen.getByRole("checkbox",{name:second?"겉도는 유분":"피부결과 오돌토돌함"}));
        await user.click(screen.getByRole("button",{name:"선택한 답변 확인"}));
      }else if(step.id==="habits")await user.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
      else await user.click(screen.getByRole("button",{name:step.id==="products"?"모두 등록했어요":step.id==="history"?"없어요":
        step.id==="actives"?"둘 다 사용하지 않아요":step.id==="treatment"?"받지 않아요":"0 — 느끼지 않아요"}));
    }
    const before=await metrics();await user.click(screen.getByRole("button",{name:"확인한 입력으로 점검 준비"}));
    await screen.findByRole("button",{name:"입력 확인·루틴 점검"});expect(await metrics()).toEqual(before);
  };
  await fill();await user.click(screen.getByRole("button",{name:"입력 확인·루틴 점검"}));
  await screen.findByRole("heading",{name:"6성분 케어 계획"});
  expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
  const saved=await metrics();expect(saved).toMatchObject({engine_calls:1,actual_actions:0,quota_count:1});
  const first=saved.decision_refs[0],baseline=parseTestLoopStateView(states.find(v=>parseTestLoopStateView(v).snapshot!==null)).snapshot!;
  expect(baseline.observation).toMatchObject({concern_presence:"reported",discomfort_presence:"none_reported",persistence:"not_asked",recent_change:"not_asked"});
  view.unmount();view=mount();await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  await user.click(screen.getByRole("button",{name:"지난 점검 이후 실제 사용·현재 상태 확인"}));
  await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});expect(await metrics()).toEqual(saved);
  let episode=parseTestLoopStateView(states.at(-1)).episode!;expect(episode.decision_ref).toBe(first);
  expect(episode.actual_actions).toHaveLength(0);expect(episode.followup).toBeNull();
  expect(episode.actual_use_questions).toHaveLength(1);
  const question=episode.actual_use_questions[0],beforeUse=await metrics();
  await user.selectOptions(screen.getByLabelText("현재 실제 사용 빈도"),question.previous_frequency);
  expect(await metrics()).toEqual(beforeUse);
  await user.click(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"}));
  await waitFor(()=>expect(parseTestLoopStateView(states.at(-1)).episode!.actual_use_questions).toHaveLength(0));
  episode=parseTestLoopStateView(states.at(-1)).episode!;
  expect(episode.decision_ref).toBe(first);expect(episode.actual_actions).toHaveLength(1);
  expect(episode.actual_actions[0]).toMatchObject({recommendation_id:question.recommendation_id,product_id:question.product_id,frequency:question.previous_frequency});
  const actualRef=episode.actual_actions[0].ref;
  await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));
  const concern=kind==="unknown_followup"?"unknown":kind==="refused_followup"?"user_refused":"reported";
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),concern);
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  const beforeFollowup=await metrics();await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(await metrics()).toEqual(beforeFollowup);
  await user.click(screen.getByRole("button",{name:"후속 상태 이력 저장"}));
  await screen.findByRole("heading",{name:"후속 상태를 저장했어요"});
  const followed=await metrics(),state=parseTestLoopStateView(states.at(-1));
  expect(followed).toMatchObject({engine_calls:1,actual_actions:1,quota_count:1});
  const followupSnapshot=state.snapshot!.snapshot_ref;
  expect(followupSnapshot).not.toBe(baseline.snapshot_ref);
  expect(state.snapshot!.observation).toMatchObject({kind:"checkin",concern_presence:concern,discomfort_presence:"none_reported",persistence:"not_asked",recent_change:"not_asked"});
  expect(state.episode).toMatchObject({decision_ref:first,followup:{snapshot_ref:followupSnapshot}});
  expect(state.episode!.actual_actions[0].ref).toBe(actualRef);
  await user.click(screen.getByRole("button",{name:"다음 루틴 점검으로"}));
  if(kind==="unknown_followup"||kind==="refused_followup"){
    await screen.findByRole("heading",{name:"현재 정보로는 점검을 진행하지 않아요"});
    expect(screen.queryByRole("heading",{name:intakeSteps[0].title})).not.toBeInTheDocument();expect(await metrics()).toEqual(followed);
  }else{
    await fill(true);await user.click(screen.getByRole("button",{name:"입력 확인·루틴 점검"}));
    if(kind==="free"){
      await screen.findByRole("heading",{name:"현재 이용 한도로 점검을 시작하지 못했어요"});
      // An explicitly submitted intake is retained; quota/decision/use remain unchanged.
      expect(await metrics()).toEqual({...followed,history_count:followed.history_count+1});
    }else{
      await screen.findByRole("heading",{name:"6성분 케어 계획"});
      expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
      const advanced=await metrics();expect(advanced).toMatchObject({engine_calls:2,actual_actions:1,quota_count:2});expect(advanced.decision_refs).toHaveLength(2);
      await user.click(screen.getByRole("button",{name:"실제 사용·현재 상태 확인"}));
      await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});
      const next=parseTestLoopStateView(states.at(-1));expect(next.episode!.decision_ref).not.toBe(first);
      expect(next.episode!.actual_actions).toHaveLength(0);expect(next.episode!.followup).toBeNull();
      expect(next.snapshot!.snapshot_ref).toBe(followupSnapshot);expect(await metrics()).toEqual(advanced);
    }
  }
  expect(io.raw).toBe(originalCredential);expect(io.remove).not.toHaveBeenCalled();
  for(const suffix of ["/registration","/actual","/followup"])expect(requests.filter(r=>r.method==="POST"&&r.path.endsWith(suffix))).toHaveLength(1);
  expect(requests.filter(r=>r.method==="POST"&&r.path.endsWith("test-worker"))).toHaveLength(kind==="complete"||kind==="free"?2:1);
  expect(requests.filter(r=>r.path.startsWith("/api/v1/app/loop")).every(r=>r.responseType==="text")).toBe(true);
  expect(requests.filter(r=>!r.path.startsWith("/api/v1/app/loop")).every(r=>r.responseType==="json")).toBe(true);
  writeFileSync(process.env.LOOP_NATIVE_FOLLOWUP_PROOF!,JSON.stringify({status:"PASS",kind,requests,metrics:await metrics(),
    real_auth_and_loop_fetchers:true,mocked_native_ABI:true,core_questions:2,synthetic_entitlement:kind!=="free",
    correlation:{first_decision:first,baseline_snapshot:baseline.snapshot_ref,actual_ref:actualRef,followup_snapshot:followupSnapshot,
      concern_presence:concern,discomfort_presence:"none_reported",other_changes:"not_asked"},
    synthetic_credential_clear_count:io.remove.mock.calls.length,real_StoreKit_payment:false,
    actual_member_AWS_KMS_Apple_iPhone_E2E:false},null,2)+"\n",{flag:"wx"});
  view.unmount();
});
