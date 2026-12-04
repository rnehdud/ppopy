/** OFF React owner: pending input ACK plus separate account withdrawal acceptance. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,render,screen,waitFor} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {createHash} from "node:crypto";
import {writeFileSync} from "node:fs";
import NativeAccountProviderReviewHost from "../src/NativeAccountProviderReviewHost";
import {createNativeAccountOwnerLocal} from "../src/nativeAccountOwnerLocal";
import {nativeRecoveryFixture,closeRecoveryFixtures} from "../src/__tests__/nativeRecoveryChannelFixture";
import {parseNextDecisionView,type NextDecisionContext} from "../src/mirayClosedLoopNext";
import {parseTerminalFreshView} from "../src/mirayClosedLoopTerminalFreshReview";
import {restartDeferred as deferred} from "../src/__fixtures__/lookupRestartHarness";
import navigation from "../../skin_engine/config/miray_navigation.json";
import withdrawal from "../../skin_engine/config/app_account_withdrawal.json";
import consent from "../../skin_engine/config/app_history_consent.json";
import nextPolicy from "../../skin_engine/config/miray_closed_loop_next_review.json";
import freshPolicy from "../../skin_engine/config/miray_closed_loop_terminal_fresh_review.json";

const owners:ReturnType<typeof createNativeAccountOwnerLocal>[]=[];
configure({asyncUtilTimeout:15000});
afterEach(async()=>{cleanup();for(const o of owners.splice(0))await o.dispose();await closeRecoveryFixtures();vi.restoreAllMocks();});

it("pending input ACK cannot revive old screens after account withdrawal receipt, rollback or lost body",async()=>{
  const base=process.env.PENDING_INPUT_ACCOUNT_PG_BASE,scenario=process.env.PENDING_INPUT_ACCOUNT_PG_CASE;
  if(!base||!["receipt","rollback","lost_receipt"].includes(scenario??""))throw new Error("Fresh isolated scenario required");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture(),u=userEvent.setup();
  const metrics=async()=>JSON.parse(await (await network(origin+"/__fixture/metrics")).text());
  let context:NextDecisionContext|null=null,saveSignal:AbortSignal|null=null;
  f.fetcher.mockImplementation(async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin===f.options.baseUrl&&[consent.http.path,navigation.quota_status_http.path,navigation.subscription_status_http.path,withdrawal.http.path].includes(url.pathname)){
      const r=await network(origin+url.pathname,init);
      if(r.redirected||r.url!==origin+url.pathname)throw new Error("Fixture mapping target changed");
      return new Response(r.body,{status:r.status,statusText:r.statusText,headers:r.headers});
    }
    if(url.origin!==origin)throw new Error("Explicit loopback egress only");
    if(url.pathname===freshPolicy.routes.save.path)saveSignal=init?.signal??null;
    const response=await network(input,init);
    if(url.pathname===nextPolicy.routes.read.path){const v=parseNextDecisionView(await response.clone().json());if(v.status==="terminal_without_result")context=v.context;}
    return response;
  });
  const owner=createNativeAccountOwnerLocal("synthetic_test");owners.push(owner);
  const ciphertext=createHash("sha256").update(f.bytes()).digest("hex"),authority=f.authority();
  const cleanupGate=deferred<boolean>(),cas=vi.fn(async(token:string)=>{expect(token).toBe("a".repeat(48));return cleanupGate.promise;});
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,
    vault:{...f.vault,clearIfCurrent:cas},loopbackBaseUrl:base}});
  const connection=owner.snapshot().connection!,c=connection.workspace,before=await metrics();
  render(<StrictMode><NativeAccountProviderReviewHost provider={owner} deploymentContext="synthetic_test" memberAndSensitiveConsentVerified logout={async()=>({state:"retryable_error"})}/></StrictMode>);
  await u.click(screen.getByRole("button",{name:"루틴"}));
  await screen.findByText("상태·루틴 이력 저장에 동의했어요.");
  await u.click(screen.getByRole("button",{name:"저장된 이력으로 점검 열기"}));
  await u.click(await screen.findByRole("button",{name:"이후 실제 사용·상태 확인"}));
  await u.click(await screen.findByRole("button",{name:"다음 루틴 점검으로"}));
  await u.click(await screen.findByRole("button",{name:"새 입력 가능 여부 확인"}));
  await u.click(await screen.findByRole("button",{name:"새 현재 상태 입력"}));
  expect(screen.getAllByRole("combobox")).toHaveLength(1);
  expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");
  await u.selectOptions(screen.getByLabelText("피부 상태 여부"),"reported");
  expect(screen.queryByLabelText("피부 상태 여부")).not.toBeInTheDocument();
  expect(screen.getAllByRole("combobox")).toHaveLength(1);
  await u.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await u.click(screen.getByRole("button",{name:"확인 마치기"}));
  await u.click(await screen.findByRole("button",{name:"모두 등록했어요"}));
  for(let i=0;i<2;i++)await u.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
  for(const name of ["없어요","둘 다 사용하지 않아요","받지 않아요","0 — 느끼지 않아요"])await u.click(screen.getByRole("button",{name}));
  expect(await metrics()).toEqual(before);
  await u.click(screen.getByRole("button",{name:"확인한 입력 저장"}));
  expect(await (await network(origin+"/__fixture/held")).json()).toEqual({held:true});
  const saved=await metrics();
  expect(saved.counts).toEqual(before.counts);expect(saved.quota_count).toBe(before.quota_count);
  expect(saved.history_count).toBe(before.history_count+1);expect(saved.fresh_count).toBe(before.fresh_count+1);
  expect(screen.queryByRole("button",{name:"점검 요청 화면으로"})).not.toBeInTheDocument();
  const saveCall=f.fetcher.mock.calls.find(([p])=>new URL(String(p)).pathname===freshPolicy.routes.save.path)!;
  const {observation,answers}=JSON.parse(String(saveCall[1]?.body));
  expect(observation).toMatchObject({concern_presence:"reported",discomfort_presence:"none_reported",discomfort_types:[],
    persistence:"not_asked",recent_change:"not_asked",sensitivity_history:"not_asked"});
  await u.click(screen.getByRole("button",{name:"마이"}));
  await screen.findByRole("heading",{name:"남은 이용 횟수"});await screen.findByRole("heading",{name:"구독 이용 중이에요"});
  await waitFor(()=>expect((saveSignal as AbortSignal|null)?.aborted).toBe(true));
  expect(screen.queryByRole("button",{name:"점검 요청 화면으로"})).not.toBeInTheDocument();
  expect(await metrics()).toEqual(saved);
  await u.click(screen.getByRole("button",{name:"탈퇴 확인"}));
  await u.click(screen.getByRole("button",{name:"취소"}));
  expect(f.fetcher.mock.calls.some(([,i])=>i?.method==="DELETE")).toBe(false);expect(await metrics()).toEqual(saved);
  await u.click(screen.getByRole("button",{name:"탈퇴 확인"}));await u.click(screen.getByRole("button",{name:"탈퇴 요청"}));
  if(scenario==="receipt"){
    await waitFor(()=>expect(cas).toHaveBeenCalledOnce());
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    expect(screen.getByText("이 기기의 로그인 정보를 정리하고 있어요.")).toBeInTheDocument();
    expect(screen.getByRole("heading",{name:"탈퇴 요청을 접수했어요"})).toBeInTheDocument();
    expect(screen.queryByText("이 기기의 로그인 정보를 정리했어요.")).not.toBeInTheDocument();
    expect(owner.snapshot().state).toBe("retired");expect(c.isCurrent()).toBe(false);
    expect(owner.accountClosureSnapshot()).toMatchObject({state:"accepted",local_cleanup:"pending"});
  }else if(scenario==="rollback"){
    await screen.findByText("탈퇴 접수를 확인하지 못했어요");
    expect(cas).not.toHaveBeenCalled();expect(owner.snapshot().connection).toBe(connection);
    expect(owner.snapshot().state).toBe("ready");expect(c.isCurrent()).toBe(true);
    expect(await metrics()).toEqual(saved);
  }else{
    expect(await (await network(origin+"/__fixture/withdraw-held")).json()).toEqual({held:true});
    expect((await metrics()).account_state).toBe("WITHDRAWN");
    expect(cas).not.toHaveBeenCalled();expect(owner.accountClosureSnapshot().state).toBe("none");
    await act(async()=>{await f.call("fixtureSignal",{signal:"background"});});
    await screen.findByRole("heading",{name:"계정 연결을 다시 확인해 주세요"});
    expect(c.isCurrent()).toBe(false);expect(owner.snapshot().state).toBe("ready");
    expect(screen.getByRole("button",{name:"저장된 검색으로 다시 연결"})).toBeEnabled();
    await network(origin+"/__fixture/withdraw-release");
  }
  const withdrawn=await metrics();
  await network(origin+"/__fixture/release");
  if(scenario==="receipt"){
    await act(async()=>{cleanupGate.resolve(true);await c.settled();});
    await screen.findByRole("heading",{name:"탈퇴 요청을 접수했어요"});
    expect(screen.getByText("이 기기의 로그인 정보를 정리했어요.")).toBeInTheDocument();
    expect(screen.getByText("이력 삭제가 예약됐어요. 삭제 완료를 뜻하지는 않아요.")).toBeInTheDocument();
    expect(owner.accountClosureSnapshot()).toMatchObject({state:"accepted",local_cleanup:"cleared"});
    const callsBefore=f.fetcher.mock.calls.length;
    await expect(c.quota.read()).rejects.toThrow();await expect(c.subscription.read()).rejects.toThrow();
    expect(f.fetcher.mock.calls).toHaveLength(callsBefore);
  }else await act(async()=>{await c.settled();});
  expect(screen.queryByRole("button",{name:"점검 요청 화면으로"})).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"확인한 입력 저장"})).not.toBeInTheDocument();
  expect(await metrics()).toEqual(withdrawn);
  let originalInputRecovered=false;
  if(scenario==="rollback"){
    if(!context)throw new Error("Exact original server context required");
    const target=context as NextDecisionContext,status=await c.journey.consent.read(),j=await c.journey.openJourney(status);
    const retained=parseTerminalFreshView(await j.terminal(target).fresh.read(),target.next_ref);
    expect(retained.observation).toEqual(observation);expect(retained.answers).toEqual(answers);originalInputRecovered=true;
  }else{
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    if(scenario==="receipt")expect(screen.queryByRole("button",{name:"저장된 검색으로 다시 연결"})).not.toBeInTheDocument();
    if(scenario==="lost_receipt"){
      expect(screen.getByRole("button",{name:"저장된 검색으로 다시 연결"})).toBeEnabled();
      expect(f.calls.some(v=>v.method==="activateOriginalOnce")).toBe(false);
      expect(owner.accountClosureSnapshot().state).toBe("none");expect(cas).not.toHaveBeenCalled();
      expect(screen.queryByRole("heading",{name:"탈퇴 요청을 접수했어요"})).not.toBeInTheDocument();
    }
  }
  expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(ciphertext);expect(f.authority()).toEqual(authority);
  expect(await f.metrics()).toMatchObject({security_reads:0,operations:[],unsafe:false});
  expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  expect(f.fetcher.mock.calls.filter(([p])=>new URL(String(p)).pathname===freshPolicy.routes.save.path)).toHaveLength(1);
  expect(f.fetcher.mock.calls.filter(([,i])=>i?.method==="DELETE")).toHaveLength(1);
  writeFileSync(process.env.PENDING_INPUT_ACCOUNT_PG_PROOF!,JSON.stringify({scenario,core_question_count:2,conditional_detail_count:0,
    observation,answers,save_committed_body_held:true,save_signal_aborted_on_settings_navigation:true,late_save_receipt_suppressed:true,
    withdrawal_confirmation_cancel_did_not_request:true,rollback_original_input_recovered:originalInputRecovered,
    exact_receipt_retired_owner_before_cleanup:scenario==="receipt",lost_body_did_not_claim_acceptance:scenario==="lost_receipt",
    native_background_retired_workspace_only:scenario==="lost_receipt",automatic_native_recovery:0,
    credential_cleanup_mock:true,credential_cleanup_calls:cas.mock.calls.length,physical_purge_completed:false,subscription_cancelled:false,
    automatic_save_retry:0,automatic_withdrawal_retry:0,actual_use_count:0,native_ciphertext_authority_preserved:true,host_OS_storage_access:false,
    owner_state:owner.snapshot().state,closure:owner.accountClosureSnapshot(),final_metrics:await metrics(),
    operational_member_device_OS_KMS_E2E:false},null,2)+"\n");
});
