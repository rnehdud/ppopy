import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,fireEvent,render,screen,within} from "@testing-library/react";
import {writeFileSync} from "node:fs";
import AppLaunchShell from "../src/AppLaunchShell";
import {APP_SESSION_VAULT_VERSION,createSessionVault,type SecureValueStore} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";

configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.restoreAllMocks();});
it("discards an obsolete saved-list read and reconciles an unconfirmed commit only on explicit reload",async()=>{
  const base=process.env.SAVED_READ_UI_PG_BASE,kind=process.env.SAVED_READ_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PostgreSQL required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://saved-list-review.invalid";
  const credential={contract_version:APP_SESSION_VAULT_VERSION,session_token:"s".repeat(43),expires_at:"2099-01-01T00:00:00Z"};
  let stored:string|null=JSON.stringify(credential);
  const secure={get:vi.fn(async()=>stored),set:vi.fn(async(_key:string,value:string)=>{stored=value;}),remove:vi.fn(async()=>{stored=null;})} satisfies SecureValueStore;
  const vault=createSessionVault(secure);
  const calls:{method:string|undefined;status:number}[]=[];
  let portfolioRequests=0;
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==synthetic||!(url.pathname===navigation.saved_candidates_http.path&&['GET','PUT'].includes(init?.method||"") || url.pathname===navigation.portfolio_http.path&&init?.method==='GET'))throw new Error("Only synthetic saved candidates and required portfolio HTTP allowed");
    const response=await network(origin+url.pathname,init);
    if(url.pathname===navigation.portfolio_http.path)portfolioRequests+=1;
    else calls.push({method:init?.method,status:response.status});
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  render(<AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled sessionVault={vault}
    fetcher={fetcher} savedCandidatesApiBaseUrl={synthetic} allowedSavedCandidatesApiBaseUrls={[synthetic]}
    portfolioApiBaseUrl={synthetic} allowedPortfolioApiBaseUrls={[synthetic]}/>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  fireEvent.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"탐색"}));
  if(kind==='revision'||kind==='closed'){
    expect(await screen.findByRole("alert")).toHaveTextContent("저장한 후보를 불러오지 못했어요");
    expect(screen.queryByRole("button",{name:"브랜드 크림"})).not.toBeInTheDocument();
    expect(screen.queryByRole("button",{name:"새 후보"})).not.toBeInTheDocument();
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,300));});expect(calls).toHaveLength(1);
    if(kind==='revision'){
      fireEvent.click(screen.getByRole("button",{name:"후보 다시 불러오기"}));
      await screen.findByRole("button",{name:"새 후보"});
      expect(screen.queryByRole("button",{name:"브랜드 크림"})).not.toBeInTheDocument();
      expect(calls).toEqual([{method:'GET',status:409},{method:'GET',status:200}]);
    }else expect(calls).toEqual([{method:'GET',status:403}]);
  }else if(kind==='commit_reply_lost'){
    await screen.findByRole("button",{name:"브랜드 크림"});
    fireEvent.click(screen.getByRole("button",{name:"저장 취소"}));
    await screen.findByText("후보 저장을 확인하지 못했어요. 반영됐을 수 있으니 저장한 후보를 다시 불러와 주세요.");
    expect(screen.getByRole("button",{name:"브랜드 크림"})).toBeInTheDocument();
    expect(screen.getByRole("button",{name:"저장 취소"})).toBeDisabled();
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,300));});expect(calls).toHaveLength(2);
    fireEvent.click(screen.getByRole("button",{name:"다른 기기의 후보 다시 불러오기"}));
    await screen.findByText("아직 저장한 후보가 없어요.");
    expect(screen.queryByRole("button",{name:"브랜드 크림"})).not.toBeInTheDocument();
    expect(calls).toEqual([{method:'GET',status:200},{method:'PUT',status:503},{method:'GET',status:200}]);
  }else throw new Error("Unknown synthetic case");
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,300));});
  expect(calls).toHaveLength(kind==='revision'?2:kind==='closed'?1:3);
  expect(portfolioRequests).toBe(1);
  expect(await vault.load()).toEqual(credential);expect(secure.remove).not.toHaveBeenCalled();expect(secure.set).not.toHaveBeenCalled();
  writeFileSync(process.env.SAVED_READ_UI_PG_PROOF!,JSON.stringify({case:kind,calls,no_automatic_request:true,
    original_JS_vault:true,credential_changes:0,no_actual_use_or_consent_or_purchase:true,
    operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
