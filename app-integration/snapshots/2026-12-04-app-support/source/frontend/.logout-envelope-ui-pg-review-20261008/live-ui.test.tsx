/** Explicit logout via original HTTP, original JS vault and disposable PG. */
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,fireEvent,render,screen,within} from "@testing-library/react";
import {writeFileSync} from "node:fs";
import AppLaunchShell from "../src/AppLaunchShell";
import {APP_SESSION_VAULT_VERSION,createSessionVault,type AppSessionCredential,type SecureValueStore} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";

configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.restoreAllMocks();});
it("only explicit logout sends DELETE; failed server revocation preserves the vault",async()=>{
  const base=process.env.LOGOUT_UI_PG_BASE,kind=process.env.LOGOUT_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PostgreSQL required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://logout-envelope.invalid";
  const credential:AppSessionCredential={contract_version:APP_SESSION_VAULT_VERSION,session_token:"s".repeat(43),expires_at:"2099-01-01T00:00:00Z"};
  let stored:string|null=JSON.stringify(credential);
  const store={get:vi.fn(async()=>stored),set:vi.fn(async(_key:string,value:string)=>{stored=value;}),
    remove:vi.fn(async()=>{stored=null;})} satisfies SecureValueStore;
  const vault=createSessionVault(store);
  const calls:{method:string|undefined;path:string;status:number}[]=[];
  const session="/api/v1/app/auth/session";
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==synthetic||!(url.pathname===session&&init?.method==="DELETE" || url.pathname===navigation.portfolio_http.path&&init?.method==="GET"))throw new Error("Only synthetic portfolio GET and logout DELETE allowed");
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Unexpected fixture mapping");
    calls.push({method:init?.method,path:url.pathname,status:response.status});
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  render(<AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled sessionVault={vault}
    sessionApiBaseUrl={synthetic} allowedSessionApiBaseUrls={[synthetic]}
    fetcher={fetcher} portfolioApiBaseUrl={synthetic} allowedPortfolioApiBaseUrls={[synthetic]}/>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  fireEvent.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"마이"}));
  expect(calls).toHaveLength(1);expect(store.remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"로그아웃"}));
  if(kind==="success"){
    await screen.findByRole("heading",{name:"내 루틴을 이어서 관리해요"});
    expect(stored).toBeNull();expect(store.remove).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
  }else if(kind==="reclosed"){
    expect(await screen.findByRole("alert")).toHaveTextContent("서버 확인에 실패해 기기 세션을 보존했습니다");
    expect(await vault.load()).toEqual(credential);expect(store.remove).not.toHaveBeenCalled();
  }else throw new Error("Unknown synthetic case");
  expect(calls.map(c=>[c.method,c.status])).toEqual([["GET",200],["DELETE",kind==="success"?200:503]]);
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,500));});expect(calls).toHaveLength(2);
  expect(store.set).not.toHaveBeenCalled();
  writeFileSync(process.env.LOGOUT_UI_PG_PROOF!,JSON.stringify({case:kind,calls,explicit_DELETE:1,
    no_extra_automatic_request:true,credential_cleanup_calls:store.remove.mock.calls.length,
    original_JS_vault:true,synthetic_secure_store:true,no_server_deletion_or_consent_grant:true,
    operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
