import { act,fireEvent,render, screen,within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import AppLaunchShell from "./AppLaunchShell";
import {createFixtureCareApiClient} from "./careApi";
import type {AppSessionCredential, SessionVault} from "./appSessionVault";
import freemium from "../../skin_engine/config/app_freemium.json";
import type {MirayQuotaStatus} from "./mirayQuotaStatus";
import historyConfig from "../../skin_engine/config/app_history_consent.json";

function memoryVault(initial: AppSessionCredential | null = null) {
  let value = initial;
  const vault: SessionVault = {
    async load() { return value; },
    async save(next) { value = next; },
    async clear() { value = null; },
  };
  vault.clearIfCurrent=async expected=>{if(value&&value.session_token!==expected)return false;await vault.clear();return true;};
  return {vault, read: () => value};
}

const quotaDisplay=():MirayQuotaStatus=>({policy_version:freemium.version,plan:"free",features:[
  {feature:"ai_product_lookup",limit:freemium.plans.free.ai_product_lookup,used:1,pending:1,remaining:freemium.plans.free.ai_product_lookup-1,period_ends_at:"2026-09-30T15:00:00Z"},
  {feature:"routine_review",limit:freemium.plans.free.routine_review,used:0,pending:0,remaining:freemium.plans.free.routine_review,period_ends_at:"2026-09-30T15:00:00Z"},
]});

it.each([undefined,false])("basic release keeps quota reads and disables paid reads/bootstrap with subscription scope %s",async(subscriptionEnabled)=>{
  const user=userEvent.setup();
  const credential:AppSessionCredential={contract_version:"1.0.0-app-draft",session_token:"t".repeat(43),expires_at:"2027-01-01T00:00:00Z"};
  const fetcher=vi.fn(async(_input:RequestInfo|URL)=>new Response(JSON.stringify(quotaDisplay())));
  const read=vi.fn(async()=>({serverVerified:true,state:"ACTIVE" as const}));
  const factory=vi.fn(()=>{throw new Error("Must not bootstrap paid review");});
  render(<AppLaunchShell initialAuthenticated subscriptionEnabled={subscriptionEnabled} sessionVault={memoryVault(credential).vault}
    subscriptionStatusStore={{read}} storeKitSessionReviewFactory={factory}
    subscriptionStatusApiBaseUrl="https://api.miraylab.com" allowedSubscriptionStatusApiBaseUrls={["https://api.miraylab.com"]}
    quotaStatusApiBaseUrl="https://api.miraylab.com" allowedQuotaStatusApiBaseUrls={["https://api.miraylab.com"]} fetcher={fetcher}/>);
  await user.click(screen.getByRole("button",{name:"설정"}));
  expect(await screen.findByText(`${freemium.plans.free.ai_product_lookup}회 중 ${freemium.plans.free.ai_product_lookup-1}회 남았어요`)).toBeInTheDocument();
  expect(read).not.toHaveBeenCalled();expect(factory).not.toHaveBeenCalled();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(String(fetcher.mock.calls[0]?.[0])).toContain("/quota-status");
  expect(screen.queryByText(/구독 상태|구독 이용|구매|복원/)).not.toBeInTheDocument();
  expect(screen.getByRole("button",{name:"로그아웃"})).toBeEnabled();
});

it("composes optional quota settings from the member vault and exact HTTP origin",async()=>{
  const user=userEvent.setup();
  const credential:AppSessionCredential={contract_version:"1.0.0-app-draft",session_token:"t".repeat(43),expires_at:"2027-01-01T00:00:00Z"};
  const fetcher=vi.fn(async()=>new Response(JSON.stringify(quotaDisplay())));
  render(<AppLaunchShell initialAuthenticated sessionVault={memoryVault(credential).vault}
    quotaStatusApiBaseUrl="https://api.miraylab.com" allowedQuotaStatusApiBaseUrls={["https://api.miraylab.com"]} fetcher={fetcher}/>);
  await user.click(screen.getByRole("button",{name:"설정"}));
  expect(await screen.findByText(`${freemium.plans.free.ai_product_lookup}회 중 ${freemium.plans.free.ai_product_lookup-1}회 남았어요`)).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith("https://api.miraylab.com/api/v1/app/quota-status",expect.objectContaining({headers:{Authorization:`Bearer ${credential.session_token}`}}));
});

it("closes the old member screen after a late injected quota result and preserves replacement credentials",async()=>{
  const user=userEvent.setup();
  const credential:AppSessionCredential={contract_version:"1.0.0-app-draft",session_token:"t".repeat(43),expires_at:"2027-01-01T00:00:00Z"};
  const memory=memoryVault(credential);let finish!:(v:MirayQuotaStatus)=>void;
  const read=vi.fn(()=>new Promise<MirayQuotaStatus>(done=>{finish=done;}));
  render(<AppLaunchShell initialAuthenticated sessionVault={memory.vault} quotaStatusStore={{read}}/>);
  await user.click(screen.getByRole("button",{name:"설정"}));
  await vi.waitFor(()=>expect(read).toHaveBeenCalledOnce());
  await memory.vault.save({...credential,session_token:"n".repeat(43)});
  await act(async()=>finish(quotaDisplay()));
  expect(await screen.findByRole("heading",{name:"로그인 상태를 다시 확인해 주세요"})).toBeInTheDocument();
  expect(screen.queryByText(`${freemium.plans.free.ai_product_lookup}회 중 ${freemium.plans.free.ai_product_lookup-1}회 남았어요`)).not.toBeInTheDocument();
  expect(memory.read()?.session_token).toBe("n".repeat(43));
});

it("requires authentication and exposes no public route into the member routine", () => {
  render(<AppLaunchShell />);
  expect(screen.getByRole("heading", {name:"내 루틴을 이어서 관리해요"})).toBeInTheDocument();
  expect(screen.queryByRole("heading", {name:"내가 쓰는 제품부터 차근히 정리해요"})).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {name:/가입 없이|둘러보기/})).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {name:/TEST 세션/})).not.toBeInTheDocument();
});

