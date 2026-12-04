/** Full OFF owner/React/loopback PG save failure recovery, no injected ACK. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {createHash} from "node:crypto";
import {writeFileSync} from "node:fs";
import {resolve} from "node:path";
import NativeAccountProviderReviewHost from "../src/NativeAccountProviderReviewHost";
import {createNativeAccountOwnerLocal} from "../src/nativeAccountOwnerLocal";
import {nativeRecoveryFixture,closeRecoveryFixtures} from "../src/__tests__/nativeRecoveryChannelFixture";
import {parseTerminalFreshView,type TerminalFreshView} from "../src/mirayClosedLoopTerminalFreshReview";
import consent from "../../skin_engine/config/app_history_consent.json";
import freshPolicy from "../../skin_engine/config/miray_closed_loop_terminal_fresh_review.json";

const owners:ReturnType<typeof createNativeAccountOwnerLocal>[]=[];
configure({asyncUtilTimeout:15000});
afterEach(async()=>{cleanup();for(const o of owners.splice(0))await o.dispose();await closeRecoveryFixtures();vi.restoreAllMocks();});
it("save failure requires explicit original status read; only confirmed rollback offers exact explicit resubmit",async()=>{
  const base=process.env.NATIVE_WORKSPACE_NEXT_PG_BASE,scenario=process.env.NATIVE_WORKSPACE_NEXT_PG_CASE;
  if(!base||!["rollback","committed_ack_loss"].includes(scenario??""))throw new Error("Fresh isolated scenario required");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture(),u=userEvent.setup();
  const metrics=async()=>JSON.parse(await (await network(origin+"/__fixture/metrics")).text());
  let retained:TerminalFreshView|null=null;
  f.fetcher.mockImplementation(async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin===f.options.baseUrl&&url.pathname===consent.http.path){
      const r=await network(origin+url.pathname,init);
      if(r.redirected||r.url!==origin+url.pathname)throw new Error("Fixture mapping target changed");
      return new Response(r.body,{status:r.status,statusText:r.statusText,headers:r.headers});
    }
    if(url.origin!==origin)throw new Error("Explicit loopback egress only");
    const r=await network(input,init);
    if(url.pathname===freshPolicy.routes.read.path&&r.status===200){
      const target=JSON.parse(String(init?.body)).terminal_next_ref;
      const v=parseTerminalFreshView(await r.clone().json(),target);if(v.stored)retained=v;
    }
    return r;
  });
  const owner=createNativeAccountOwnerLocal("synthetic_test");owners.push(owner);
  const ciphertext=createHash("sha256").update(f.bytes()).digest("hex"),authority=f.authority();
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,loopbackBaseUrl:base}});
  const connection=owner.snapshot().connection!,c=connection.workspace,before=await metrics();
  render(<StrictMode><NativeAccountProviderReviewHost provider={owner} deploymentContext="synthetic_test" memberAndSensitiveConsentVerified logout={async()=>({state:"retryable_error"})}/></StrictMode>);
  await u.click(screen.getByRole("button",{name:"루틴"}));await screen.findByText("상태·루틴 이력 저장에 동의했어요.");
  await u.click(screen.getByRole("button",{name:"저장된 이력으로 점검 열기"}));
  for(const name of ["이후 실제 사용·상태 확인","다음 루틴 점검으로","새 입력 가능 여부 확인","새 현재 상태 입력"])await u.click(await screen.findByRole("button",{name}));
  expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");expect(screen.getAllByRole("combobox")).toHaveLength(1);
  await u.selectOptions(screen.getByLabelText("피부 상태 여부"),"reported");
  expect(screen.queryByLabelText("피부 상태 여부")).not.toBeInTheDocument();expect(screen.getAllByRole("combobox")).toHaveLength(1);
  await u.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");await u.click(screen.getByRole("button",{name:"확인 마치기"}));
  await u.click(await screen.findByRole("button",{name:"모두 등록했어요"}));
  for(let i=0;i<2;i++)await u.click(screen.getByRole("button",{name:"해당하는 항목이 없어요"}));
  for(const name of ["없어요","둘 다 사용하지 않아요","받지 않아요","0 — 느끼지 않아요"])await u.click(screen.getByRole("button",{name}));
  expect(await metrics()).toEqual(before);await u.click(screen.getByRole("button",{name:"확인한 입력 저장"}));
  await screen.findByText("입력 저장 여부를 확인하지 못했어요. 답변을 다시 보내기 전에 저장 상태를 확인해 주세요.");
  const saves=()=>f.fetcher.mock.calls.filter(([p])=>new URL(String(p)).pathname===freshPolicy.routes.save.path);
  const reads=()=>f.fetcher.mock.calls.filter(([p])=>new URL(String(p)).pathname===freshPolicy.routes.read.path);
  expect(saves()).toHaveLength(1);expect(reads()).toHaveLength(1);
  expect(screen.queryByRole("button",{name:"점검 요청 화면으로"})).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"확인한 입력 저장"})).not.toBeInTheDocument();
  const failed=await metrics(),original=JSON.parse(String(saves()[0][1]?.body));
  if(scenario==="rollback")expect(failed).toEqual(before);
  else{expect(failed.counts).toEqual(before.counts);expect(failed.history_count).toBe(before.history_count+1);expect(failed.quota_count).toBe(before.quota_count);}
  await u.click(screen.getByRole("button",{name:"입력 저장 상태 확인"}));
  if(scenario==="rollback"){
    await screen.findByRole("heading",{name:"점검 입력을 확인했어요"});
    expect(reads()).toHaveLength(2);expect(saves()).toHaveLength(1);expect(await metrics()).toEqual(before);
    expect(screen.queryByRole("button",{name:"모두 등록했어요"})).not.toBeInTheDocument();
    await u.click(screen.getByRole("button",{name:"확인한 입력 저장"}));
    await screen.findByRole("button",{name:"점검 요청 화면으로"});
    expect(saves()).toHaveLength(2);expect(JSON.parse(String(saves()[1][1]?.body))).toEqual(original);
  }else{await screen.findByRole("button",{name:"점검 요청 화면으로"});expect(reads()).toHaveLength(2);expect(saves()).toHaveLength(1);expect(await metrics()).toEqual(failed);}
  if(!retained)throw new Error("Actual retained original response required");
  const stored=retained as TerminalFreshView;
  expect(stored.observation).toEqual(original.observation);expect(stored.answers).toEqual(original.answers);
  const saved=await metrics();expect(saved.counts).toEqual(before.counts);expect(saved.quota_count).toBe(before.quota_count);expect(saved.history_count).toBe(before.history_count+1);
  await u.click(screen.getByRole("button",{name:"점검 요청 화면으로"}));await screen.findByRole("button",{name:"저장한 입력으로 점검 준비"});
  expect(await metrics()).toEqual(saved);expect(owner.snapshot().connection).toBe(connection);expect(owner.snapshot().state).toBe("ready");expect(c.isCurrent()).toBe(true);
  expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(ciphertext);expect(f.authority()).toEqual(authority);
  expect(await f.metrics()).toMatchObject({security_reads:0,operations:[],unsafe:false});expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  writeFileSync(resolve(process.env.NATIVE_WORKSPACE_NEXT_PG_OUTPUT!,scenario!,"ui-proof.json"),JSON.stringify({scenario,
    explicit_status_read_before_retry:true,no_automatic_read_or_save_retry:true,rollback_retry_exact:scenario==="rollback",
    committed_ACK_read_original_without_resubmit:scenario==="committed_ack_loss",original_observation:original.observation,
    original_answers:original.answers,retained_original_exact:true,core_question_count:2,conditional_detail_count:0,
    same_original_owner_and_workspace:true,native_ciphertext_authority_preserved:true,host_OS_storage_access:false,
    save_requests:saves().length,actual_use_count:0,extra_engine_quota:0,initial_metrics:before,failure_metrics:failed,
    final_metrics:saved,operational_member_device_OS_KMS_E2E:false},null,2)+"\n");
});
