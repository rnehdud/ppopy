/** Actual OFF UI, real Node fetch/admin PG and temp Swift authority only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,render,screen,waitFor,within} from "@testing-library/react";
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
it("Q4/Q5 navigation suppresses retired displays and preserves explicit original work",async()=>{
  const base=process.env.Q4_Q5_NAVIGATION_PG_BASE,kind=process.env.Q4_Q5_NAVIGATION_PG_CASE;
  if(!base||!kind)throw new Error("Fresh isolated PG required; no fallback");
  const origin=new URL(base).origin,network=globalThis.fetch,f=nativeRecoveryFixture(),u=userEvent.setup();
  const control=async(path:string)=>JSON.parse(await (await network(origin+"/__fixture/"+path)).text());
  const quota=navigation.quota_status_http.path,subscription=navigation.subscription_status_http.path;
  const requestPaths=[quota,subscription,consent.http.path];
  const calls:(typeof f.fetcher.mock.calls[number])[]=[];
  f.fetcher.mockImplementation(async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==f.options.baseUrl||!(requestPaths.includes(url.pathname)||url.pathname.startsWith("/v1/app/product-lookup")))throw new Error("Explicit synthetic route only");
    calls.push([input,init]);
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Fixture mapping target changed");
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  });
  const owner=createNativeAccountOwnerLocal("synthetic_test");owners.push(owner);
  const ciphertext=createHash("sha256").update(f.bytes()).digest("hex"),authority=f.authority(),cas=vi.fn(async()=>true);
  await owner.replaceSyntheticContext({fetcher:f.fetcher,driver:f.driver,options:{...f.options,vault:{...f.vault,clearIfCurrent:cas},loopbackBaseUrl:base}});
  const c=owner.snapshot().connection!.workspace,initial=await control("metrics");
  render(<StrictMode><NativeAccountProviderReviewHost provider={owner} deploymentContext="synthetic_test" memberAndSensitiveConsentVerified logout={async()=>({state:"retryable_error"})}/></StrictMode>);
  expect(calls).toHaveLength(0);
  const count=(path:string)=>calls.filter(([url])=>new URL(String(url)).pathname===path).length;
  const settings=async()=>{await u.click(screen.getByRole("button",{name:"마이"}));};
  await settings();
  if(kind==="settings_navigation"){
    await screen.findByRole("heading",{name:"이용 횟수를 확인할 수 없어요"});
    await screen.findByRole("button",{name:"상태 다시 확인"});
    expect(count(quota)).toBe(1);expect(count(subscription)).toBe(1);expect(count(consent.http.path)).toBe(1);
    expect(screen.queryByText(/5회 중|1회 중|무료로 이용 중이에요/)).not.toBeInTheDocument();
    expect(await control("metrics")).toEqual(initial);
    await control("hold-status");
    await u.click(screen.getByRole("button",{name:"횟수 다시 확인"}));
    await u.click(screen.getByRole("button",{name:"상태 다시 확인"}));
    expect(await control("held")).toEqual({held:true});
    expect(count(quota)).toBe(2);expect(count(subscription)).toBe(2);
    const held=calls.filter(([url])=>[quota,subscription].includes(new URL(String(url)).pathname)).slice(-2);
    await u.click(screen.getByRole("button",{name:"홈"}));
    await waitFor(()=>expect(held.every(([,init])=>init?.signal?.aborted)).toBe(true));
    expect(screen.queryByText(/남은 이용 횟수|무료로 이용 중이에요/)).not.toBeInTheDocument();
    await control("release");await act(async()=>{await c.settled();});
    expect(screen.getByRole("heading",{name:"내 루틴을 이어서 확인해요"})).toBeInTheDocument();
    expect(count(quota)).toBe(2);expect(count(subscription)).toBe(2);
    await settings();await screen.findByRole("heading",{name:"남은 이용 횟수"});
    await screen.findByRole("heading",{name:"무료로 이용 중이에요"});
    expect(count(quota)).toBe(3);expect(count(subscription)).toBe(3);expect(count(consent.http.path)).toBe(2);
    expect(screen.getByText("5회 중 5회 남았어요")).toBeInTheDocument();
  }else{
    await screen.findByRole("heading",{name:"남은 이용 횟수"});await screen.findByRole("heading",{name:"무료로 이용 중이에요"});
    expect(count(quota)).toBe(1);expect(count(subscription)).toBe(1);expect(count(consent.http.path)).toBe(1);
    if(kind==="status_401"){
      await control("end-session");
      await u.click(screen.getByRole("button",{name:"횟수 다시 확인"}));
      await screen.findByRole("heading",{name:"계정 연결을 다시 확인해 주세요"});
      expect(c.isCurrent()).toBe(false);expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
      expect(count(quota)).toBe(2);expect(count(subscription)).toBe(1);
      expect(owner.snapshot().state).toBe("ready");expect(owner.accountClosureSnapshot().state).toBe("none");
      const before=calls.length;await expect(c.subscription.read()).rejects.toThrow();expect(calls).toHaveLength(before);
    }else{
      expect(screen.getByText("5회 중 1회 남았어요")).toBeInTheDocument();
      await u.click(screen.getByRole("button",{name:"탐색"}));await waitFor(()=>expect(screen.getByLabelText("제품명과 용량")).toBeEnabled());
      await u.type(screen.getByLabelText("제품명과 용량"),"SYNTHETIC SERUM 30ml");await u.click(screen.getByRole("button",{name:"검색 시작"}));
      await screen.findByText("검색 요청을 접수했어요. 결과는 직접 확인해 주세요.");
      await control("finish");await control("hold-lookup");
      await u.click(screen.getByRole("button",{name:"검색 결과 확인"}));expect(await control("held")).toEqual({held:true});
      const original=calls.find(([url,init])=>new URL(String(url)).pathname.startsWith("/v1/app/product-lookup/")&&init?.method==="GET")!;
      await u.click(screen.getByRole("button",{name:"홈"}));await waitFor(()=>expect(original[1]?.signal?.aborted).toBe(true));
      expect(screen.queryByRole("region",{name:"확인이 필요한 검색 후보"})).not.toBeInTheDocument();
      await control("release");await act(async()=>{await c.settled();});
      const before=calls.length;
      await u.click(screen.getByRole("button",{name:"탐색"}));await waitFor(()=>expect(screen.getByRole("button",{name:"이전 검색 상태 확인"})).toBeEnabled());
      expect(calls).toHaveLength(before);expect(screen.queryByRole("region",{name:"확인이 필요한 검색 후보"})).not.toBeInTheDocument();
      // Interrupted delivery is uncertain even though this fixture committed.
      // Only explicit original-request metadata recovery permits another read.
      expect(screen.getByRole("button",{name:"검색 결과 확인"})).toBeDisabled();
      await u.click(screen.getByRole("button",{name:"이전 검색 상태 확인"}));
      await waitFor(()=>expect(screen.getByRole("button",{name:"검색 결과 확인"})).toBeEnabled());
      expect(calls.at(-1)?.[1]?.method).toBe("GET");
      expect(new URL(String(calls.at(-1)?.[0])).pathname).toMatch(/^\/v1\/app\/product-lookup\/requests\/[a-f0-9-]+$/);
      await u.click(screen.getByRole("button",{name:"검색 결과 확인"}));
      const candidates=await screen.findByRole("region",{name:"확인이 필요한 검색 후보"});expect(within(candidates).getByText("제품 정보 확인이 필요해요")).toBeInTheDocument();
      expect(calls.at(-1)?.[0]).toBe(original[0]);expect(calls.at(-1)?.[1]?.method).toBe("GET");
      const settled=await control("metrics");
      await u.type(screen.getByLabelText("제품명과 용량"),"SYNTHETIC OVER LIMIT");await u.click(screen.getByRole("button",{name:"검색 시작"}));
      await screen.findByText("현재 이용 횟수를 모두 사용했어요.");expect(await control("metrics")).toEqual(settled);
      expect(calls.filter(([,i])=>i?.method==="POST")).toHaveLength(2);
      await settings();await screen.findByRole("heading",{name:"남은 이용 횟수"});
      expect(screen.getByText("5회 중 0회 남았어요")).toBeInTheDocument();
      expect(screen.queryByText("처리 중인 1회가 예약되어 있어요.")).not.toBeInTheDocument();
    }
  }
  expect(cas).not.toHaveBeenCalled();expect(f.vault.save).not.toHaveBeenCalled();expect(f.vault.clear).not.toHaveBeenCalled();
  expect(calls.every(([,i])=>i?.method!=="DELETE")).toBe(true);expect(owner.accountClosureSnapshot().state).toBe("none");
  const native=await f.metrics();expect(native).toMatchObject({unsafe:false});
  if(kind!=="lookup_limit_navigation"){
    expect(createHash("sha256").update(f.bytes()).digest("hex")).toBe(ciphertext);expect(f.authority()).toEqual(authority);
    expect(native.operations).toEqual([]);expect(native.security_reads).toBe(0);expect(await control("metrics")).toEqual(initial);
  }else{
    // This counter belongs to injected SyntheticSecurity, never host Keychain.
    // Explicit lookup performs the existing checkpoint/key protocol; status-only
    // reads above have no synthetic security/checkpoint calls at all.
    expect(native.security_reads).toBeGreaterThan(0);expect(native.operations.length).toBeGreaterThan(0);
  }
  writeFileSync(process.env.Q4_Q5_NAVIGATION_PG_PROOF!,JSON.stringify({case:kind,initial,final:await control("metrics"),
    requests:calls.map(([url,init])=>({path:new URL(String(url)).pathname,method:init?.method,aborted:init?.signal?.aborted})),
    native_metrics:native,security_read_counter:"injected_synthetic_security_only",host_keychain_access:false,
    credential_cleanup_calls:cas.mock.calls.length,owner_state:owner.snapshot().state,
    no_inferred_account_withdrawal:true,actual_use_count:0,no_purchase_or_restore:true,
    operating_member_device_OS_KMS_E2E:false},null,2)+"\n");
});
