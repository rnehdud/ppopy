/** Actual composed bearer/member route; synthetic vault and disposable PG only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,fireEvent,render,screen,within} from "@testing-library/react";
import {writeFileSync} from "node:fs";
import AppLaunchShell from "../src/AppLaunchShell";
import {APP_SESSION_VAULT_VERSION,type AppSessionCredential,type SessionVault} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";
configure({asyncUtilTimeout:10000});afterEach(()=>{cleanup();vi.restoreAllMocks();});
it("basic member reads and explicitly edits products without sensitive consent or extra requests",async()=>{
  const base=process.env.PORTFOLIO_MEMBER_UI_PG_BASE,kind=process.env.PORTFOLIO_MEMBER_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PostgreSQL required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://portfolio-member.invalid";
  const credential:AppSessionCredential={contract_version:APP_SESSION_VAULT_VERSION,session_token:"s".repeat(43),expires_at:"2099-01-01T00:00:00Z"};
  const vault={load:vi.fn(async()=>credential),save:vi.fn(async()=>{}),clear:vi.fn(async()=>{})} satisfies SessionVault;
  const calls:{method:string|undefined;body:unknown}[]=[];
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));if(url.origin!==synthetic||url.pathname!==navigation.portfolio_http.path)throw new Error("Only synthetic portfolio route allowed");
    calls.push({method:init?.method,body:init?.body?JSON.parse(String(init.body)):null});
    const response=await network(origin+url.pathname,init);if(response.redirected||response.url!==origin+url.pathname)throw new Error("Unexpected fixture mapping");
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  render(<StrictMode><AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled sessionVault={vault}
    fetcher={fetcher} portfolioApiBaseUrl={synthetic} allowedPortfolioApiBaseUrls={[synthetic]}/></StrictMode>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);expect(calls).toHaveLength(1);
  fireEvent.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"루틴"}));
  fireEvent.change(screen.getByLabelText("보습 크림 사용 시간"),{target:{value:"pm"}});
  await screen.findByText(/계정에 저장했어요/);expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByLabelText("보습 크림 사용 시간")).toHaveValue("pm");
  expect(calls.map(r=>r.method)).toEqual(["GET","PUT"]);
  expect(calls[1].body).toMatchObject({expected_revision:1,portfolio:{periods:{am:[],pm:["catalog:cream-1"]}}});
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,500));});expect(calls).toHaveLength(2);
  expect(vault.save).not.toHaveBeenCalled();expect(vault.clear).not.toHaveBeenCalled();
  writeFileSync(process.env.PORTFOLIO_MEMBER_UI_PG_PROOF!,JSON.stringify({case:kind,calls,initial_GET:1,explicit_edit_PUT:1,
    no_extra_request:true,no_sensitive_consent_grant:true,actual_use_record_created:false,
    synthetic_vault:true,credential_cleanup_calls:0,operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
