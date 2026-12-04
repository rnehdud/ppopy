/** Real registration/portfolio adapter, synthetic catalog/bearer/isolated PG. */
import {StrictMode} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,configure,render,screen,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import MirayWorkspace from "../src/MirayWorkspace";
import {createHttpMirayPortfolioStore} from "../src/mirayPortfolio";
import type {ProductCandidate} from "../src/productCatalog";
configure({asyncUtilTimeout:10000});afterEach(cleanup);
it("registers an explicitly unused product and restores its frequency without implying actual use",async()=>{
  const base=process.env.PENDING_USE_REGISTRATION_UI_PG_BASE,kind=process.env.PENDING_USE_REGISTRATION_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh isolated PG required");const origin=new URL(base).origin,synthetic="https://pending-use.invalid",network=globalThis.fetch;
  const requests:string[]=[];
  const fetcher:typeof fetch=async(input,init)=>{const url=new URL(String(input));if(url.origin!==synthetic||url.pathname!=="/api/v1/app/portfolio")throw new Error("Exact synthetic portfolio mapping only");
    requests.push(init?.method??"GET");const r=await network(origin+url.pathname,init);if(r.redirected||r.url!==origin+url.pathname)throw new Error("Unexpected mapping");return new Response(r.body,{status:r.status,statusText:r.statusText,headers:r.headers});};
  const makeStore=()=>createHttpMirayPortfolioStore(fetcher,{baseUrl:synthetic,allowedBaseUrls:[synthetic],loadSessionToken:async()=>"p".repeat(48)});
  const candidate:ProductCandidate={id:"catalog:new-cream",brand:"합성",name:"새 크림",option:"50 mL",evidenceStatus:"automation_verified",matchSource:"catalog",sourceUrl:"https://brand.example/new-cream",provenanceHash:"b".repeat(64)};
  const analyze=vi.fn(async()=>{throw new Error("Registration must not analyze");});
  const client={searchProducts:async()=>[candidate],analyze};const user=userEvent.setup();
  const props={settings:<p>synthetic settings</p>,memberCareClient:client};const view=render(<StrictMode><MirayWorkspace {...props} portfolioStore={makeStore()}/></StrictMode>);
  await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"탐색"}));
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"새 크림");await user.click(screen.getByRole("button",{name:"검색"}));await user.click(await screen.findByRole("button",{name:/^새 크림/}));
  await user.click(screen.getByRole("button",{name:"내 화장품에 추가"}));const choice=screen.getByRole("checkbox",{name:"아직 사용하지 않는 제품이에요"});expect(choice).not.toBeChecked();
  if(kind==="not_started")await user.click(choice);expect(requests).toEqual(["GET"]);expect(analyze).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button",{name:"내 화장품에 추가"}));await screen.findByText(/계정에 저장했어요/);
  // Unanswered stays blank in the open draft. The existing portfolio contract
  // stores its unknown sentinel; reloading below reads that server value.
  expect(screen.getByLabelText("새 크림 최근 7일 사용 빈도")).toHaveValue(kind==="not_started"?"0":"");
  view.unmount();render(<StrictMode><MirayWorkspace {...props} portfolioStore={makeStore()}/></StrictMode>);await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));expect(screen.getByLabelText("새 크림 최근 7일 사용 빈도")).toHaveValue(kind==="not_started"?"0":"unknown");
  expect(screen.getByLabelText("보습 크림 최근 7일 사용 빈도")).toHaveValue("7");expect(requests).toEqual(["GET","PUT","GET"]);expect(analyze).not.toHaveBeenCalled();
  writeFileSync(process.env.PENDING_USE_REGISTRATION_UI_PG_PROOF!,JSON.stringify({case:kind,requests,explicit_not_started:kind==="not_started",frequency:kind==="not_started"?"0":"unknown",engine_calls:0,
    actual_use_confirmation_or_purchase_created:false,operating_member_server_device_E2E:false},null,2)+"\n",{flag:"wx"});
});
