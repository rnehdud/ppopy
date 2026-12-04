import {cleanup, fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach, expect, it} from "vitest";
import MirayExplore from "./MirayExplore";
import {createMirayExploreSearch} from "./mirayExploreSearch";
import type {MiraySavedCandidates} from "./miraySavedCandidates";

afterEach(cleanup);

async function expandIngredients(region: HTMLElement) {
  const summary = await within(region).findByText(/^전성분(?: \d+개)? 보기$/);
  const disclosure = summary.closest("details");
  expect(disclosure).not.toHaveAttribute("open");
  fireEvent.click(summary);
  expect(disclosure).toHaveAttribute("open");
  return summary;
}

it("shows the single-product name without promotional labels", async () => {
  const name = "웰라쥬 리얼 히알루로닉 블루 100 앰플 100ml";
  const search = createMirayExploreSearch({searchProducts:async () => [{id:"웰라쥬-히알루로닉블루100앰플-01--component-01",brand:"웰라쥬",name,option:"액제 · 100mL",evidenceStatus:"review_required"}]});
  render(<MirayExplore search={search}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"웰라쥬"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  const result = await screen.findByRole("button",{name:/웰라쥬 리얼 히알루로닉 블루 100 앰플 100ml/});
  expect(result).not.toHaveTextContent(/기획|리필|액제|카탈로그 후보|확인 필요/);
  fireEvent.click(result);
  const detail = screen.getByRole("region",{name:"제품 상세"});
  expect(within(detail).queryByText("원래 판매명 보기")).not.toBeInTheDocument();
  expect(detail).not.toHaveTextContent(/기획 구성|리필/);
  expect(detail).toHaveTextContent("전성분 정보를 아직 확인하지 못했어요.");
  expect(detail).not.toHaveTextContent(/카탈로그 후보|확인 필요/);
});

it("shows source-backed ingredient text without displaying its observation date", async () => {
  const raw = "정제수, 1,2-헥산다이올, 글리세린";
  const search = createMirayExploreSearch({searchProducts:async () => [{id:"verified",brand:"브랜드",name:"브랜드 크림",option:"50mL",evidenceStatus:"automation_verified",sourceUrl:"https://brand.example/product",provenanceHash:"a".repeat(64),ingredientDisclosure:{text:raw,observedAt:"2026-10-20T00:00:00Z"}}]});
  render(<MirayExplore search={search}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"브랜드"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/브랜드 크림/}));
  const ingredients = screen.getByRole("region",{name:"전성분"});
  await expandIngredients(ingredients);
  expect(within(ingredients).getByText(raw)).toBeVisible();
  expect(within(ingredients).queryByText(/확인일/)).not.toBeInTheDocument();
  expect(within(ingredients).queryByRole("link",{name:"제품 출처 보기"})).not.toBeInTheDocument();
  expect(within(ingredients).queryByText("정보 출처")).not.toBeInTheDocument();

});

it("does not attribute an ingredient list to an unresolved promotional bundle", async () => {
  const search = createMirayExploreSearch({searchProducts:async () => [{id:"bundle",brand:"브랜드",name:"브랜드 세럼 기획 (+리필)",option:"50mL",evidenceStatus:"owner_verified",sourceUrl:"https://brand.example/product",provenanceHash:"a".repeat(64),ingredientDisclosure:{text:"정제수, 글리세린",observedAt:"2026-10-20"}}]});
  render(<MirayExplore search={search}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"브랜드"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/브랜드 세럼/}));
  const ingredients = screen.getByRole("region",{name:"전성분"});
  expect(within(ingredients).getByText("전성분 정보를 아직 확인하지 못했어요.")).toBeInTheDocument();
  expect(within(ingredients).queryByText("정제수, 글리세린")).not.toBeInTheDocument();
});

it("preserves the original bundle sale name when saving a candidate", async () => {
  const name = "브랜드 세럼 기획 (+리필)";
  const search = createMirayExploreSearch({searchProducts:async () => [{id:"bundle",brand:"브랜드",name,option:"50mL",evidenceStatus:"review_required"}]});
  const save = vi.fn(async (candidates:MiraySavedCandidates,revision:number) => ({revision:revision+1,candidates}));
  const savedCandidateStore = {read:async () => ({revision:1,candidates:{version:"1.0.0" as const,candidates:[]}}),save};
  render(<MirayExplore search={search} savedCandidateStore={savedCandidateStore}/>);
  await screen.findByText("관심 제품을 불러왔어요.");
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"브랜드"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/브랜드 세럼/}));
  fireEvent.click(screen.getByRole("button",{name:"관심 제품 저장"}));
  await screen.findByRole("button",{name:"저장됨"});
  expect(save.mock.calls[0][0].candidates[0].title).toBe(name);
});

