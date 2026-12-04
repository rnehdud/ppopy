import {openOwnedManager,setRoutineUsage} from "./workspaceReviewTestActions";
import {act, render, screen, within, fireEvent, waitFor} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AppLaunchShell from "./AppLaunchShell";
import MirayExplore from "./MirayExplore";
import MirayWorkspace from "./MirayWorkspace";
import type {RoutineProductCategory} from "./routineProductGroups";
import {productPresentation} from "./productPresentation";
import {createFixtureCareApiClient} from "./careApi";
import {visibleHomeTasks} from "./mirayNavigation";
import type {MirayPortfolioStore} from "./mirayPortfolio";
import type {MiraySavedCandidatesStore} from "./miraySavedCandidates";

it("keeps unselected owned sunscreen out of the current routine and preserves saved slots and tab order", async()=>{
  const user=userEvent.setup();
  const product=(id:string,name:string)=>({id,brand:"예시",name,option:"50ml",evidence_status:"review_required" as const,match_source:"manual" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null});
  const portfolio={version:"1.2.0" as const,products:[product("new","촉촉 선크림"),product("old","기존 선크림"),product("cream","보습 크림")],periods:{am:["cream"],pm:["old","cream"]}};
  const save=vi.fn(async(next,revision)=>({revision:revision+1,portfolio:next}));
  render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:2,portfolio}),save}}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"루틴"}));
  expect(screen.getByRole("tab",{name:"아침"})).toHaveAttribute("aria-selected","true");
  expect(screen.getByRole("tabpanel")).not.toHaveTextContent("촉촉 선크림");
  expect(screen.getByRole("tabpanel")).not.toHaveTextContent("기존 선크림");
  expect(screen.queryByText("제품별 사용 시간 설정")).toBeNull();
  expect(screen.queryByLabelText("촉촉 선크림 사용 시간")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("기존 선크림 사용 시간")).not.toBeInTheDocument();
  await user.click(screen.getByRole("tab",{name:"저녁"}));
  expect(screen.getByRole("tabpanel")).toHaveTextContent("기존 선크림");
  expect(screen.getByRole("tabpanel")).not.toHaveTextContent("촉촉 선크림");
  expect(save).not.toHaveBeenCalled();
});

it.each(["user_refused","user_does_not_remember"])("retains stored %s frequency during a time edit and changes it only after a direct frequency choice", async frequency => {
  const user=userEvent.setup();
  const portfolio={version:"1.2.0" as const,products:[{id:"legacy-product",brand:"브랜드",name:"기존 크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency,depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["legacy-product"],pm:[]}};
  const save=vi.fn(async (next,expectedRevision)=>({revision:expectedRevision+1,portfolio:next}));
  render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:4,portfolio}),save}}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const navigate=(name:string)=>user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name}));
  await navigate("화장품");await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  expect(screen.getByLabelText("기존 크림 최근 7일 사용 빈도")).toHaveValue(frequency);
  expect(save).not.toHaveBeenCalled();
  await navigate("루틴");await setRoutineUsage(user,"기존 크림","both");
  await waitFor(()=>expect(save).toHaveBeenCalledOnce());
  expect(save).toHaveBeenLastCalledWith(expect.objectContaining({products:[expect.objectContaining({id:"legacy-product",frequency})],periods:{am:["legacy-product"],pm:["legacy-product"]}}),4);
  await screen.findByText("계정에 저장했어요.");
  await navigate("화장품");await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  await user.click(screen.getByRole("button",{name:"기존 크림 최근 7일 사용 빈도"}));await user.click(screen.getByRole("radio",{name:"주 3일"}));
  await waitFor(()=>expect(save).toHaveBeenCalledTimes(2));
  expect(save).toHaveBeenLastCalledWith(expect.objectContaining({products:[expect.objectContaining({id:"legacy-product",frequency:"3"})]}),5);
});

it("orders safety before check-in and commercial-context tasks, deduplicates and caps at three", () => {
  expect(visibleHomeTasks([
    {id:"d",kind:"depletion",title:"d",route:"cosmetics"},
    {id:"c",kind:"checkin",title:"c",route:"home"},
    {id:"s",kind:"safety",title:"s",route:"routine"},
    {id:"s",kind:"safety",title:"duplicate",route:"routine"},
    {id:"u",kind:"skin_change",title:"u",route:"home"},
  ]).map(t => t.id)).toEqual(["s","u","c"]);
});

it("keeps navigation behind login and fails closed without a provider adapter", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell newNavigationEnabled connectionsEnabled />);
  await user.click(screen.getByRole("button", {name:"Apple로 계속하기"}));
  expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
});

it("has five ordered tabs and preserves input when returning from the workspace", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated memberCareClient={createFixtureCareApiClient()} />);
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  expect(within(nav).getAllByRole("button").map(b => b.textContent)).toEqual(["화장품","루틴","홈","탐색","마이"]);
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await user.click(screen.getByRole("button",{name:"화장품 추가"}));
  await user.type(screen.getByLabelText("제품명 검색"),"내 크림");
  await user.click(screen.getByRole("button",{name:"내 화장품으로"}));
  fireEvent(window, new Event("skinanalysis:native-back"));
  expect(screen.getByRole("heading",{name:"오늘의 루틴"})).toBeInTheDocument();
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await user.click(screen.getByRole("button",{name:"화장품 추가"}));
  expect(screen.getByLabelText("제품명 검색")).toHaveValue("내 크림");
});

