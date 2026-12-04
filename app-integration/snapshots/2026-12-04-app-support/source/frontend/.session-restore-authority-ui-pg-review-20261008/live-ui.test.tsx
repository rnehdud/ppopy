/** Real composed restore; synthetic vault and loopback disposable PostgreSQL. */
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,fireEvent,render,screen} from "@testing-library/react";
import {writeFileSync} from "node:fs";
import AppLaunchShell from "../src/AppLaunchShell";
import {createHttpAppSessionVerifier} from "../src/appAuthentication";
import {APP_SESSION_VAULT_VERSION,createSessionVault,type AppSessionCredential,type SecureValueStore} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";

configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.restoreAllMocks();});

it("cold restore holds the workspace and preserves or clears only the presented credential",async()=>{
  const base=process.env.SESSION_RESTORE_UI_PG_BASE,kind=process.env.SESSION_RESTORE_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PostgreSQL required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://session-restore.invalid";
  const credential:AppSessionCredential={contract_version:APP_SESSION_VAULT_VERSION,session_token:"s".repeat(43),expires_at:"2099-01-01T00:00:00Z"};
  let stored:string|null=JSON.stringify(credential);
  const store={get:vi.fn(async()=>stored),set:vi.fn(async(_key:string,value:string)=>{stored=value;}),
    remove:vi.fn(async()=>{stored=null;})} satisfies SecureValueStore;
  const vault=createSessionVault(store);
  const save=vi.spyOn(vault,"save");
  const calls:{method:string|undefined;path:string;status:number}[]=[];
  const session="/api/v1/app/auth/session";
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==synthetic||![session,navigation.portfolio_http.path].includes(url.pathname)||init?.method!=="GET")throw new Error("Only synthetic restore/portfolio GET allowed");
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Unexpected fixture mapping");
    calls.push({method:init.method,path:url.pathname,status:response.status});
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  const verifier=createHttpAppSessionVerifier(fetcher,{baseUrl:synthetic,allowedBaseUrls:[synthetic]});
  render(<AppLaunchShell connectionsEnabled newNavigationEnabled sessionVault={vault} sessionVerifier={verifier}
    fetcher={fetcher} portfolioApiBaseUrl={synthetic} allowedPortfolioApiBaseUrls={[synthetic]}/>);
  if(kind==="retryable_contract"){
    await screen.findByRole("heading",{name:"로그인 상태를 확인하지 못했어요"});
    expect(calls.map(c=>c.path)).toEqual([session]);expect(calls[0].status).toBe(503);
    expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
    expect(await vault.load()).toEqual(credential);expect(store.remove).not.toHaveBeenCalled();
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,500));});expect(calls).toHaveLength(1);
    fireEvent.click(screen.getByRole("button",{name:"다시 확인"}));
    await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
    expect(calls.map(c=>[c.path,c.status])).toEqual([[session,503],[session,200],[navigation.portfolio_http.path,200]]);
    expect(store.remove).not.toHaveBeenCalled();expect(await vault.load()).toEqual(credential);
  }else if(kind==="rotated_bearer"){
    await screen.findByRole("heading",{name:"내 루틴을 이어서 관리해요"});
    expect(calls.map(c=>[c.path,c.status])).toEqual([[session,401]]);
    expect(stored).toBeNull();expect(store.remove).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
  }else throw new Error("Unknown synthetic case");
  const count=calls.length;
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,500));});expect(calls).toHaveLength(count);
  expect(save).not.toHaveBeenCalled();expect(store.set).not.toHaveBeenCalled();
  writeFileSync(process.env.SESSION_RESTORE_UI_PG_PROOF!,JSON.stringify({case:kind,calls,
    no_extra_automatic_request:true,explicit_retry_only:kind==="retryable_contract",
    credential_cleanup_calls:store.remove.mock.calls.length,original_JS_vault:true,synthetic_secure_store:true,
    no_consent_grant:true,no_actual_use_record:true,operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
