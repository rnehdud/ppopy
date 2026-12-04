/** Product editor + original HTTP adapter; synthetic account and vault only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,fireEvent,render,screen,within} from "@testing-library/react";
import {writeFileSync} from "node:fs";
import AppLaunchShell from "../src/AppLaunchShell";
import {APP_SESSION_VAULT_VERSION,type AppSessionCredential,type SessionVault} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";
configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.restoreAllMocks();});
it("failed edited portfolio remains local without automatic retry; explicit retry uses same revision",async()=>{
  const base=process.env.PORTFOLIO_WRITE_AUTHORITY_UI_PG_BASE,kind=process.env.PORTFOLIO_WRITE_AUTHORITY_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PostgreSQL required");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://portfolio-write.invalid";
  const credential:AppSessionCredential={contract_version:APP_SESSION_VAULT_VERSION,session_token:"t".repeat(40),expires_at:"2099-01-01T00:00:00Z"};
  const vault={load:vi.fn(async()=>credential),save:vi.fn(async()=>{}),clear:vi.fn(async()=>{})} satisfies SessionVault;
  const calls:{method:string|undefined;body:unknown}[]=[];
  const control=async(path:string)=>JSON.parse(await(await network(origin+"/__fixture/"+path)).text());
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));if(url.origin!==synthetic||url.pathname!==navigation.portfolio_http.path)throw new Error("Only synthetic portfolio route allowed");
    calls.push({method:init?.method,body:init?.body?JSON.parse(String(init.body)):null});
    const response=await network(origin+url.pathname,init);if(response.redirected||response.url!==origin+url.pathname)throw new Error("Unexpected fixture mapping");
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  render(<StrictMode><AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled sessionVault={vault}
    fetcher={fetcher} portfolioApiBaseUrl={synthetic} allowedPortfolioApiBaseUrls={[synthetic]}/></StrictMode>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);expect(calls).toHaveLength(1);
  await control("arm");fireEvent.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"루틴"}));
  fireEvent.change(screen.getByLabelText("보습 크림 사용 시간"),{target:{value:"pm"}});
  await screen.findByRole("alert");expect(screen.getByRole("alert")).toHaveTextContent("저장 결과를 확인하지 못했어요");
  expect(screen.getByRole("alert")).not.toHaveTextContent("아직 계정에 반영되지");
  expect(screen.getByLabelText("보습 크림 사용 시간")).toHaveValue("pm");
  expect(calls.map(r=>r.method)).toEqual(["GET","PUT"]);
  const failed=await control("metrics");await act(async()=>{await new Promise(resolve=>setTimeout(resolve,500));});
  expect(await control("metrics")).toEqual(failed);expect(calls).toHaveLength(2);
  await control("restore");fireEvent.click(screen.getByRole("button",{name:kind==="committed"?"계정에 저장된 내용 다시 불러오기":"다시 저장"}));
  await screen.findByText(kind==="committed"?/계정에 저장된 화장품을 불러왔어요/:/계정에 저장했어요/);expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(calls.map(r=>r.method)).toEqual(kind==="committed"?["GET","PUT","GET"]:["GET","PUT","PUT"]);
  if(kind!=="committed"){
    expect(calls[2].body).toEqual(calls[1].body);
    expect(calls[2].body).toMatchObject({expected_revision:1,portfolio:{periods:{am:[],pm:["catalog:cream-1"]}}});
  }
  expect(vault.save).not.toHaveBeenCalled();expect(vault.clear).not.toHaveBeenCalled();
  writeFileSync(process.env.PORTFOLIO_WRITE_AUTHORITY_UI_PG_PROOF!,JSON.stringify({case:kind,calls,
    draft_preserved:true,no_automatic_GET_or_PUT:true,explicit_retry_or_reload_only:true,expected_revision:1,
    unconfirmed_save_not_claimed_as_no_write:true,
    synthetic_vault:true,credential_cleanup_calls:0,actual_use_record_created:false,
    operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