it("opens bundled public facts without a request, then reads the saved revision only on save",async()=>{
  const find=vi.fn(async()=>[{id:"local-test",name:"테스트 세럼",brand:"테스트",option:"",evidenceStatus:"review_required" as const}]);
  const read=vi.fn(async()=>({revision:7,candidates:{version:"1.0.0" as const,candidates:[]}}));
  const save=vi.fn(async(candidates:MiraySavedCandidates,revision:number)=>({revision:revision+1,candidates}));
  render(<MirayExplore deviceProductLookup deferSavedListRead search={createMirayExploreSearch({searchProducts:find})} savedCandidateStore={{read,save}}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"셀라딕스"}});
  const facts=within(screen.getByRole("region",{name:"제품 바로 보기"}));
  fireEvent.click(facts.getByText(/131 앰플/));
  expect(await facts.findByText(/^전성분:/)).toBeVisible();
  expect(facts.queryByRole("link",{name:"제품 출처 보기"})).not.toBeInTheDocument();
  expect(find).not.toHaveBeenCalled();expect(read).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"테스트"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/테스트 세럼/}));
  expect(find).toHaveBeenCalledOnce();expect(read).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"관심 제품 저장"}));
  await screen.findByRole("button",{name:"저장됨"});
  expect(read).toHaveBeenCalledOnce();expect(save).toHaveBeenCalledOnce();expect(save.mock.calls[0][1]).toBe(7);
});

it("abandons a pending save preparation if the user changes the product",async()=>{
  let finish!:(v:{revision:number;candidates:MiraySavedCandidates})=>void;
  const read=vi.fn(()=>new Promise<{revision:number;candidates:MiraySavedCandidates}>(resolve=>{finish=resolve;}));
  const save=vi.fn();
  const search=createMirayExploreSearch({searchProducts:async()=>[{id:"p",name:"테스트 크림",brand:"브랜드",option:"",evidenceStatus:"review_required"}]});
  render(<MirayExplore deferSavedListRead search={search} savedCandidateStore={{read,save}}/>);
  const input=screen.getByLabelText("제품명 또는 브랜드");
  fireEvent.change(input,{target:{value:"테스트"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/테스트 크림/}));
  fireEvent.click(screen.getByRole("button",{name:"관심 제품 저장"}));
  fireEvent.change(input,{target:{value:"다른 제품"}});
  finish({revision:9,candidates:{version:"1.0.0",candidates:[]}});
  await screen.findByRole("button",{name:"관심 제품 보기"});
  expect(save).not.toHaveBeenCalled();
});

it("shows the product name while its ingredient lookup is still pending", async () => {
  const product = {id:"label-test",brand:"테스트",name:"테스트 크림",option:"50ml",evidenceStatus:"review_required" as const};
  const search = createMirayExploreSearch({searchProducts:async () => [product,{...product,id:"other",name:"다른 제품",displayLabel:{text:"정제수",marketLabel:"국내",status:"matched_public_label"}}]});
  let finish!: () => void;
  const label = {text:"정제수, 글리세린",marketLabel:"국내",status:"source_linked_transcription" as const};
  const lookup = vi.fn(() => new Promise<(typeof product & {displayLabel:typeof label})[]>(resolve => {
    finish = () => resolve([{...product,displayLabel:label}]);
  }));
  render(<MirayExplore search={search} lookupLabel={lookup}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"테스트"}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  fireEvent.click(await screen.findByRole("button",{name:/테스트 크림/}));
  const detail = screen.getByRole("region",{name:"제품 상세"});
  expect(within(detail).getByRole("heading",{name:"테스트 크림"})).toBeVisible();
  await vi.waitFor(() => expect(lookup).toHaveBeenCalledTimes(1));
  expect(within(detail).getByText("전성분을 찾고 있어요.")).toBeVisible();
  finish();
  await expandIngredients(within(detail).getByRole("region",{name:"전성분"}));
  expect(await within(detail).findByText(label.text)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/다른 제품/}));
  await expandIngredients(within(detail).getByRole("region",{name:"전성분"}));
  expect(await within(detail).findByText("정제수")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:/테스트 크림/}));
  await expandIngredients(within(detail).getByRole("region",{name:"전성분"}));
  expect(within(detail).getByText(label.text)).toBeVisible();
  expect(lookup).toHaveBeenCalledTimes(1);
});