it("shows the familiar home heading while an authenticated portfolio is pending, without offering an empty routine", async () => {
  const portfolio = {version:"1.2.0" as const, products:[], periods:{am:[],pm:[]}};
  let finish!: () => void;
  const wait = new Promise<void>(resolve => {finish=resolve;});
  const store: MirayPortfolioStore = {read:async () => {await wait; return {revision:0,portfolio};},save:vi.fn()};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store}/>);
  const pending=screen.getByRole("region",{name:"내 화장품과 루틴",busy:true});
  expect(within(pending).getByRole("heading",{name:"오늘의 루틴"})).toBeVisible();
  expect(within(pending).queryByRole("button")).not.toBeInTheDocument();
  expect(within(pending).queryByText("현재 쓰는 화장품부터 추가해요")).not.toBeInTheDocument();
  await act(async()=>finish());
  expect(await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false})).toBeInTheDocument();
  expect(store.save).not.toHaveBeenCalled();
});

it("hydrates an account portfolio and saves routine changes with its revision", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  expect(await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false})).toBeInTheDocument();
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"루틴"}));
  expect(screen.getByRole("tabpanel")).toHaveTextContent("크림");
  await setRoutineUsage(user,"크림","both");
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledWith(
    expect.objectContaining({periods:{am:["p1"],pm:["p1"]}}), 4,
  );
  expect(screen.getByText("계정에 저장했어요.")).toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"루틴 점검하기"}));
  expect(screen.getByRole("heading", {name:"루틴 점검 연결을 준비 중이에요"})).toBeInTheDocument();
  expect(screen.queryByRole("heading",{name:"사용하면서 불편감이 있었나요?"})).not.toBeInTheDocument();
});

it("keeps paired public source and version evidence with a registered product", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7", depletion_status:"not_tracking" as const,
    source_url:"https://brand.example/cream", provenance_hash:"a".repeat(64),
  }], periods:{am:["p1"],pm:[]}};
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save:vi.fn()};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  const nav = await screen.findByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"화장품"}));
  await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  expect(screen.queryByRole("link",{name:"제품 출처 보기"})).not.toBeInTheDocument();
  expect(screen.queryByText(/전성분 버전 확인용/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"구매"})).not.toBeInTheDocument();
});

it("records a member-declared product availability status without estimating depletion or starting a purchase", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7", depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save};
  render(<AppLaunchShell newNavigationEnabled replenishmentEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"화장품"}));
  await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  await user.selectOptions(screen.getByLabelText("크림 사용 상태"),"running_low");
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledWith(expect.objectContaining({products:[expect.objectContaining({id:"p1",depletion_status:"running_low"})]}),4);
  await user.click(within(nav).getByRole("button",{name:"홈"}));
  await user.click(screen.getByRole("button",{name:"사용 상태를 확인하고 재구매 전 제품 정보를 다시 살펴봐요"}));
  expect(screen.getByRole("heading",{name:"내 화장품"})).toBeInTheDocument();
  await openOwnedManager(user);expect(screen.getByRole("button",{name:"크림 재구매 전 확인"})).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/구매하기|결제|주문하기/})).not.toBeInTheDocument();
});

it("keeps the product availability control unavailable while the launch policy switch is off", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7", depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save:vi.fn()};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  expect(screen.queryByLabelText("크림 사용 상태")).not.toBeInTheDocument();
  expect(screen.queryByText("제품 사용 상태 기능을 준비 중이에요.")).not.toBeInTheDocument();
});

it("lets a member record a product's recent use frequency without inferring a recommendation", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"unknown", depletion_status:"not_tracking" as const, source_url:null, provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  expect(screen.getByLabelText("크림 최근 7일 사용 빈도")).toHaveValue("unknown");
  await user.click(screen.getByRole("button",{name:"크림 최근 7일 사용 빈도"}));await user.click(screen.getByRole("radio",{name:"주 3일"}));
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledWith(expect.objectContaining({products:[expect.objectContaining({id:"p1",frequency:"3"})]}),4);
  expect(screen.queryByText("사용자가 직접 적는 참고 정보예요. 사용 권장이나 적합성 판단을 만들지 않아요.")).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/구매|결제/})).not.toBeInTheDocument();
});

it("starts member product registration and the routine flow only when composition explicitly supplies a care client", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save:vi.fn()};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated sensitiveConsentVerified portfolioStore={store} memberCareClient={createFixtureCareApiClient()} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation", {name:"주요 화면"})).getByRole("button", {name:"화장품"}));
  await openOwnedManager(user);await user.click(screen.getByRole("button",{name:"새 화장품 추가"}));
  expect(screen.getByLabelText("제품명 검색")).toBeInTheDocument();
  await user.click(screen.getByRole("button", {name:"내 화장품으로"}));
  await user.click(within(screen.getByRole("navigation", {name:"주요 화면"})).getByRole("button", {name:"루틴"}));
  await user.click(screen.getByRole("button", {name:"루틴 점검하기"}));
  expect(screen.getByRole("heading", {name:"사용하면서 불편감이 있었나요?"})).toBeInTheDocument();
});

it("does not show fixture product candidates in a member workspace without an explicit care client", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated />);
  const nav = screen.getByRole("navigation", {name:"주요 화면"});
  await user.click(within(nav).getByRole("button", {name:"화장품"}));
  await user.click(screen.getByRole("button", {name:"화장품 추가"}));
  expect(screen.getByRole("heading", {name:"제품 검색 연결을 준비 중이에요"})).toBeInTheDocument();
  expect(screen.queryByLabelText("제품명 검색")).not.toBeInTheDocument();
  await user.click(within(nav).getByRole("button", {name:"탐색"}));
  await user.type(screen.getByLabelText("제품명 또는 브랜드"), "크림");
  await user.click(screen.getByRole("button", {name:"검색"}));
  expect(screen.getByText(/확인된 검색 연결 전에는 예시 후보를 표시하지 않아요/)).toBeInTheDocument();
  expect(screen.queryByText("후보 크림")).not.toBeInTheDocument();
});

