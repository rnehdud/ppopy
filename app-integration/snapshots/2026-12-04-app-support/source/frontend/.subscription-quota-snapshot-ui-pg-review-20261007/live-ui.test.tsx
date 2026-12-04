/** Real OFF UI/HTTP/PG with injected synthetic store-head interleavings. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,render,screen,within} from "@testing-library/react";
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
it("changed server snapshot hides old settings until explicit current read",async()=>{
  const base=process.env.SUBSCRIPTION_QUOTA_SNAPSHOT_UI_PG_BASE,kind=process.env.SUBSCRIPTION_QUOTA_SNAPSHOT_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh isolated PG required; no fallback");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture(),u=userEvent.setup();
  const control=async(path:string)=>JSON.parse(await(await network(origin+"/__fixture/"+path)).text());
  const quota=navigation.quota_status_http.path,subscription=navigation.subscription_status_http.path;
  const paths=[quota,subscription,consent.http.path];
  const calls:{path:string;method:string|undefined}[]=[];
  f.fetcher.mockImplementation(async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==f.options.baseUrl||!paths.includes(url.pathname))throw new Error("Synthetic status routes only");
    calls.push({path:url.pathname,method:init?.method});
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Fixture mapping changed");
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  });
  const owner=createNativeAccountOwnerLocal("synthetic_test");owners.push(owner);
  const beforeCipher=createHash("sha256").update(f.bytes()).digest("hex"),authority=f.authority(),cas=vi.fn(async()=>true);
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,vault:{...f.vault,clearIfCurrent:cas},loopbackBaseUrl:base}});
  const c=owner.snapshot().connection!.workspace,initial=await control("metrics");
  render(<StrictMode><NativeAccountProviderReviewHost provider={owner} deploymentContext="synthetic_test" memberAndSensitiveConsentVerified logout={async()=>({state:"retryable_error"})}/></StrictMode>);
  expect(calls).toHaveLength(0);
  await u.click(screen.getByRole("button",{name:"마이"}));
  await screen.findByRole("heading",{name:"구독 이용 중이에요"});
  await screen.findByRole("heading",{name:"남은 이용 횟수"});
  expect(screen.getByText("30회 중 29회 남았어요")).toBeInTheDocument();
  expect(screen.getByText("횟수 제한 없이 이용해요")).toBeInTheDocument();
  expect(screen.getByText("처리 중인 1회가 예약되어 있어요.")).toBeInTheDocument();
  expect(calls).toHaveLength(3);
  const isQuota=kind==="quota_renewal",target=isQuota?quota:subscription,other=isQuota?subscription:quota;
  const button=isQuota?"횟수 다시 확인":"상태 다시 확인";
  await control("arm");
  await u.click(screen.getByRole("button",{name:button}));
  await screen.findByRole("heading",{name:isQuota?"이용 횟수를 확인할 수 없어요":"구독 상태를 확인할 수 없어요"});
  if(isQuota)expect(screen.queryByText(/30회 중/)).not.toBeInTheDocument();
  else expect(screen.queryByRole("heading",{name:"구독 이용 중이에요"})).not.toBeInTheDocument();
  const failureCalls=[...calls];
  await act(async()=>{await c.settled();});
  expect(calls).toEqual(failureCalls);expect(calls).toHaveLength(4);
  expect(calls.filter(x=>x.path===target)).toHaveLength(2);
  expect(calls.filter(x=>x.path===other)).toHaveLength(1);
  expect(await control("metrics")).toEqual({...initial,mutation_count:1});
  await u.click(screen.getByRole("button",{name:button}));
  if(isQuota){
    await screen.findByRole("heading",{name:"남은 이용 횟수"});
    expect(screen.getByText("30회 중 30회 남았어요")).toBeInTheDocument();
    expect(screen.getByText("횟수 제한 없이 이용해요")).toBeInTheDocument();
    expect(screen.queryByText("처리 중인 1회가 예약되어 있어요.")).not.toBeInTheDocument();
    expect(screen.queryByText("30회 중 29회 남았어요")).not.toBeInTheDocument();
  }else{
    await screen.findByRole("heading",{name:kind==="subscription_revoke"?"구독 이용이 종료됐어요":"구독 해지가 예약됐어요"});
  }
  expect(calls).toHaveLength(5);
  await u.click(screen.getByRole("button",{name:isQuota?"상태 다시 확인":"횟수 다시 확인"}));
  if(isQuota)await screen.findByRole("heading",{name:"구독 이용 중이에요"});
  else{
    await screen.findByRole("heading",{name:"남은 이용 횟수"});
    if(kind==="subscription_revoke"){
      const panel=screen.getByRole("heading",{name:"남은 이용 횟수"}).closest("section")!;
      expect(within(panel).getByText("5회 중 5회 남았어요")).toBeInTheDocument();
      expect(within(panel).getByText("1회 중 1회 남았어요")).toBeInTheDocument();
      expect(screen.queryByText(/30회 중/)).not.toBeInTheDocument();
    }else expect(screen.getByText("30회 중 29회 남았어요")).toBeInTheDocument();
  }
  expect(calls).toHaveLength(6);expect(calls.every(x=>x.method==="GET")).toBe(true);
  expect(calls.filter(x=>x.path===target)).toHaveLength(3);
  expect(calls.filter(x=>x.path===other)).toHaveLength(2);
  expect(calls.filter(x=>x.path===consent.http.path)).toHaveLength(1);
  expect(cas).not.toHaveBeenCalled();expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(beforeCipher);expect(f.authority()).toEqual(authority);
  expect(c.isCurrent()).toBe(true);expect(owner.accountClosureSnapshot().state).toBe("none");
  const native=await f.metrics();expect(native).toMatchObject({unsafe:false,security_reads:0,operations:[]});
  expect(await control("metrics")).toEqual({...initial,mutation_count:1});
  writeFileSync(process.env.SUBSCRIPTION_QUOTA_SNAPSHOT_UI_PG_PROOF!,JSON.stringify({case:kind,requests:calls,
    initial,final:await control("metrics"),native_metrics:native,old_projection_hidden:true,
    explicit_reentry_only:true,credential_cleanup_calls:cas.mock.calls.length,
    no_inferred_account_withdrawal:true,actual_use_count:0,no_purchase_or_restore:true,
    host_keychain_access:false,operating_member_device_OS_KMS_StoreKit_E2E:false},null,2)+"\n");
});
