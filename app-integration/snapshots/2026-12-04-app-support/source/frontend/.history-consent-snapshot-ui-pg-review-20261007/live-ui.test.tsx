/** Real OFF optional choice UI, changed PG receipt, explicit refresh only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,render,screen} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import {createHash} from "node:crypto";
import NativeAccountProviderReviewHost from "../src/NativeAccountProviderReviewHost";
import {createNativeAccountOwnerLocal} from "../src/nativeAccountOwnerLocal";
import {nativeRecoveryFixture,closeRecoveryFixtures} from "../src/__tests__/nativeRecoveryChannelFixture";
import navigation from "../../skin_engine/config/miray_navigation.json";
import consent from "../../skin_engine/config/app_history_consent.json";

configure({asyncUtilTimeout:10000});
const owners:ReturnType<typeof createNativeAccountOwnerLocal>[]=[];
afterEach(async()=>{cleanup();for(const o of owners.splice(0))await o.dispose();await closeRecoveryFixtures();vi.restoreAllMocks();});
it("changed consent withholds storage and choices until explicit current read",async()=>{
  const base=process.env.HISTORY_CONSENT_SNAPSHOT_UI_PG_BASE,kind=process.env.HISTORY_CONSENT_SNAPSHOT_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh isolated PG required; no fallback");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture(),u=userEvent.setup();
  const control=async(path:string)=>JSON.parse(await(await network(origin+"/__fixture/"+path)).text());
  const paths=[navigation.quota_status_http.path,navigation.subscription_status_http.path,consent.http.path];
  const calls:{path:string;method:string|undefined}[]=[];
  f.fetcher.mockImplementation(async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==f.options.baseUrl||!paths.includes(url.pathname))throw new Error("Synthetic settings routes only");
    calls.push({path:url.pathname,method:init?.method});
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Fixture mapping changed");
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  });
  const owner=createNativeAccountOwnerLocal("synthetic_test");owners.push(owner);
  const beforeCipher=createHash("sha256").update(f.bytes()).digest("hex"),authority=f.authority(),cas=vi.fn(async()=>true);
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,vault:{...f.vault,clearIfCurrent:cas},loopbackBaseUrl:base}});
  const c=owner.snapshot().connection!.workspace;
  render(<StrictMode><NativeAccountProviderReviewHost provider={owner} deploymentContext="synthetic_test" memberAndSensitiveConsentVerified logout={async()=>({state:"retryable_error"})}/></StrictMode>);
  expect(calls).toHaveLength(0);
  await u.click(screen.getByRole("button",{name:"마이"}));
  await screen.findByText(kind==="grant_end"?"이력 저장에 동의하지 않은 상태예요.":"상태·루틴 이력 저장에 동의했어요.");
  await screen.findByRole("heading",{name:"남은 이용 횟수"});
  expect(calls).toHaveLength(3);
  await control("arm");
  if(kind==="grant_end"){
    const checkbox=screen.getByRole("checkbox");expect(checkbox).not.toBeChecked();
    await u.click(checkbox);await u.click(screen.getByRole("button",{name:"선택 동의 저장"}));
  }else if(kind==="withdraw_regrant"){
    await u.click(screen.getByRole("button",{name:"이력 저장 동의 철회"}));
    expect(calls).toHaveLength(3);
    await u.click(screen.getByRole("button",{name:"철회하고 이력 파기 시작"}));
  }else await u.click(screen.getByRole("button",{name:"이력 저장 동의 다시 확인"}));
  await screen.findByRole("alert");
  expect(screen.queryByText("상태·루틴 이력 저장에 동의했어요.")).not.toBeInTheDocument();
  expect(screen.queryByText("이력 저장에 동의하지 않은 상태예요.")).not.toBeInTheDocument();
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"이력 저장 동의 철회"})).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"선택 동의 저장"})).not.toBeInTheDocument();
  if(kind==="withdraw_regrant")expect(screen.getByRole("alert")).toHaveTextContent("자동으로 다시 요청하지 않아요");
  const failedCalls=[...calls],after=await control("metrics");
  await act(async()=>{await c.settled();});
  expect(calls).toEqual(failedCalls);expect(calls).toHaveLength(4);
  expect(await control("metrics")).toEqual(after);
  await u.click(screen.getByRole("button",{name:"이력 저장 동의 다시 확인"}));
  const ended=kind==="read_end"||kind==="grant_end";
  await screen.findByText(ended?"이력 저장에 동의하지 않은 상태예요.":"상태·루틴 이력 저장에 동의했어요.");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  if(ended){expect(screen.getByRole("checkbox")).not.toBeChecked();expect(screen.getByRole("button",{name:"선택 동의 저장"})).toBeDisabled();}
  expect(calls).toHaveLength(5);
  expect(calls.filter(x=>x.path===consent.http.path).map(x=>x.method)).toEqual(kind.startsWith("read")?["GET","GET","GET"]:["GET","POST","GET"]);
  expect(cas).not.toHaveBeenCalled();expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(beforeCipher);expect(f.authority()).toEqual(authority);
  expect(c.isCurrent()).toBe(true);expect(owner.accountClosureSnapshot().state).toBe("none");
  const native=await f.metrics();expect(native).toMatchObject({unsafe:false,security_reads:0,operations:[]});
  expect(await control("metrics")).toEqual(after);
  writeFileSync(process.env.HISTORY_CONSENT_SNAPSHOT_UI_PG_PROOF!,JSON.stringify({case:kind,requests:calls,
    final:after,native_metrics:native,old_projection_and_choices_hidden:true,explicit_reentry_only:true,
    automatic_choice_replay:false,fresh_grant_checkbox_unchecked:ended,credential_cleanup_calls:cas.mock.calls.length,
    actual_use_count:0,no_purchase_or_restore:true,host_keychain_access:false,
    operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