it("does not invoke a provider while published full-text notices are unavailable", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell connectionsEnabled />);
  await user.click(screen.getByRole("button", {name:"Apple로 계속하기"}));
  expect(screen.getByRole("button", {name:"Apple로 계속하기"})).toBeDisabled();
  expect(screen.queryByRole("heading", {name:"내가 쓰는 제품부터 차근히 정리해요"})).not.toBeInTheDocument();
});

it("does not request an email code while published full-text notices are unavailable", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell connectionsEnabled />);
  await user.click(screen.getByText("다른 방법으로 시작하기"));
  expect(screen.getByLabelText("이메일로 인증 코드 받기")).toBeDisabled();
  expect(screen.getByRole("button", {name:"계속하기"})).toBeDisabled();
  expect(screen.queryByText(/인증 코드를 보냈어요/)).not.toBeInTheDocument();
});

it("does not enter the routine with an unverified session or unpublished notices", async () => {
  const user = userEvent.setup();
  const memory = memoryVault();
  render(<AppLaunchShell connectionsEnabled sessionVault={memory.vault}
    sessionVerifier={{verify:async () => { throw new Error("inactive"); }}} />);
  await screen.findByRole("heading", {name:"내 루틴을 이어서 관리해요"});
  await user.click(screen.getByRole("button", {name:"Apple로 계속하기"}));
  expect(screen.getByRole("button", {name:"Apple로 계속하기"})).toBeDisabled();
  expect(memory.read()).toBeNull();
});

it("does not open an account-enabled workspace with session-only routine storage", () => {
  render(<AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled />);
  expect(screen.getByRole("heading", {name:"계정 기록을 준비하지 못했어요"})).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("현재 세션에서만 기록을 유지한 채 시작하지 않아요.");
  expect(screen.queryByRole("navigation", {name:"주요 화면"})).not.toBeInTheDocument();
});