it("adds a member-confirmed catalog result directly to cosmetics and retains its public evidence", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const,products:[],periods:{am:[],pm:[]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save};
  const memberCareClient = {
    searchProducts: async () => [{
      id:"catalog:cream",brand:"브랜드",name:"확인 크림",option:"50 mL",
      evidenceStatus:"owner_verified" as const,sourceUrl:"https://brand.example/cream",provenanceHash:"a".repeat(64),
    }],
  };
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} memberCareClient={memberCareClient} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"탐색"}));
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"확인 크림");
  await user.click(screen.getByRole("button",{name:"검색"}));
  await user.click(await screen.findByRole("button",{name:/확인 크림/}));
  await user.click(screen.getByRole("button",{name:"내 화장품에 추가"}));
  expect(screen.queryByText("언제 사용하는 제품인가요?")).not.toBeInTheDocument();
  expect(screen.getByRole("region",{name:"사용 일정 편집"})).toBeVisible();
  await user.click(screen.getByRole("button",{name:"사용 일정 저장"}));
  expect(screen.getByRole("heading",{name:"내 화장품"})).toBeInTheDocument();
  expect(screen.getByRole("heading",{name:"확인 크림"})).toBeInTheDocument();
  await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  expect(screen.queryByRole("link",{name:"제품 출처 보기"})).not.toBeInTheDocument();
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledWith(expect.objectContaining({products:[expect.objectContaining({
    id:"catalog:cream",match_source:"catalog",source_url:"https://brand.example/cream",provenance_hash:"a".repeat(64),
  })]}),4);
  expect(screen.queryByRole("button",{name:/구매|결제/})).not.toBeInTheDocument();
  await user.click(within(nav).getByRole("button",{name:"루틴"}));
  await setRoutineUsage(user,"확인 크림","am");
  await user.click(screen.getByRole("button",{name:"루틴 점검하기"}));
  expect(screen.getByRole("heading",{name:"루틴 점검 연결을 준비 중이에요"})).toBeInTheDocument();
  expect(screen.queryByRole("heading",{name:"사용하면서 불편감이 있었나요?"})).not.toBeInTheDocument();
});

it("lets a member reorder each routine period and saves that explicit order", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[
    {id:"p1",brand:"브랜드",name:"첫 크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null},
    {id:"p2",brand:"브랜드",name:"둘째 크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"3",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null},
  ], periods:{am:["p1","p2"],pm:["p1","p2"]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation", {name:"주요 화면"})).getByRole("button", {name:"루틴"}));
  await user.click(screen.getByRole("tab",{name:"저녁"}));
  await user.click(screen.getByRole("button",{name:"저녁 루틴 수정"}));
  screen.getByRole("button", {name:"첫 크림 저녁 편집 순서 옮기기"}).focus();
  await user.keyboard("{ArrowDown}");
  await user.click(screen.getByRole("button",{name:"저녁 루틴 저장"}));
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledWith(expect.objectContaining({periods:{am:["p1","p2"],pm:["p2","p1"]}}), 4);
  await user.click(screen.getByRole("button",{name:"저녁 루틴 수정"}));
  expect(within(screen.getByRole("list",{name:"저녁 편집 제품 순서"})).getAllByRole("listitem")[0]).toHaveTextContent("둘째 크림");
});

it("keeps keyboard removal confirmation safe, restores cancel focus, and focuses the list after explicit deletion", async () => {
  const user=userEvent.setup();
  const product=(id:string,name:string)=>({id,brand:"브랜드",name,option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null});
  const portfolio={version:"1.2.0" as const,products:[product("p1","첫 크림"),product("p2","둘째 크림")],periods:{am:["p1","p2"],pm:["p1"]}};
  const save=vi.fn(async(next,expectedRevision)=>({revision:expectedRevision+1,portfolio:next}));
  render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:4,portfolio}),save}}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await user.click(screen.getByRole("button",{name:"첫 크림 작업 메뉴"}));
  screen.getByRole("button",{name:"첫 크림 삭제"}).focus();
  await user.keyboard("{Enter}");
  expect(screen.getByRole("button",{name:"취소"})).toHaveFocus();
  expect(save).not.toHaveBeenCalled();
  // A repeated Enter cancels rather than confirming a destructive action.
  await user.keyboard("{Enter}");
  expect(screen.getByRole("button",{name:"첫 크림 삭제"})).toHaveFocus();
  expect(screen.getAllByRole("button",{name:/크림 삭제$/})).toHaveLength(1);
  expect(save).not.toHaveBeenCalled();
  await user.keyboard("{Enter}");
  await user.click(screen.getByRole("button",{name:"삭제하기"}));
  expect(screen.getByRole("heading",{name:"내 화장품"})).toHaveFocus();
  expect(screen.queryByRole("button",{name:"첫 크림 삭제"})).not.toBeInTheDocument();
  await waitFor(()=>expect(save).toHaveBeenCalledOnce());
  expect(save).toHaveBeenLastCalledWith({version:"1.3.0",products:[{...portfolio.products[1],category:null}],periods:{am:["p2"],pm:[]},weekly_plans:{},morning_water_only:false},4);
});

it.each(["navigation","account"])("retires removal focus and actions after %s changes", async change => {
  const user=userEvent.setup();
  const portfolio={version:"1.2.0" as const,products:[{id:"same-id",brand:"브랜드",name:"기존 크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["same-id"],pm:[]}};
  const save=vi.fn(),store={read:async()=>({revision:4,portfolio}),save};
  const view=render(<MirayWorkspace settings={null} portfolioStore={store}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await user.click(screen.getByRole("button",{name:"기존 크림 작업 메뉴"}));
  await user.click(screen.getByRole("button",{name:"기존 크림 삭제"}));
  const cancel=screen.getByRole("button",{name:"취소"}),confirm=screen.getByRole("button",{name:"삭제하기"});
  if(change==="account"){
    const replacement={...portfolio,products:[{...portfolio.products[0],name:"새 계정 크림"}]};
    view.rerender(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:8,portfolio:replacement}),save}}/>);
    await screen.findByRole("heading",{name:"새 계정 크림"});
  }else await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"홈"}));
  const home=within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"홈"});
  home.focus();
  fireEvent.click(cancel);fireEvent.click(confirm);
  await act(async()=>{await Promise.resolve();});
  expect(home).toHaveFocus();
  expect(screen.queryByRole("button",{name:"취소"})).not.toBeInTheDocument();
  expect(save).not.toHaveBeenCalled();
  if(change==="account")expect(screen.queryByRole("button",{name:"새 계정 크림 삭제"})).toBeNull();
});