it("shows only the identified standalone version and its full Korean label on both opens",async()=>{
 const search=createMirayExploreSearch({searchProducts:async()=>[{id:"found-6da0110eb9348757b90effaa76faa501",name:"Heartleaf essence Calming pump",brand:"Abib",option:"50ml",evidenceStatus:"review_required"}]});
 const lookup=vi.fn(async()=>[{id:"found-6da0110eb9348757b90effaa76faa501",name:"Heartleaf essence Calming pump",brand:"Abib",option:"50ml",evidenceStatus:"review_required" as const,displayLabel:{text:"Water, Glycerin",marketLabel:"미국 공식몰 표시",status:"matched_public_label" as const}}]);
 for(let i=0;i<2;i++){
   const view=render(<MirayExplore search={search} lookupLabel={lookup}/>);
   fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"Abib"}});
   fireEvent.click(screen.getByRole("button",{name:"검색"}));
   fireEvent.click(await screen.findByRole("button",{name:/아비브 어성초 에센스 카밍 펌프/}));
   const region=screen.getByRole("region",{name:"전성분"});
   expect(within(region).getByText("리뉴얼")).toBeVisible();
   await expandIngredients(region);
   const fullList = within(region).getByText(/^약모밀추출물, 글리세린,/);
   expect(fullList).toBeVisible();
   const full = fullList.textContent ?? "";
   expect(full.split(", ")).toHaveLength(21);
   expect(full).toMatch(/^약모밀추출물, 글리세린, 정제수,/);
   expect(full).toMatch(/1,2-헥산다이올, 잔탄검$/);
   expect(lookup).not.toHaveBeenCalled();
   expect(region).not.toHaveTextContent(/리필|8,058ppm|Water|미국 공식몰/);
   view.unmount();
 }
});

it("uses the domestic label from the catalog response without another member request", async()=>{
 const label={text:"정제수, 글리세린",marketLabel:"국내",status:"matched_public_label" as const};
 const product={id:"same-response",brand:"테스트",name:"수분 크림",option:"50ml",evidenceStatus:"review_required" as const,displayLabel:label};
 const lookup=vi.fn();
 render(<MirayExplore search={createMirayExploreSearch({searchProducts:async()=>[product]})} lookupLabel={lookup}/>);
 fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"수분 크림"}});
 fireEvent.click(screen.getByRole("button",{name:"검색"}));
 fireEvent.click(await screen.findByRole("button",{name:/수분 크림/}));
 const region=screen.getByRole("region",{name:"전성분"});
 await expandIngredients(region);
 expect(await within(region).findByText(label.text)).toBeVisible();
 expect(lookup).not.toHaveBeenCalled();
});

it("reopens the documented 345 cream formula independently of the owned inventory", async()=>{
 const product={id:"닥터엘시아-245087",brand:"닥터엘시아",name:"닥터엘시아 345 릴리프 크림 50ml 기획 (+10ml*2ea+ 튜브링거)",option:"50ml",evidenceStatus:"review_required" as const};
 const lookup=vi.fn();
 render(<MirayExplore registeredProductIds={[]} search={createMirayExploreSearch({searchProducts:async()=>[product]})} lookupLabel={lookup}/>);
 fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"닥터엘시아"}});
 fireEvent.click(screen.getByRole("button",{name:"검색"}));
 fireEvent.click(await screen.findByRole("button",{name:/345 릴리프 크림/}));
 const region=screen.getByRole("region",{name:"전성분"});
 const list=within(region).getByText(/^정제수, 티트리잎수,/);
 expect(list.textContent?.split(", ")).toHaveLength(38);
 expect(list).toHaveTextContent("1,2-헥산다이올");
 expect(lookup).not.toHaveBeenCalled();
});