it("builds the account portfolio store only from a session vault and an exact HTTPS API origin", async () => {
  const credential: AppSessionCredential = {
    contract_version:"1.0.0-app-draft",
    session_token:"t".repeat(43),
    expires_at:"2027-01-01T00:00:00Z",
  };
  const fetcher = vi.fn(async () => new Response(JSON.stringify({
    revision:0,
    portfolio:{version:"1.2.0",products:[],periods:{am:[],pm:[]}},
  }), {status:200,headers:{"Content-Type":"application/json"}}));
  render(<AppLaunchShell
    initialAuthenticated
    connectionsEnabled
    newNavigationEnabled
    sessionVault={memoryVault(credential).vault}
    portfolioApiBaseUrl="https://api.miraylab.com"
    allowedPortfolioApiBaseUrls={["https://api.miraylab.com"]}
    fetcher={fetcher as typeof fetch}
  />);
  expect(await screen.findByRole("navigation", {name:"주요 화면"})).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith("https://api.miraylab.com/api/v1/app/portfolio", expect.objectContaining({
    method:"GET",
    cache:"no-store",
    headers:expect.objectContaining({Authorization:`Bearer ${credential.session_token}`}),
  }));
});

it("composes the separately consented skin-state store only from the same vault and exact HTTPS origin", async () => {
  const user = userEvent.setup();
  const credential: AppSessionCredential = {
    contract_version:"1.0.0-app-draft",
    session_token:"t".repeat(43),
    expires_at:"2027-01-01T00:00:00Z",
  };
  const portfolio = {version:"1.2.0" as const,products:[{
    id:"p1",brand:"브랜드",name:"크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null,
  }],periods:{am:["p1"],pm:[]}};
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/portfolio")) return new Response(JSON.stringify({revision:1,portfolio}),{status:200,headers:{"Content-Type":"application/json"}});
    if (url.endsWith("/skin-state")) return new Response(JSON.stringify({saved:true}),{status:200,headers:{"Content-Type":"application/json"}});
    return new Response(JSON.stringify({error:"unexpected route"}),{status:404,headers:{"Content-Type":"application/json"}});
  });
  render(<AppLaunchShell
    connectionsEnabled newNavigationEnabled
    sessionVault={memoryVault(credential).vault}
    sessionVerifier={{verify:async () => ({sensitive_notice_version:"privacy-sensitive-2026-09-03-v2"})}}
    portfolioApiBaseUrl="https://api.miraylab.com" allowedPortfolioApiBaseUrls={["https://api.miraylab.com"]}
    skinStateApiBaseUrl="https://api.miraylab.com" allowedSkinStateApiBaseUrls={["https://api.miraylab.com"]}
    historyConsentStore={{read:async()=>({state:"consented",notice_version:historyConfig.notice.version,revision:"a".repeat(64)}),choose:async()=>{throw new Error("unused");}}}
    historyStorageConsented skinStateEnabled memberCareClient={createFixtureCareApiClient()}
    fetcher={fetcher as typeof fetch}
  />);
  await screen.findByRole("region",{name:"내 화장품과 루틴",busy:false});
  await user.click(screen.getByRole("button",{name:"루틴"}));
  await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));
  expect(screen.getByRole("note")).toHaveTextContent("계정 이력에 암호화해 저장합니다");
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"unknown");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"루틴 점검 계속"}));
  expect(await screen.findByRole("heading",{name:"현재 루틴 입력을 정리했어요"})).toBeInTheDocument();
  await user.click(screen.getByRole("button",{name:"개인화 질문으로 계속"}));
  expect(await screen.findByRole("heading",{name:"안전에 필요한 내용만 더 확인할게요"})).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith("https://api.miraylab.com/api/v1/app/skin-state",expect.objectContaining({
    method:"POST",cache:"no-store",headers:expect.objectContaining({Authorization:`Bearer ${credential.session_token}`}),
  }));
});