it("confirms product removal and saves the cleared routine to the member portfolio", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const nav = screen.getByRole("navigation", {name:"주요 화면"});
  await user.click(within(nav).getByRole("button", {name:"화장품"}));
  await user.click(screen.getByRole("button", {name:"크림 작업 메뉴"}));
  await user.click(screen.getByRole("button", {name:"크림 삭제"}));
  expect(screen.getByText("이 제품을 내 화장품에서 삭제할까요?")).toBeInTheDocument();
  await user.click(screen.getByRole("button", {name:"삭제하기"}));
  expect(screen.getByText("아직 등록된 화장품이 없어요. 현재 쓰는 제품부터 추가해보세요.")).toBeInTheDocument();
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledWith({version:"1.3.0",products:[],periods:{am:[],pm:[]},weekly_plans:{},morning_water_only:false}, 4);
  expect(screen.getByText("계정에 저장했어요.")).toBeInTheDocument();
});

it("keeps an unsaved routine visible and lets the member retry after a save failure", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const save = vi.fn()
    .mockRejectedValueOnce(new Error("offline"))
    .mockImplementationOnce(async(next)=>({revision:2,portfolio:next}));
  const store: MirayPortfolioStore = {read:async () => ({revision:1,portfolio}),save};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"루틴"}));
  await setRoutineUsage(user,"크림","pm");
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(await screen.findByRole("alert")).toHaveTextContent("저장 결과를 확인하지 못했어요");
  expect(screen.getByRole("tabpanel")).toHaveTextContent("크림");
  await user.click(screen.getByRole("button",{name:"다시 저장"}));
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(save).toHaveBeenCalledTimes(2);
  expect(await screen.findByText("계정에 저장했어요.")).toBeInTheDocument();
});

it("stops automatic retries after a revision conflict and asks before replacing current edits", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const latest = {...portfolio,periods:{am:[],pm:["p1"]}};
  const read = vi.fn()
    .mockResolvedValueOnce({revision:1,portfolio})
    .mockResolvedValueOnce({revision:2,portfolio:latest});
  const save = vi.fn().mockRejectedValueOnce(new Error("다른 기기에서 변경된 내용이 있어 다시 불러와야 해요."));
  const store: MirayPortfolioStore = {read,save};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"루틴"}));
  await setRoutineUsage(user,"크림","pm");
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve, 500));});
  expect(await screen.findByRole("alert")).toHaveTextContent("다른 기기에서 저장된 내용이 있어");
  expect(screen.getByRole("tabpanel")).toHaveTextContent("크림");
  expect(screen.queryByRole("button",{name:"다시 저장"})).not.toBeInTheDocument();
  expect(save).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button",{name:"계정 최신 내용 확인"}));
  expect(screen.getByText("현재 변경을 버리고 계정의 최신 내용을 불러올까요?")).toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"최신 내용 불러오기"}));
  await act(async () => {await Promise.resolve();});
  expect(read).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("tabpanel")).toHaveTextContent("크림");
});

it("does not open an empty editable portfolio after a load failure and supports retry", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const,products:[],periods:{am:[],pm:[]}};
  const read = vi.fn()
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({revision:2,portfolio});
  const store: MirayPortfolioStore = {read,save:vi.fn()};
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("불러오지 못했어요");
  expect(screen.queryByRole("navigation",{name:"주요 화면"})).not.toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"다시 불러오기"}));
  expect(await screen.findByRole("navigation",{name:"주요 화면"})).toBeInTheDocument();
  expect(read).toHaveBeenCalledTimes(2);
});

it("saves an explore candidate without asserting fit, purchase or registration", async () => {
  const user = userEvent.setup();
  const search = vi.fn(async () => [{id:"web1",title:"후보 크림",detail:"공식 출처",source:"web" as const,evidenceStatus:"review_required" as const,sourceUrl:"https://brand.example/cream",provenanceHash:"a".repeat(64)}]);
  const save = vi.fn(async (candidates, expectedRevision) => ({revision:expectedRevision + 1,candidates}));
  const store: MiraySavedCandidatesStore = {read:async () => ({revision:3,candidates:{version:"1.0.0",candidates:[]}}),save};
  render(<MirayExplore search={search} savedCandidateStore={store} />);
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"크림");
  await user.click(screen.getByRole("button",{name:"검색"}));
  await user.click(await screen.findByRole("button",{name:/후보 크림/}));
  expect(screen.queryByRole("link",{name:"제품 출처 보기"})).not.toBeInTheDocument();
  expect(screen.queryByText(/aaaaaaaaaaaa/)).not.toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"관심 제품 저장"}));
  expect(screen.getByRole("button",{name:"저장됨"})).toBeDisabled();
  expect(save).toHaveBeenCalledWith({version:"1.0.0",candidates:[expect.objectContaining({id:"web1",source:"web",evidence_status:"review_required",source_url:"https://brand.example/cream",provenance_hash:"a".repeat(64)})]},3);
  expect(screen.queryByRole("button",{name:"구매"})).not.toBeInTheDocument();
});