it("returns to the same search results and registers the selected morning routine", async () => {
  const register=vi.fn();
  const product={id:"cream",brand:"브랜드",name:"브랜드 크림",option:"50mL",evidenceStatus:"review_required" as const};
  render(<MirayExplore search={createMirayExploreSearch({searchProducts:async()=>[product]})} onRegisterProduct={register}/>);
  const input=screen.getByLabelText("제품명 또는 브랜드");
  fireEvent.change(input,{target:{value:"브랜드"}});
  fireEvent.click(screen.getByRole("button",{name:/^검색$/}));
  fireEvent.click(await screen.findByRole("button",{name:/브랜드 크림/}));
  fireEvent.click(screen.getByRole("button",{name:"검색 결과로 돌아가기"}));
  expect(input).toHaveValue("브랜드");
  expect(screen.queryByRole("region",{name:"제품 상세"})).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button",{name:/브랜드 크림/}));
  fireEvent.click(screen.getByRole("button",{name:/^내 화장품에 추가$/}));
  expect(register).toHaveBeenCalledOnce();
  expect(register.mock.calls[0][1]).toBeUndefined();
});

it.each(["usable","conflict","missing","unconfirmed"] as const)("registers the selected sheet version with a %s formula",async status=>{
  const {memberSheetCatalog}=await import("./memberSheetCatalog");
  const {byId}=await memberSheetCatalog();
  const [id,row]=Array.from(byId).find(([id,p])=>id.startsWith("SHEET-")&&p.status===status&& !p.name.includes("단품 확인 필요"))!;
  const register=vi.fn(),lookup=vi.fn();
  const product={id,name:row.name,brand:row.brand,option:"",evidenceStatus:"review_required" as const,matchSource:"catalog" as const};
  const search=createMirayExploreSearch({searchProducts:async()=>[product]});
  render(<MirayExplore search={search} onRegisterProduct={register} lookupLabel={lookup}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:row.brand}});
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  const candidate=await screen.findByRole("button",{name:new RegExp(row.brand.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'))});
  fireEvent.click(candidate);
  const region=screen.getByRole("region",{name:"전성분"});
  const section=within(region);
  if(row.text){
    await expandIngredients(region);
    expect(await section.findByText(row.text)).toBeVisible();
  }
  else expect(await section.findByText(status==="conflict"?/출처마다 전성분이 달라/:/이 버전의 전성분을 확인하지 못했어요/)).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"내 화장품에 추가"}));
  expect(register).toHaveBeenCalledWith(expect.objectContaining({id}));
  expect(lookup).not.toHaveBeenCalled();
});

it("opens a versioned Senka wash by brand, and keeps all eleven sheet products after submitting", async()=>{
  const wash="센카 퍼펙트 휩 페이셜 워시";
  const find=vi.fn(async()=>[{id:"legacy-senka",brand:"센카",name:"센카 기존 제품",option:"",evidenceStatus:"review_required" as const}]);
  render(<MirayExplore deviceProductLookup search={createMirayExploreSearch({searchProducts:find})}/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"센카"}});
  fireEvent.click(await screen.findByRole("button",{name:wash}));
  const region=screen.getByRole("region",{name:"전성분"});
  await expandIngredients(region);
  expect(await within(region).findByText(/향료/)).toBeVisible();
  expect(find).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"검색 결과로 돌아가기"}));
  fireEvent.click(screen.getByRole("button",{name:"검색"}));
  await screen.findByText(/제품 13개를 찾았어요/);
  expect(screen.getByRole("button",{name:wash})).toBeVisible();
  expect(screen.getByRole("button",{name:"센카 올 클리어 오일"})).toBeVisible();
});

it("shows the shared ingredient list on the exact Rovectin 400ml detail",async()=>{
  render(<MirayExplore deviceProductLookup/>);
  fireEvent.change(screen.getByLabelText("제품명 또는 브랜드"),{target:{value:"로벡틴"}});
  fireEvent.click(await screen.findByRole("button",{name:"로벡틴 아쿠아 딥 클렌징 워터 400ml"}));
  const region=screen.getByRole("region",{name:"전성분"});
  const summary=await expandIngredients(region);
  const section=within(region);
  expect(summary).toHaveTextContent("전성분 30개 보기");
  expect(await section.findByText(/두 출처에 표시된 성분은 같고/)).toBeVisible();
  expect(section.getAllByText(/^정제수,.*1,2-헥산다이올/)).toHaveLength(1);
  fireEvent.click(summary);
  expect(summary.closest("details")).not.toHaveAttribute("open");
});