it("composes saved candidates only from the member vault and exact HTTPS origin", async () => {
  const credential: AppSessionCredential = {
    contract_version:"1.0.0-app-draft",session_token:"t".repeat(43),expires_at:"2027-01-01T00:00:00Z",
  };
  const portfolio = {version:"1.2.0" as const,products:[],periods:{am:[],pm:[]}};
  const candidates = {version:"1.0.0" as const,candidates:[]};
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/portfolio")) return new Response(JSON.stringify({revision:1,portfolio}),{status:200,headers:{"Content-Type":"application/json"}});
    if (url.endsWith("/saved-candidates")) return new Response(JSON.stringify({revision:2,candidates}),{status:200,headers:{"Content-Type":"application/json"}});
    return new Response(JSON.stringify({error:"unexpected route"}),{status:404,headers:{"Content-Type":"application/json"}});
  });
  render(<AppLaunchShell
    initialAuthenticated connectionsEnabled newNavigationEnabled
    sessionVault={memoryVault(credential).vault}
    portfolioApiBaseUrl="https://api.miraylab.com" allowedPortfolioApiBaseUrls={["https://api.miraylab.com"]}
    savedCandidatesApiBaseUrl="https://api.miraylab.com" allowedSavedCandidatesApiBaseUrls={["https://api.miraylab.com"]}
    fetcher={fetcher as typeof fetch}
  />);
  const navigation=await screen.findByRole("navigation", {name:"주요 화면"});
  expect(fetcher.mock.calls.some(([input])=>String(input).endsWith("/saved-candidates"))).toBe(false);
  fireEvent.click(within(navigation).getByRole("button",{name:"탐색"}));
  await screen.findByText("계정에 저장한 후보를 불러왔어요.");
  expect(fetcher).toHaveBeenCalledWith("https://api.miraylab.com/api/v1/app/saved-candidates", expect.objectContaining({
    method:"GET",cache:"no-store",headers:expect.objectContaining({Authorization:`Bearer ${credential.session_token}`}),
  }));
});

it("does not treat a static boolean as history consent in a member connection",async()=>{
  const user=userEvent.setup();
  const credential:AppSessionCredential={contract_version:"1.0.0-app-draft",session_token:"t".repeat(43),expires_at:"2027-01-01T00:00:00Z"};
  const portfolio={version:"1.2.0" as const,products:[{id:"p1",brand:"브랜드",name:"크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["p1"],pm:[]}};
  const save=vi.fn(async()=>({homeTasks:[]}));
  render(<AppLaunchShell connectionsEnabled newNavigationEnabled skinStateEnabled historyStorageConsented
    sessionVault={memoryVault(credential).vault} sessionVerifier={{verify:async()=>({sensitive_notice_version:"privacy-sensitive-2026-09-03-v2"})}}
    portfolioStore={{read:async()=>({revision:1,portfolio}),save:vi.fn()}} skinStateStore={{save}}/>);
  await screen.findByRole("navigation",{name:"주요 화면"});
  await user.click(screen.getByRole("button",{name:"루틴"}));await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));
  expect(screen.getByRole("note")).toHaveTextContent("저장하지 않습니다");
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"none_reported");
  await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));expect(save).not.toHaveBeenCalled();
});