it("opens the member's existing routine from a candidate without presenting a fit judgment", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const, products:[{
    id:"p1", brand:"브랜드", name:"현재 크림", option:"50 mL",
    evidence_status:"owner_verified" as const, match_source:"catalog" as const, frequency:"7", depletion_status:"not_tracking" as const, source_url:null, provenance_hash:null,
  }], periods:{am:["p1"],pm:[]}};
  const store: MirayPortfolioStore = {read:async () => ({revision:4,portfolio}),save:vi.fn()};
  const memberCareClient = {
    searchProducts: async () => [{
      id:"catalog:candidate",brand:"브랜드",name:"새 후보",option:"30 mL",evidenceStatus:"owner_verified" as const,
      sourceUrl:"https://brand.example/candidate",provenanceHash:"a".repeat(64),
    }],
    analyze: async () => { throw new Error("not used"); },
  };
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={store} memberCareClient={memberCareClient} />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  const nav = screen.getByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"탐색"}));
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"새 후보");
  await user.click(screen.getByRole("button",{name:"검색"}));
  await user.click(await screen.findByRole("button",{name:/새 후보/}));
  expect(screen.getByText("전성분 정보를 아직 확인하지 못했어요.")).toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"현재 루틴 보기"}));
  expect(screen.getByRole("heading",{name:"내 루틴"})).toBeInTheDocument();
  expect(screen.getByRole("tabpanel")).toHaveTextContent("현재 크림");
  expect(screen.queryByText(/적합성 분석은 아직 연결 전/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/구매|결제/})).not.toBeInTheDocument();
});

it("compares two saved candidates by their retained product and source evidence without inferring fit", async () => {
  const user = userEvent.setup();
  const store: MiraySavedCandidatesStore = {
    read: async () => ({revision:3,candidates:{version:"1.0.0",candidates:[
      {id:"catalog:serum",title:"후보 세럼",detail:"브랜드 A · 30 mL",source:"catalog",evidence_status:"owner_verified",source_url:"https://brand-a.example/serum",provenance_hash:"a".repeat(64)},
      {id:"web:cream",title:"후보 크림",detail:"brand-b.example · 50 mL",source:"web",evidence_status:"review_required",source_url:"https://brand-b.example/cream",provenance_hash:"b".repeat(64)},
    ]}}),
    save: vi.fn(),
  };
  render(<MirayExplore savedCandidateStore={store} />);
  await screen.findByText("후보 세럼");
  await user.click(screen.getByRole("button",{name:"후보 세럼 비교에 추가"}));
  await user.click(screen.getByRole("button",{name:"후보 크림 비교에 추가"}));
  const comparison = screen.getByRole("region",{name:"후보 비교"});
  expect(within(comparison).getByRole("heading",{name:"관심 제품 비교"})).toBeInTheDocument();
  expect(within(comparison).getByText("브랜드 A · 30 mL")).toBeInTheDocument();
  expect(within(comparison).queryByText("brand-b.example · 50 mL")).not.toBeInTheDocument();
  expect(within(comparison).queryAllByRole("link",{name:"제품 출처 보기"})).toHaveLength(0);
  expect(within(comparison).getByText(/비교한 제품명과 용량을 확인하고/)).toBeInTheDocument();
  expect(within(comparison).queryByRole("button",{name:/등록|구매|추천/})).not.toBeInTheDocument();
});

it("does not expose or save a candidate whose provenance URL contains a tracking query", async () => {
  const user = userEvent.setup();
  const search = vi.fn(async () => [{id:"catalog1",title:"후보 크림",detail:"브랜드 · 50 mL",source:"catalog" as const,evidenceStatus:"owner_verified" as const,sourceUrl:"https://brand.example/cream?utm_source=ad",provenanceHash:"a".repeat(64)}]);
  const save = vi.fn(async (candidates, expectedRevision) => ({revision:expectedRevision + 1,candidates}));
  const store: MiraySavedCandidatesStore = {read:async () => ({revision:3,candidates:{version:"1.0.0",candidates:[]}}),save};
  render(<MirayExplore search={search} savedCandidateStore={store} />);
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"크림");
  await user.click(screen.getByRole("button",{name:"검색"}));
  await user.click(await screen.findByRole("button",{name:/후보 크림/}));
  expect(screen.queryByRole("link",{name:"제품 출처 보기"})).not.toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"관심 제품 저장"}));
  expect(await screen.findByText(/제품 정보를 확인하지 못해 저장하지 않았어요/)).toBeInTheDocument();
  expect(save).not.toHaveBeenCalled();
});

it("does not present an unsaved session candidate as an account record", async () => {
  const user = userEvent.setup();
  const search = vi.fn(async () => [{id:"catalog1",title:"후보 크림",detail:"브랜드 · 50 mL",source:"catalog" as const,evidenceStatus:"owner_verified" as const}]);
  render(<MirayExplore search={search} />);
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"크림");
  await user.click(screen.getByRole("button",{name:"검색"}));
  await user.click(await screen.findByRole("button",{name:/후보 크림/}));
  expect(screen.getByRole("button",{name:"관심 제품 저장 연결 필요"})).toBeDisabled();
  expect(screen.getByText(/임시로 저장하지 않아요/)).toBeInTheDocument();
});

it("keeps search errors recoverable", async () => {
  const user = userEvent.setup();
  render(<MirayExplore search={async () => {throw new Error("offline");}} />);
  await user.type(screen.getByLabelText("제품명 또는 브랜드"),"크림");
  await user.click(screen.getByRole("button",{name:"검색"}));
  expect(await screen.findByText(/검색을 완료하지 못했어요/)).toBeInTheDocument();
  expect(screen.getByRole("button",{name:"검색"})).toBeEnabled();
});

