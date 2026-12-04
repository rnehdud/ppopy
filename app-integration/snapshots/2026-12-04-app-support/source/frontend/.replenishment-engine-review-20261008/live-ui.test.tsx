/** Actual Q7 UI/adapters/engine; all authority and intake are synthetic. */
import {StrictMode} from "react";
import {afterEach,expect,it} from "vitest";
import {cleanup,configure,render,screen,within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {writeFileSync} from "node:fs";
import MirayWorkspace from "../src/MirayWorkspace";
import {createHttpMirayPortfolioStore} from "../src/mirayPortfolio";
import {createAccountEntryHttpReviewStore} from "../src/mirayClosedLoopEntryHttpReview";
import {createAccountEpisodeHttpReviewStore} from "../src/mirayClosedLoopEpisodeHttpReview";
import {parseLoopEntryView} from "../src/mirayClosedLoopEntry";
import policy from "../../skin_engine/config/miray_closed_loop_entry_http_review.json";
import episodePolicy from "../../skin_engine/config/miray_closed_loop_episode_http_review.json";

configure({asyncUtilTimeout:10000});
afterEach(cleanup);
it("rechecks the current two-product routine, recovers the saved six-palette result, or holds missing/obsolete state",async()=>{
  const base=process.env.REPLENISHMENT_ENGINE_UI_PG_BASE,kind=process.env.REPLENISHMENT_ENGINE_UI_PG_CASE;
  if(!base||!kind)throw new Error("Fresh disposable PG case required; no mocked entry fallback");
  const origin=new URL(base).origin,network=globalThis.fetch,synthetic="https://replenishment.invalid";
  const metrics=async()=>JSON.parse(await(await network(origin+"/__fixture/metrics")).text());
  let active=true;
  const requests:{method:string;path:string}[]=[],responses:unknown[]=[];
  const fetcher:typeof fetch=async(input,init)=>{
    const url=new URL(String(input));
    if(!active||![synthetic,origin].includes(url.origin)||!["/api/v1/app/portfolio",...Object.values(policy.routes).map(r=>r.path),...Object.values(episodePolicy.routes).map(r=>r.path)].includes(url.pathname))throw new Error("Exact synthetic local routes required");
    requests.push({method:init?.method??"GET",path:url.pathname});
    const response=await network(origin+url.pathname,init);
    if(response.redirected||response.url!==origin+url.pathname)throw new Error("Mapping target changed");
    if(url.pathname===policy.routes.submit.path)responses.push(await response.clone().json());
    return new Response(response.body,{status:response.status,statusText:response.statusText,headers:response.headers});
  };
  const props=()=>({settings:<p>synthetic settings</p>,replenishmentEnabled:true,sensitiveConsentVerified:true,historyStorageConsented:true,
    portfolioStore:createHttpMirayPortfolioStore(fetcher,{baseUrl:synthetic,allowedBaseUrls:[synthetic],loadSessionToken:async()=>active?"r".repeat(48):null}),
    closedLoopEntryReviewStore:createAccountEntryHttpReviewStore({baseUrl:base,fetcher,loadToken:async()=>active?"r".repeat(48):null,onMemberChanged:()=>{active=false;}}),
    closedLoopReviewStore:createAccountEpisodeHttpReviewStore({baseUrl:base,fetcher,loadToken:async()=>active?"r".repeat(48):null,onMemberChanged:()=>{active=false;}})});
  const user=userEvent.setup();
  const open=async()=>{
    await screen.findByText(/계정에 저장된 화장품을 불러왔어요/);
    await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
    await user.click(screen.getByRole("button",{name:"SYNTHETIC PRODUCT 재구매 전 확인"}));
    expect(screen.getByText("등록한 전체 2개 제품을 함께 점검해요.")).toBeInTheDocument();
    expect(screen.getByText("거의 다 썼어요 · 직접 기록한 상태")).toBeInTheDocument();
    const before=await metrics();await user.click(screen.getByRole("button",{name:"현재 상태로 전체 루틴 점검"}));
    return before;
  };
  const view=render(<StrictMode><MirayWorkspace {...props()}/></StrictMode>);
  const before=await open();
  if(kind==="revision_changed"){
    await screen.findByRole("alert");expect(screen.queryByRole("button",{name:"현재 상태 입력 시작"})).not.toBeInTheDocument();
    expect(screen.queryByRole("heading",{name:"6성분 케어 계획"})).not.toBeInTheDocument();
    const final=await metrics();expect(final.counts).toEqual(before.counts);expect(final.engine_calls).toBe(0);expect(final.quota_count).toBe(0);expect(final.portfolio_revision).toBe(2);
  }else{
    await user.click(await screen.findByRole("button",{name:"현재 상태 입력 시작"}));
    expect(screen.getByLabelText("피부 상태 여부")).toHaveValue("not_asked");
    await user.selectOptions(screen.getByLabelText("피부 상태 여부"),kind==="unknown_discomfort"?"unknown":kind==="user_refused"?"user_refused":"reported");
    await user.selectOptions(screen.getByLabelText("사용 후 불편감"),kind.includes("discomfort")?"reported":"none_reported");
    if(kind.includes("discomfort")){
      expect(screen.getByRole("button",{name:"다음"})).toBeDisabled();expect((await metrics()).counts).toEqual(before.counts);
      await user.click(screen.getByRole("checkbox",{name:"따가움"}));await user.click(screen.getByRole("button",{name:"다음"}));
    }
    expect(screen.queryByLabelText("지속 양상")).not.toBeInTheDocument();expect(screen.queryByLabelText("민감 경험")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(await metrics()).toEqual(before);
    await user.click(screen.getByRole("button",{name:"현재 상태 저장·루틴 점검"}));
    const complete=kind==="reported";
    if(complete){
      await screen.findByRole("heading",{name:"점검 결과를 확인했어요"});
      expect(within(screen.getByRole("heading",{name:"6성분 케어 계획"}).closest("section")!).getAllByRole("listitem")).toHaveLength(6);
      expect(within(screen.getByRole("heading",{name:"현재 제품 평가"}).closest("section")!).getAllByRole("listitem")).toHaveLength(2);
      const done=parseLoopEntryView(responses[0]);expect(done.status).toBe("completed");expect(done.context?.portfolio_revision).toBe(1);
      const saved=await metrics();expect(saved.counts).toEqual({decision:1,result:1,action:0});expect(saved.engine_calls).toBe(1);
      view.unmount();const fresh=props();render(<StrictMode><MirayWorkspace {...fresh}/></StrictMode>);await open();
      await user.click(await screen.findByRole("button",{name:"이후 실제 사용·상태 확인"}));
      await screen.findByRole("heading",{name:"실제 사용과 현재 상태 확인"});expect(await metrics()).toEqual(saved);
      expect(screen.getByLabelText("현재 실제 사용 빈도")).toHaveValue("");
      expect(screen.getByRole("button",{name:"실제 사용 내용 확인·저장"})).toBeDisabled();
      const recovered=parseLoopEntryView(await fresh.closedLoopEntryReviewStore.recover!(done.context!.entry_ref));
      expect(recovered).toEqual(done);expect(await metrics()).toEqual(saved);
      expect(screen.queryByRole("button",{name:"현재 상태 입력 시작"})).not.toBeInTheDocument();
    }else{
      await screen.findByText("현재 정보로는 조정안을 확정하지 않았어요.");
      expect(screen.queryByRole("heading",{name:"6성분 케어 계획"})).not.toBeInTheDocument();
      expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
      const held=await metrics();expect(held.counts).toEqual({decision:0,result:0,action:0});expect(held.engine_calls).toBe(kind==="reported_discomfort"?1:0);
      const deferred=parseLoopEntryView(responses[0]);expect(deferred.status).toBe("deferred");
      if(kind==="reported_discomfort")expect(deferred.reason).toBe("decision_abstained");
    }
  }
  expect(requests.filter(r=>r.method==="POST")).toHaveLength(kind==="reported"?2:kind==="revision_changed"?0:1);
  expect(requests.some(r=>r.method==="PUT")).toBe(false);
  writeFileSync(process.env.REPLENISHMENT_ENGINE_UI_PG_PROOF!,JSON.stringify({case:kind,requests,final_metrics:await metrics(),
    core_questions:2,conditional_detail:kind.includes("discomfort")?1:0,actual_use_confirmation_created:false,
    full_two_product_engine:kind==="reported",safe_engine_abstention:kind==="reported_discomfort",separate_explicit_final_confirmation:true,
    actual_membership_consent_native_store_device_E2E:false},null,2)+"\n",{flag:"wx"});
  active=false;
});