it("uses explicit history choice in settings and clears the saved completion after withdrawal",async()=>{
  const user=userEvent.setup();const credential:AppSessionCredential={contract_version:"1.0.0-app-draft",session_token:"t".repeat(43),expires_at:"2027-01-01T00:00:00Z"};
  const portfolio={version:"1.2.0" as const,products:[{id:"p1",brand:"브랜드",name:"크림",option:"50 mL",evidence_status:"owner_verified" as const,match_source:"catalog" as const,frequency:"7",depletion_status:"not_tracking" as const,source_url:null,provenance_hash:null}],periods:{am:["p1"],pm:[]}};
  const save=vi.fn(async()=>({homeTasks:[]}));
  let consented=false;let version=0;
  const fetcher=vi.fn(async(_:RequestInfo|URL,init?:RequestInit)=>{
    if(init?.method==="POST"){consented=JSON.parse(String(init.body)).choice==="grant";version+=1;}
    return new Response(JSON.stringify({state:consented?"consented":"not_consented",notice_version:historyConfig.notice.version,revision:String(version).repeat(64)}));
  });
  render(<AppLaunchShell connectionsEnabled newNavigationEnabled skinStateEnabled
    sessionVault={memoryVault(credential).vault} sessionVerifier={{verify:async()=>({sensitive_notice_version:"privacy-sensitive-2026-09-03-v2"})}}
    portfolioStore={{read:async()=>({revision:1,portfolio}),save:vi.fn()}} skinStateStore={{save}}
    historyConsentApiBaseUrl="https://api.miray.test" allowedHistoryConsentApiBaseUrls={["https://api.miray.test"]} fetcher={fetcher}/>);
  await screen.findByRole("navigation",{name:"주요 화면"});await user.click(screen.getByRole("button",{name:"마이"}));
  await user.click(screen.getByText("저장 데이터·동의 관리"));
  await user.click(await screen.findByRole("checkbox"));await user.click(screen.getByRole("button",{name:"선택 동의 저장"}));
  await screen.findByText("상태·루틴 이력 저장에 동의했어요.");
  await user.click(screen.getByRole("button",{name:"루틴"}));await user.click(screen.getByRole("button",{name:"현재 상태 확인으로 계속"}));
  expect(screen.getByRole("note")).toHaveTextContent("암호화해 저장");
  await user.selectOptions(screen.getByLabelText("피부 상태 여부"),"none_reported");await user.selectOptions(screen.getByLabelText("사용 후 불편감"),"none_reported");
  await user.click(screen.getByRole("button",{name:"확인 마치기"}));
  expect(await screen.findByText("현재 상태 확인을 계정 이력에 저장했어요.")).toBeInTheDocument();expect(save).toHaveBeenCalledOnce();
  await user.click(screen.getByRole("button",{name:"마이"}));await user.click(screen.getByRole("button",{name:"이력 저장 동의 철회"}));
  await user.click(screen.getByRole("button",{name:"철회하고 이력 파기 시작"}));await screen.findByText("이력 저장에 동의하지 않은 상태예요.");
  await user.click(screen.getByRole("button",{name:"홈"}));expect(screen.queryByText("현재 상태 확인을 계정 이력에 저장했어요.")).not.toBeInTheDocument();
  expect(fetcher.mock.calls.map(([,init])=>init?.method)).toEqual(["GET","POST","POST"]);
});

it("keeps routine input mounted while settings opens and returns", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell initialAuthenticated />);
  await user.click(screen.getByRole("button", {name:"내 루틴 정리 시작"}));
  await user.type(screen.getByLabelText("제품명 검색"), "테스트 크림");
  await user.click(screen.getByRole("button", {name:"설정"}));
  expect(screen.getByRole("heading", {name:"내 이용 상태를 관리해요"})).toBeInTheDocument();
  await user.click(screen.getByRole("button", {name:"루틴으로"}));
  expect(screen.getByLabelText("제품명 검색")).toHaveValue("테스트 크림");
});

it("returns to the authentication gate after confirmed logout", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell initialAuthenticated logout={async () => ({state:"logged_out"})} />);
  await user.click(screen.getByRole("button", {name:"설정"}));
  await user.click(screen.getByRole("button", {name:"로그아웃"}));
  expect(await screen.findByRole("heading", {name:"내 루틴을 이어서 관리해요"})).toBeInTheDocument();
  expect(screen.queryByRole("heading", {name:"내가 쓰는 제품부터 차근히 정리해요"})).not.toBeInTheDocument();
});

it("wires server revocation before returning to the account gate", async () => {
  const user = userEvent.setup();
  const memory = memoryVault({contract_version:"1.0.0-app-draft", session_token:"t".repeat(40), expires_at:"2027-01-01T00:00:00Z"});
  const fetcher = vi.fn(async () => new Response(JSON.stringify({revoked:true}), {status:200}));
  render(<AppLaunchShell initialAuthenticated sessionVault={memory.vault}
    sessionApiBaseUrl="https://api.miraylab.com" allowedSessionApiBaseUrls={["https://api.miraylab.com"]}
    fetcher={fetcher as typeof fetch} />);
  await user.click(screen.getByRole("button", {name:"설정"}));
  await user.click(screen.getByRole("button", {name:"로그아웃"}));
  expect(await screen.findByRole("heading", {name:"내 루틴을 이어서 관리해요"})).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith("https://api.miraylab.com/api/v1/app/auth/session", expect.objectContaining({method:"DELETE"}));
  expect(await memory.vault.load()).toBeNull();
});