it("opens the prepared skin-state baseline only after separate sensitive consent", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const,products:[{id:"p1",brand:"브랜드",name:"크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["p1"],pm:[]}};
  const store: MirayPortfolioStore = {read:async()=>({revision:1,portfolio}),save:vi.fn()};
  const {unmount}=render(<MirayWorkspace settings={<div>설정 화면</div>} portfolioStore={store} skinStateEnabled sensitiveConsentVerified={false}/>);
  const nav=await screen.findByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"루틴"}));
  await user.click(screen.getByRole("button",{name:"민감정보 동의 후 상태 확인"}));
  expect(screen.getByText("설정 화면")).toBeInTheDocument();
  unmount();

  render(<MirayWorkspace settings={<div>설정 화면</div>} portfolioStore={store} memberCareClient={createFixtureCareApiClient()} skinStateEnabled sensitiveConsentVerified/>);
  const allowedNav=await screen.findByRole("navigation",{name:"주요 화면"});
  await user.click(within(allowedNav).getByRole("button",{name:"루틴"}));
  await user.click(screen.getByRole("button",{name:"루틴 점검하기"}));
  expect(screen.getByRole("heading",{name:"지금 느끼는 상태를 알려 주세요"})).toBeInTheDocument();
  expect(screen.getByText(/계정 이력에 저장하지 않습니다/)).toBeInTheDocument();
});

it("prioritizes trusted server home tasks without deriving them from client state", async () => {
  render(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified homeTasks={[
    {id:"check",kind:"checkin",title:"정기 점검",route:"home"},
    {id:"safe",kind:"safety",title:"불편 반응 확인",route:"routine"},
  ]}/>);
  const tasks=screen.getAllByRole("button").filter(button=>button.classList.contains("miray-task"));
  expect(tasks.slice(0,2).map(button=>button.textContent)).toEqual(["불편 반응 확인 →","정기 점검 →"]);
});

it("opens a trusted check-in task as a distinct state flow and returns to home after its stored result", async () => {
  const user=userEvent.setup(); const save=vi.fn(async()=>{});
  render(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified historyStorageConsented skinStateStore={{save}} homeTasks={[
    {id:"check",kind:"checkin",title:"정기 상태 확인",route:"home"},
  ]}/>);
  await user.click(screen.getByRole("button",{name:/정기 상태 확인/}));
  expect(screen.getByRole("heading",{name:"최근 상태를 확인해요"})).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(save).toHaveBeenCalledWith(expect.objectContaining({kind:"checkin"}),expect.objectContaining({signal:expect.any(AbortSignal)}));
  expect(await screen.findByRole("heading",{name:"오늘의 루틴"})).toBeInTheDocument();
  expect(screen.getByText("정기 상태 확인을 계정 이력에 저장했어요.")).toBeInTheDocument();
});

it("uses the same non-comparative check-in flow for a trusted skin-change follow-up", async () => {
  const user=userEvent.setup(); const save=vi.fn(async()=>{});
  render(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified historyStorageConsented skinStateStore={{save}} homeTasks={[
    {id:"change",kind:"skin_change",title:"최근 달라졌다고 답한 상태를 다시 확인해요",route:"home"},
  ]}/>);
  await user.click(screen.getByRole("button",{name:/최근 달라졌다고 답한 상태/}));
  expect(screen.getByRole("heading",{name:"최근 상태를 확인해요"})).toBeInTheDocument();
  expect(screen.getByText(/이전 기록과의 비교를 하지 않고/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"unknown");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(save).toHaveBeenCalledWith(expect.objectContaining({kind:"checkin",concern_presence:"unknown"}),expect.objectContaining({signal:expect.any(AbortSignal)}));
});

it("closes sensitive input and ignores a pending save when sensitive consent is withdrawn", async () => {
  const user=userEvent.setup();
  let resolveSave!: () => void;
  const save=vi.fn(() => new Promise<void>(resolve => {resolveSave=resolve;}));
  const store={save};
  const homeTasks=[{id:"check",kind:"checkin" as const,title:"정기 상태 확인",route:"home" as const}];
  const {rerender}=render(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified historyStorageConsented skinStateStore={store} homeTasks={homeTasks}/>);
  await user.click(screen.getByRole("button",{name:/정기 상태 확인/}));
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  rerender(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified={false} historyStorageConsented skinStateStore={store} homeTasks={homeTasks}/>);
  expect(screen.queryByRole("heading",{name:"최근 상태를 확인해요"})).not.toBeInTheDocument();
  await act(async () => {resolveSave();});
  expect(screen.queryByText("정기 상태 확인을 계정 이력에 저장했어요.")).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/정기 상태 확인/})).not.toBeInTheDocument();
  expect(save).toHaveBeenCalledTimes(1);
});

it("requires sensitive consent for routine analysis even when the new state flow is disabled", async () => {
  const user=userEvent.setup();
  const portfolio={version:"1.2.0" as const,products:[{
    id:"p1",brand:"브랜드",name:"크림",option:"50 mL",evidence_status:"owner_verified" as const,
    match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }],periods:{am:["p1"],pm:[]}};
  const store: MirayPortfolioStore={read:async()=>({revision:1,portfolio}),save:vi.fn()};
  const client=createFixtureCareApiClient(); const analyze=vi.spyOn(client,"analyze");
  render(<MirayWorkspace settings={<div>설정 화면</div>} portfolioStore={store} memberCareClient={client} skinStateEnabled={false}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"루틴"}));
  await user.click(screen.getByRole("button",{name:"민감정보 동의 후 상태 확인"}));
  expect(screen.getByText("설정 화면")).toBeInTheDocument();
  expect(screen.queryByRole("heading",{name:"사용하면서 불편감이 있었나요?"})).not.toBeInTheDocument();
  expect(analyze).not.toHaveBeenCalled();
});

