/** Actual product UI and HTTP adapter; synthetic vault, local server only. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {act,cleanup,configure,fireEvent,render,screen,within} from "@testing-library/react";
import {writeFileSync} from "node:fs";
import AppLaunchShell from "../src/AppLaunchShell";
import {APP_SESSION_VAULT_VERSION,type AppSessionCredential,type SessionVault} from "../src/appSessionVault";
import navigation from "../../skin_engine/config/miray_navigation.json";

configure({asyncUtilTimeout:10000});
afterEach(()=>{cleanup();vi.restoreAllMocks();});
it("obsolete GET is withheld until explicit reload; explicit edit saves current revision",async()=>{
  const base=process.env.PORTFOLIO_READ_SNAPSHOT_UI_PG_BASE,kind=process.env.PORTFOLIO_READ_SNAPSHOT_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PostgreSQL required; no fallback");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://portfolio-snapshot.invalid";
  const credential:AppSessionCredential={contract_version:APP_SESSION_VAULT_VERSION,session_token:"a".repeat(43),expires_at:"2099-01-01T00:00:00Z"};
  const vault={load:vi.fn(async()=>credential),save:vi.fn(async()=>{}),clear:vi.fn(async()=>{})} satisfies SessionVault;
  const calls:{method:string|undefined;path:string;body:unknown}[]=[];
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));
    if(url.origin!==synthetic||url.pathname!==navigation.portfolio_http.path)throw new Error("Only exact synthetic portfolio route allowed");
    calls.push({method:init?.method,path:url.pathname,body:init?.body?JSON.parse(String(init.body)):null});
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Unexpected fixture mapping");
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  render(<StrictMode><AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled sessionVault={vault}
    fetcher={fetcher} portfolioApiBaseUrl={synthetic} allowedPortfolioApiBaseUrls={[synthetic]}/></StrictMode>);
  await screen.findByRole("alert");
  expect(screen.getByRole("alert")).toHaveTextContent("저장된 화장품을 불러오지 못했어요");
  expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
  expect(screen.queryByText("보습 크림")).not.toBeInTheDocument();
  expect(calls.map(r=>r.method)).toEqual(["GET"]);
  const failed=await metrics();await act(async()=>{await new Promise(resolve=>setTimeout(resolve,450));});
  expect(await metrics()).toEqual(failed);expect(calls).toHaveLength(1);
  fireEvent.click(screen.getByRole("button",{name:"다시 불러오기"}));
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();expect(calls.map(r=>r.method)).toEqual(["GET","GET"]);
  const nav=()=>within(screen.getByRole("navigation",{name:"주요 화면"}));
  fireEvent.click(nav().getByRole("button",{name:"화장품"}));
  expect(screen.getByLabelText("보습 크림 최근 7일 사용 빈도")).toHaveValue(kind==="revision"?"2":"7");
  const read=await metrics();await act(async()=>{await new Promise(resolve=>setTimeout(resolve,450));});
  expect(await metrics()).toEqual(read);expect(calls).toHaveLength(2);
  fireEvent.click(nav().getByRole("button",{name:"루틴"}));
  fireEvent.change(screen.getByLabelText("보습 크림 사용 시간"),{target:{value:"pm"}});
  await screen.findByText(/계정에 저장했어요/);
  expect(calls.map(r=>r.method)).toEqual(["GET","GET","PUT"]);
  expect(calls[2].body).toMatchObject({expected_revision:2,portfolio:{periods:{am:[],pm:["catalog:cream-1"]}}});
  expect(vault.save).not.toHaveBeenCalled();expect(vault.clear).not.toHaveBeenCalled();
  writeFileSync(process.env.PORTFOLIO_READ_SNAPSHOT_UI_PG_PROOF!,JSON.stringify({case:kind,calls,
    old_projection_hidden:true,explicit_reload_only:true,no_automatic_GET_or_PUT:true,
    explicit_edit_uses_revision:2,credential_cleanup_calls:0,actual_use_record_created:false,
    synthetic_vault:true,operating_member_server_device_OS_Keychain_E2E:false},null,2)+"\n");
});
