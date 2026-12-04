/** Real OFF React owner/loopback PG with a held input-save network body. */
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
import consent from "../../skin_engine/config/app_history_consent.json";
import nextPolicy from "../../skin_engine/config/miray_closed_loop_next_review.json";
import freshPolicy from "../../skin_engine/config/miray_closed_loop_terminal_fresh_review.json";

const owners:ReturnType<typeof createNativeAccountOwnerLocal>[]=[];
configure({asyncUtilTimeout:15000});
afterEach(async()=>{cleanup();for(const o of owners.splice(0))await o.dispose();await closeRecoveryFixtures();vi.restoreAllMocks();});

it("explicit withdrawal retires a held committed input ACK; receipt failure and regrant never revive the old journey",async()=>{
  const base=process.env.PENDING_INPUT_CONSENT_PG_BASE,scenario=process.env.PENDING_INPUT_CONSENT_PG_CASE;
  if(!base||!["receipt","rollback","committed_error","receipt_regrant"].includes(scenario??""))throw new Error("Fresh isolated scenario required");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture(),u=userEvent.setup();
  const metrics=async()=>JSON.parse(await (await network(origin+"/__fixture/metrics")).text());
  let context:NextDecisionContext|null=null,saveSignal:AbortSignal|null=null;
  f.fetcher.mockImplementation(async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin===f.options.baseUrl&&url.pathname===consent.http.path){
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
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,loopbackBaseUrl:base}});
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
  await u.click(screen.getByText("이력 저장 설정",{selector:"summary"}));
  await u.click(screen.getByRole("button",{name:"이력 저장 동의 철회"}));
  expect(screen.getByRole("group",{name:"이력 저장 동의 철회 확인"})).toBeInTheDocument();
  expect(await metrics()).toEqual(saved); // Merely opening confirmation is not withdrawal.
  await u.click(screen.getByRole("button",{name:"철회하고 이력 파기 시작"}));
  await waitFor(()=>expect((saveSignal as AbortSignal|null)?.aborted).toBe(true));
  await screen.findByRole("heading",{name:"상태·루틴 점검"});
  if(["rollback","committed_error"].includes(scenario!)){
    await screen.findByText("철회 처리 결과를 확인하지 못했어요. 자동으로 다시 요청하지 않아요. 이력 저장 동의를 다시 확인해 주세요.");
    const open=screen.getByRole("button",{name:"저장된 이력으로 점검 열기"}),requestsBefore=f.fetcher.mock.calls.length;
    expect(open).toBeDisabled();await u.click(open);
    expect(f.fetcher.mock.calls).toHaveLength(requestsBefore);
  }else await screen.findByText("이력 저장에 동의하지 않은 상태예요.");
  const withdrawn=await metrics();
  expect(withdrawn.counts).toEqual(saved.counts);expect(withdrawn.quota_count).toBe(saved.quota_count);
  expect(withdrawn.history_count).toBe(saved.history_count);expect(withdrawn.account_state).toBe("ACTIVE");
  await network(origin+"/__fixture/release");await act(async()=>{await c.settled();});
  expect(screen.queryByRole("button",{name:"점검 요청 화면으로"})).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"확인한 입력 저장"})).not.toBeInTheDocument();
  expect(await metrics()).toEqual(withdrawn);
  expect(owner.snapshot().connection).toBe(connection);expect(owner.snapshot().state).toBe("ready");expect(c.isCurrent()).toBe(true);
  const choices=()=>f.fetcher.mock.calls.filter(([p,i])=>new URL(String(p)).pathname===consent.http.path&&i?.method==="POST");
  expect(choices()).toHaveLength(1);
  const readsBefore=f.fetcher.mock.calls.filter(([p,i])=>new URL(String(p)).pathname===consent.http.path&&i?.method==="GET").length;
  let exactInputRecovered=false,oldContextRejected=false;
  if(["rollback","committed_error"].includes(scenario!)){
    await u.click(screen.getByRole("button",{name:"이력 저장 동의 다시 확인"}));
    await screen.findByText(scenario==="rollback"?"상태·루틴 이력 저장에 동의했어요.":"이력 저장에 동의하지 않은 상태예요.");
    expect(f.fetcher.mock.calls.filter(([p,i])=>new URL(String(p)).pathname===consent.http.path&&i?.method==="GET")).toHaveLength(readsBefore+1);
    expect(choices()).toHaveLength(1);expect(await metrics()).toEqual(withdrawn);
  }
  if(scenario==="receipt_regrant"){
    await u.click(screen.getByRole("checkbox",{name:"위 내용을 확인하고 상태·루틴 이력 저장에 동의해요 (선택)"}));
    expect(choices()).toHaveLength(1);
    await u.click(screen.getByRole("button",{name:"선택 동의 저장"}));
    await screen.findByText("상태·루틴 이력 저장에 동의했어요.");expect(choices()).toHaveLength(2);
  }
  // Explicit independent review reads in the same retained account. No auto
  // retry, synthetic replacement input or successful ACK is injected.
  if(!context)throw new Error("Exact original terminal context required");
  const target=context as NextDecisionContext,status=await c.journey.consent.read();
  if(scenario==="rollback"){
    const j=await c.journey.openJourney(status),retained=parseTerminalFreshView(await j.terminal(target).fresh.read(),target.next_ref);
    expect(retained.stored).toBe(true);expect(retained.observation).toEqual(observation);expect(retained.answers).toEqual(answers);
    exactInputRecovered=true;
  }else if(scenario==="receipt_regrant"){
    const j=await c.journey.openJourney(status);
    await expect(j.terminal(target).fresh.read()).rejects.toThrow();oldContextRejected=true;
  }else{
    await expect(c.journey.openJourney(status)).rejects.toThrow();oldContextRejected=true;
  }
  expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(ciphertext);expect(f.authority()).toEqual(authority);
  expect(await f.metrics()).toMatchObject({security_reads:0,operations:[],unsafe:false});expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  expect(f.fetcher.mock.calls.filter(([p])=>new URL(String(p)).pathname===freshPolicy.routes.save.path)).toHaveLength(1);
  const final=await metrics();expect(final.counts).toEqual(before.counts);expect(final.quota_count).toBe(before.quota_count);
  writeFileSync(process.env.PENDING_INPUT_CONSENT_PG_PROOF!,JSON.stringify({scenario,core_question_count:2,conditional_detail_count:0,
    observation,answers,save_committed_body_held:true,save_signal_aborted:true,late_receipt_suppressed:true,
    confirmation_alone_did_not_withdraw:true,failed_withdrawal_requires_explicit_status_read:["rollback","committed_error"].includes(scenario!),
    unconfirmed_consent_open_button_disabled_and_no_request:["rollback","committed_error"].includes(scenario!),
    exact_original_input_recovered_after_rollback:exactInputRecovered,old_context_rejected:oldContextRejected,
    same_original_owner_and_workspace:true,automatic_save_retry:0,automatic_withdraw_retry:0,actual_use_count:0,
    native_ciphertext_preserved:true,native_authority_preserved:true,host_OS_storage_access:false,
    physical_purge_completed:false,operational_member_device_OS_KMS_E2E:false,final_metrics:final},null,2)+"\n");
});