it("shows catalog then internet progress once and keeps a search pending until candidates are ready", async () => {
  const user = userEvent.setup();
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const search = vi.fn(async (_query: string, onStage?: (stage: "catalog" | "web") => void) => {
    onStage?.("catalog");
    onStage?.("web");
    await gate;
    return [{id:"web1",title:"후보 크림",detail:"공식 출처",source:"web" as const,evidenceStatus:"review_required" as const,sourceUrl:"https://brand.example/cream",provenanceHash:"a".repeat(64)}];
  });
  render(<MirayExplore search={search} />);
  await user.type(screen.getByLabelText("제품명 또는 브랜드"), "크림");
  await user.click(screen.getByRole("button", {name:"검색"}));
  expect(screen.getByText("새 제품을 찾고 있어요.")).toBeInTheDocument();
  expect(screen.getByRole("button", {name:"찾는 중…"})).toBeDisabled();
  expect(search).toHaveBeenCalledTimes(1);
  release();
  expect(await screen.findByRole("button", {name:/후보 크림/})).toBeInTheDocument();
  expect(screen.getByText("제품 1개를 찾았어요. 제품명과 용량을 확인해 주세요.")).toBeInTheDocument();
  expect(screen.getByRole("button", {name:"검색"})).toBeEnabled();
});

it("stops waiting locally and ignores a late product-search result", async () => {
  const user = userEvent.setup();
  let release!: () => void;
  let completed = false;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const search = vi.fn(async (_query: string, onStage?: (stage: "catalog" | "web") => void) => {
    onStage?.("catalog");
    await gate;
    onStage?.("web");
    completed = true;
    return [{id:"late",title:"늦게 도착한 후보",detail:"공식 출처",source:"web" as const,evidenceStatus:"review_required" as const,sourceUrl:"https://brand.example/late",provenanceHash:"b".repeat(64)}];
  });
  render(<MirayExplore search={search} />);
  await user.type(screen.getByLabelText("제품명 또는 브랜드"), "크림");
  await user.click(screen.getByRole("button", {name:"검색"}));
  expect(screen.getByRole("button", {name:"검색 그만두기"})).toBeInTheDocument();
  await user.click(screen.getByRole("button", {name:"검색 그만두기"}));
  expect(screen.getByText("이번 검색 화면을 멈췄어요. 새 제품명으로 다시 검색할 수 있어요.")).toBeInTheDocument();
  expect(screen.getByRole("button", {name:"검색"})).toBeEnabled();
  release();
  await waitFor(() => expect(completed).toBe(true));
  expect(screen.queryByRole("button", {name:/늦게 도착한 후보/})).not.toBeInTheDocument();
  expect(screen.queryByText("새 제품을 찾고 있어요.")).not.toBeInTheDocument();
});

it("shows a promotional SKU as its base product throughout the routine without rewriting saved identity", async () => {
  const user = userEvent.setup();
  const name = "토리든 다이브인 저분자 히알루론산 세럼 50ml 기획 (+ 멀티 패드 10 매 )";
  const clean = "토리든 다이브인 저분자 히알루론산 세럼 50ml";
  const portfolio = {version:"1.2.0" as const,products:[{id:"promo1",brand:"토리든",name,option:"50ml",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["promo1"],pm:[]}};
  const save = vi.fn(async (next, expectedRevision) => ({revision:expectedRevision + 1,portfolio:next}));
  render(<MirayWorkspace settings={null} portfolioStore={{read:async () => ({revision:2,portfolio}),save}}/>);
  await screen.findByRole("navigation",{name:"주요 화면"});
  await user.click(screen.getByRole("button",{name:"화장품"}));
  expect(screen.getByRole("heading",{name:clean})).toBeInTheDocument();
  expect(screen.queryByText("판매 상품명 보기")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"루틴"}));
  await setRoutineUsage(user,clean,"both");
  await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({products:[expect.objectContaining({id:"promo1",name})],periods:{am:["promo1"],pm:["promo1"]}}),2));
  await user.click(screen.getByRole("tab",{name:"저녁"}));
  expect(screen.getByRole("region",{name:"저녁 일정 미설정"})).toHaveTextContent(clean);
  expect(screen.queryByRole("button",{name:/순서 옮기기/})).not.toBeInTheDocument();
});

it("resets the native root scroll on navigation and uses one return button inside the editor", async () => {
  const user = userEvent.setup();
  const root = document.createElement("div"); root.id = "root"; document.body.appendChild(root);
  const view = render(<MirayWorkspace settings={null} memberCareClient={createFixtureCareApiClient()}/>,{container:root});
  try {
    root.scrollTop = 300;
    await user.click(screen.getByRole("button",{name:"화장품"}));
    expect(root.scrollTop).toBe(0);
    await user.click(screen.getByRole("button",{name:"화장품 추가"}));
    expect(screen.getAllByRole("button",{name:"내 화장품으로"})).toHaveLength(1);
    expect(root.querySelector(".miray-flow-return")).toBeNull();
    root.scrollTop = 450;
    await user.click(screen.getByRole("button",{name:"내 화장품으로"}));
    expect(root.scrollTop).toBe(0);
  } finally {view.unmount();root.remove();}
});

it("preserves a legacy frequency answer when another routine field changes", async () => {
  const user = userEvent.setup();
  const portfolio = {version:"1.2.0" as const,products:[{
    id:"p1",brand:"브랜드",name:"크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,
    frequency:"user_refused",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }],periods:{am:["p1"],pm:[]}};
  const save = vi.fn(async (next,expectedRevision) => ({revision:expectedRevision+1,portfolio:next}));
  render(<AppLaunchShell newNavigationEnabled initialAuthenticated portfolioStore={{read:async()=>({revision:1,portfolio}),save}}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"화장품"}));
  await openOwnedManager(user);await user.click(screen.getByLabelText("사용 정보 보기"));
  expect(screen.getByLabelText("크림 최근 7일 사용 빈도")).toHaveValue("user_refused");
  expect(screen.getByRole("button",{name:"크림 최근 7일 사용 빈도"})).toHaveTextContent("답변하지 않았어요");
  expect(save).not.toHaveBeenCalled();
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"루틴"}));
  await setRoutineUsage(user,"크림","both");
  await act(async () => {await new Promise(resolve => window.setTimeout(resolve,500));});
  expect(save).toHaveBeenCalledWith(expect.objectContaining({products:[expect.objectContaining({frequency:"user_refused"})],periods:{am:["p1"],pm:["p1"]}}),1);
});