it("retains the member view and bearer when server revocation is unavailable", async () => {
  const user = userEvent.setup();
  const memory = memoryVault({contract_version:"1.0.0-app-draft", session_token:"t".repeat(40), expires_at:"2027-01-01T00:00:00Z"});
  const fetcher = vi.fn(async () => new Response(JSON.stringify({code:"temporarily_unavailable"}), {status:503}));
  render(<AppLaunchShell initialAuthenticated sessionVault={memory.vault}
    sessionApiBaseUrl="https://api.miraylab.com" allowedSessionApiBaseUrls={["https://api.miraylab.com"]}
    fetcher={fetcher as typeof fetch} />);
  await user.click(screen.getByRole("button", {name:"설정"}));
  await user.click(screen.getByRole("button", {name:"로그아웃"}));
  expect(await screen.findByRole("alert")).toHaveTextContent("기기 세션을 보존했습니다");
  expect(screen.getByRole("heading", {name:"내 이용 상태를 관리해요"})).toBeInTheDocument();
  expect(await memory.vault.load()).not.toBeNull();
});

it("does not claim logout or deletion when a session adapter is absent", async () => {
  const user = userEvent.setup();
  render(<AppLaunchShell initialAuthenticated />);
  await user.click(screen.getByRole("button", {name:"설정"}));
  await user.click(screen.getByRole("button", {name:"로그아웃"}));
  expect(await screen.findByRole("alert")).toHaveTextContent("로그아웃을 완료하지 못했어요");
  expect(screen.getByRole("heading", {name:"내 이용 상태를 관리해요"})).toBeInTheDocument();
});

it("restores an active member session before showing the account gate", async () => {
  const credential: AppSessionCredential = {
    contract_version:"1.0.0-app-draft",
    session_token:"t".repeat(40),
    expires_at:"2027-01-01T00:00:00Z",
  };
  const verify = vi.fn(async () => undefined);
  render(<AppLaunchShell sessionVault={memoryVault(credential).vault} sessionVerifier={{verify}} />);
  expect(screen.getByRole("status", {name:"뽀피 시작 중"})).toBeInTheDocument();
  expect(await screen.findByRole("heading", {name:"내가 쓰는 제품부터 차근히 정리해요"})).toBeInTheDocument();
  expect(verify).toHaveBeenCalledWith(credential.session_token, {signal:expect.any(AbortSignal)});
});

it("does not persist a provider session while protection disclosure is incomplete", async () => {
  const user = userEvent.setup();
  const memory = memoryVault();
  const verify = vi.fn(async () => undefined);
  render(<AppLaunchShell
    connectionsEnabled
    sessionVault={memory.vault}
    sessionVerifier={{verify}}
  />);
  await screen.findByRole("heading", {name:"내 루틴을 이어서 관리해요"});
  await user.click(screen.getByRole("button", {name:"Apple로 계속하기"}));
  expect(screen.getByRole("button", {name:"Apple로 계속하기"})).toBeDisabled();
  expect(verify).not.toHaveBeenCalled();
  expect(memory.read()).toBeNull();
});

it("composes subscription status only from the same member vault and exact HTTPS origin", async () => {
  const user = userEvent.setup();
  const credential: AppSessionCredential = {
    contract_version:"1.0.0-app-draft", session_token:"t".repeat(43), expires_at:"2027-01-01T00:00:00Z",
  };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    if (String(input).endsWith("/subscription-status")) return new Response(JSON.stringify({server_verified:true,state:"FREE"}), {status:200,headers:{"Content-Type":"application/json"}});
    return new Response(JSON.stringify({error:"unexpected route"}), {status:404,headers:{"Content-Type":"application/json"}});
  });
  render(<AppLaunchShell subscriptionEnabled initialAuthenticated sessionVault={memoryVault(credential).vault}
    subscriptionStatusApiBaseUrl="https://api.miraylab.com" allowedSubscriptionStatusApiBaseUrls={["https://api.miraylab.com"]}
    fetcher={fetcher as typeof fetch} />);
  await user.click(screen.getByRole("button", {name:"설정"}));
  expect(await screen.findByRole("heading", {name:"무료로 이용 중이에요"})).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith("https://api.miraylab.com/api/v1/app/subscription-status", expect.objectContaining({
    method:"GET",cache:"no-store",headers:expect.objectContaining({Authorization:`Bearer ${credential.session_token}`}),
  }));
});