it("shows the server safety task after a stored check-in and hides it immediately on withdrawal", async () => {
  const user=userEvent.setup();
  const safety={id:"reported-discomfort",kind:"safety",title:"불편 반응이 있어 사용 중단 여부와 다음 행동을 확인해요",route:"routine" as const};
  const store={save:vi.fn(async()=>({homeTasks:[safety]}))};
  const homeTasks=[{id:"check",kind:"checkin",title:"정기 상태 확인",route:"home" as const}];
  const {rerender}=render(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified historyStorageConsented skinStateStore={store} homeTasks={homeTasks}/>);
  await user.click(screen.getByRole("button",{name:/정기 상태 확인/}));
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"reported");
  await user.click(screen.getByLabelText("따가움"));
  await user.click(screen.getByRole("button",{name:"다음"}));
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  const task=await screen.findByRole("button",{name:/불편 반응이 있어/});
  expect(screen.getAllByRole("button").filter(b=>b.classList.contains("miray-task"))[0]).toBe(task);
  // Existing navigation action remains user-triggered; no automatic engine judgment.
  await user.click(task);
  expect(screen.getByRole("heading",{name:"내 루틴"})).toBeInTheDocument();
  rerender(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified={false} historyStorageConsented skinStateStore={store} homeTasks={[...homeTasks,safety]}/>);
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"홈"}));
  expect(screen.queryByRole("button",{name:/불편 반응이 있어/})).not.toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/정기 상태 확인/})).not.toBeInTheDocument();
});

it("does not manufacture a safety task from an unsaved check-in answer",async()=>{
  const user=userEvent.setup();
  render(<MirayWorkspace settings={<div>설정</div>} skinStateEnabled sensitiveConsentVerified homeTasks={[{id:"check",kind:"checkin",title:"정기 확인",route:"home"}]}/>);
  await user.click(screen.getByRole("button",{name:/정기 확인/}));
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"reported");
  await user.click(screen.getByLabelText("따가움"));
  await user.click(screen.getByRole("button",{name:"다음"}));
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(screen.queryByRole("button",{name:/불편 반응이 있어/})).not.toBeInTheDocument();
});

it("completes baseline state independently of an analyzer and never claims unconsented account storage", async () => {
  const user=userEvent.setup();
  const save=vi.fn();
  const portfolio={version:"1.2.0" as const,products:[{id:"p1",brand:"brand",name:"cream",option:"50mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["p1"],pm:[]}};
  render(<MirayWorkspace settings={<div>settings</div>} portfolioStore={{read:async()=>({revision:1,portfolio}),save:vi.fn()}} skinStateEnabled sensitiveConsentVerified skinStateStore={{save}}/>);
  const nav=await screen.findByRole("navigation",{name:"주요 화면"});
  await user.click(within(nav).getByRole("button",{name:"루틴"}));
  await user.click(screen.getByRole("button",{name:"루틴 점검하기"}));
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"unknown");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(screen.getByRole("heading",{name:"오늘의 루틴"})).toBeInTheDocument();
  expect(screen.getByText("현재 상태 확인을 마쳤어요. 이 답변은 계정 이력에 저장하지 않았어요.")).toBeInTheDocument();
  expect(save).not.toHaveBeenCalled();
  expect(screen.queryByRole("heading",{name:"루틴 점검 연결을 준비 중이에요"})).not.toBeInTheDocument();
});

it("preserves saved order across categories and edits membership without changing identities", async () => {
  const user=userEvent.setup();
  const {default:catalog}=await import("../../skin_engine/config/routine_display_catalog.json");
  const records=["PKG-20260815-010","토리든-258297","PKG-20260815-002"].map(id=>{const p=catalog.products.find(p=>p.id===id)!;return {...p,category:p.category as RoutineProductCategory};});
  const [wash,serum,cream]=records;
  const products=records.map(p=>({...p,evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}));
  const portfolio={version:"1.3.0" as const,products,periods:{am:[],pm:[serum.id,wash.id,cream.id]},morning_water_only:false,weekly_plans:Object.fromEntries(products.map(p=>[p.id,{mode:"daily" as const,am:[],pm:[1,2,3,4,5,6,7]}]))};
  const save=vi.fn(async (next,revision)=>({revision:revision+1,portfolio:next}));
  render(<MirayWorkspace settings={null} portfolioStore={{read:async()=>({revision:4,portfolio}),save}}/>);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(within(screen.getByRole("navigation",{name:"주요 화면"})).getByRole("button",{name:"루틴"}));
  await user.click(screen.getByRole("tab",{name:"저녁"}));
  const rows=within(screen.getByRole("tabpanel")).getAllByRole("listitem");
  expect(rows.map(r=>r.textContent)).toEqual([serum,wash,cream].map(p=>expect.stringContaining(productPresentation({...p,evidenceStatus:"owner_verified"}).name)));
  await user.click(screen.getByRole("button",{name:"저녁 루틴 수정"}));
  await user.click(screen.getByRole("checkbox",{name:productPresentation({...serum,evidenceStatus:"owner_verified"}).name}));
  await user.click(screen.getByRole("button",{name:"저녁 루틴 저장"}));
  await waitFor(()=>expect(save).toHaveBeenCalledWith(expect.objectContaining({products,periods:{am:[],pm:[wash.id,cream.id]}}),4));
});
