import {readRecentSearches,writeRecentSearches} from "./recentProductSearches";
import type {ReactNode} from "react";
import {useEffect, useLayoutEffect, useMemo, useRef, useState} from "react";
import type {MirayExploreCandidate as Candidate, MirayExploreSearch} from "./mirayExploreSearch";
import type {MiraySavedCandidate, MiraySavedCandidatesStore} from "./miraySavedCandidates";
import { MiraySavedCandidatesRevisionConflict, parseMiraySavedCandidatesEnvelope, isMirayCandidateProvenanceHash, validateMirayCandidateSourceUrl,validateMiraySavedCandidateSourceUrl } from "./miraySavedCandidates";
import type {ProductCandidate} from "./productCatalog";
import DeviceProductMatches from "./DeviceProductMatches";
import MirayCandidateComparison from "./MirayCandidateComparison";
import type {CandidateComparisonReader} from "./candidateComparisonModel";
import "./mirayExplore.css";
import {useProductTransferConfirmation} from "./productTransferConfirmation";
import {productNamePresentation} from "./productPresentation";
import LocalProductPhotoSearch from "./LocalProductPhotoSearch";
import {photoProductMatches} from "./productSearchIdentity";
import ProductDiscoveryPhotoSearch from "./ProductDiscoveryPhotoSearch";
import {productPresentation} from "./productPresentation";
import type {ProductSearchOptions} from "./careApi";

import {memberSheetCatalog,sheetBrandMatches,type SheetProduct} from "./memberSheetCatalog";
import {standaloneVersionLabel, standaloneDisplayName, isDomesticMarket, koreanIngredientText} from "./ingredientLabelPresentation";

function displayTitle(row:{id:string;title:string}):string {
  return standaloneDisplayName(row.id) ?? row.title;
}

type EvidenceReference = {sourceUrl: string; provenanceHash: string};

function evidenceReference(candidate: Pick<Candidate, "sourceUrl" | "provenanceHash">,registration=false): EvidenceReference | null {
  const sourceUrl = candidate.sourceUrl ?? null;
  const provenanceHash = candidate.provenanceHash ?? null;
  if (sourceUrl === null || provenanceHash === null) return null;
  try { (registration?validateMirayCandidateSourceUrl:validateMiraySavedCandidateSourceUrl)(sourceUrl); }
  catch { return null; }
  return isMirayCandidateProvenanceHash(provenanceHash) ? {sourceUrl, provenanceHash} : null;
}

function stored(candidate: Candidate): MiraySavedCandidate {
  if (candidate.evidenceStatus === "fixture_only") throw new Error("미리보기 후보는 계정에 저장하지 않아요.");
  const sourceUrl = candidate.sourceUrl ?? null;
  const provenanceHash = candidate.provenanceHash ?? null;
  if ((sourceUrl === null) !== (provenanceHash === null) || (candidate.source === "web" && (sourceUrl === null || provenanceHash === null))) {
    throw new Error("제품 정보를 확인하지 못해 저장하지 않았어요.");
  }
  if (sourceUrl !== null && evidenceReference(candidate) === null) {
    throw new Error("제품 정보를 확인하지 못해 저장하지 않았어요.");
  }
  return {
    id:candidate.id, title:candidate.registrationProduct && productNamePresentation(candidate.registrationProduct.name).originalName
      ? candidate.registrationProduct.name : candidate.title, detail:candidate.detail || candidate.registrationProduct?.brand || candidate.title, source:candidate.source,
    evidence_status:candidate.evidenceStatus, source_url:sourceUrl, provenance_hash:provenanceHash,
  };
}

// Compare validated field values, not transport JSON property order.
function candidateSignature(items:readonly MiraySavedCandidate[]):string {
  return JSON.stringify(items.map(c=>[c.id,c.title,c.detail,c.source,c.evidence_status,c.source_url,c.provenance_hash]));
}

function restored(candidate: MiraySavedCandidate): Candidate {
  return {
    id:candidate.id, title:candidate.title, detail:candidate.detail, source:candidate.source,
    evidenceStatus:candidate.evidence_status, sourceUrl:candidate.source_url ?? undefined,
    provenanceHash:candidate.provenance_hash ?? undefined,
  };
}

function evidenceLabel(candidate: Candidate): string | null {
  if (candidate.evidenceStatus === "fixture_only") return "미리보기 후보 저장 불가";
  return null;
}


function visibleDetail(candidate:Candidate):string {return candidate.source==="web"?"":candidate.detail;}

function ingredientDisclosure(candidate: Candidate): {text:string; date:string} | null {
  const product = candidate.registrationProduct;
  const disclosure = product?.ingredientDisclosure;
  if (!product || !disclosure || !["owner_verified", "automation_verified"].includes(product.evidenceStatus)
      || !evidenceReference(product) || /기획|증정|세트/.test(product.name)
      || typeof disclosure.text !== "string" || !disclosure.text.trim() || disclosure.text.length > 24000
      || typeof disclosure.observedAt !== "string" || !/^\d{4}-\d{2}-\d{2}(?:T.*)?$/.test(disclosure.observedAt)
      || !Number.isFinite(Date.parse(disclosure.observedAt))) return null;
  return {text:disclosure.text, date:disclosure.observedAt.slice(0, 10)};
}

type LabelLookup = (query:string, options?:ProductSearchOptions) => Promise<ProductCandidate[]>;

type RetrievedLabel = {id:string; text:string; market:string};
function ExpandableIngredients({text, count, children}: {text:string; count?:number; children?:ReactNode}) {
  return <details>
    <summary>{count === undefined ? "전성분 보기" : `전성분 ${count}개 보기`}</summary>
    <p>{text}</p>
    {children}
  </details>;
}

function IngredientSection({candidate, lookup, labels, resultRow}: {
  candidate: Candidate; lookup?:LabelLookup; labels:WeakMap<Candidate, RetrievedLabel>; resultRow:Candidate;
}) {
  const existing = ingredientDisclosure(candidate);
  const productId = candidate.source === "catalog" ? candidate.id : undefined;
  const sheetId=productId?.startsWith("SHEET-")?productId:undefined;
  const [sheet,setSheet]=useState<{id:string;row?:SheetProduct}>();
  useEffect(()=>{
    if(!sheetId)return;
    let current=true;
    void memberSheetCatalog().then(c=>{if(current)setSheet({id:sheetId,row:c.byId.get(sheetId)});})
      .catch(()=>{if(current)setSheet({id:sheetId});});
    return ()=>{current=false;};
  },[sheetId]);
  const [entry, setEntry] = useState<RetrievedLabel | null>(null);
  const [loadingId, setLoadingId] = useState<string>();
  const name = candidate.registrationProduct?.name;
  const brand = candidate.registrationProduct?.brand;
  const version = standaloneVersionLabel(productId);
  const delivered = candidate.registrationProduct?.displayLabel;
  const domesticLabel = delivered && isDomesticMarket(delivered.marketLabel) ? delivered : null;
  const cached = labels.get(resultRow);
  const hasDisclosure = Boolean(existing || version || domesticLabel || cached);
  useEffect(() => {
    if (!productId || sheetId || hasDisclosure) return;
    const controller = new AbortController();
    if (lookup && name && brand) setLoadingId(productId);
    async function findLabel(id:string) {
      const {default: catalog} = await import("virtual:poppy-catalog-labels");
      if (controller.signal.aborted) return;
      if (Object.hasOwn(catalog,id)) {
        const label = catalog[id]?.publicLabel;
        if (label && isDomesticMarket(label.marketLabel)) {setEntry({id, text:label.text, market:""});return;}
      }
      if (lookup && name && brand) {
        const query = name.startsWith(brand) ? name : brand + " " + name;
        const rows = await lookup(query,{labelProductId:id,signal:controller.signal});
        const result = rows.find(row => row.id === id);
        const label = result?.displayLabel;
        if (label && isDomesticMarket(label.marketLabel) && !controller.signal.aborted) {
          const suffix = label.status === "source_linked_transcription" ? "AI 추출, 원문 대조 전" : "";
          const found = {id,text:label.text,market:suffix};
          labels.set(resultRow,found);
          setEntry(found);
        }
      }
    }
    void findLabel(productId).catch(() => {}).finally(() => {
      if (!controller.signal.aborted) setLoadingId(undefined);
    });
    return () => controller.abort();
  }, [productId, sheetId, hasDisclosure, name, brand, lookup, resultRow, labels]);
  if(sheetId){
    const resolved=sheet?.id===sheetId;
    const row=resolved?sheet.row:undefined;
    const labelNote = row?.status === "shared_label" ? "두 출처에 표시된 성분은 같고 순서만 달라요."
      : row?.status === "unconfirmed" ? "수집한 전성분이에요. 이 제품의 성분 판단은 보류했어요. 루틴은 점검할 수 있어요."
      : undefined;
    return <section className="miray-product-ingredients" aria-label="전성분">
      {row?.text ? <ExpandableIngredients text={row.text} count={row.status === "shared_label" ? row.text.split(/[,，]\s+/u).length : undefined}>
        {labelNote && <p>{labelNote}</p>}
      </ExpandableIngredients> : <>
        <h3>{resolved ? "전성분 미확인" : "전성분"}</h3>
        {!resolved ? <p role="status">전성분을 불러오고 있어요.</p>
          : <p>{row?.status === "conflict" ? "출처마다 전성분이 달라 이 제품의 성분 판단은 보류했어요." : "이 버전의 전성분을 확인하지 못했어요."} 루틴은 점검할 수 있어요.</p>}
      </>}
    </section>;
  }
  const matched = cached ?? (entry && entry.id === productId ? entry : null);
  const disclosure = existing ?? version ?? domesticLabel ?? matched;
  const text = disclosure ? koreanIngredientText(disclosure.text) : "";
  const note = existing || version ? "" : domesticLabel?.status==="source_linked_transcription" ? "AI 추출, 원문 대조 전" : matched?.market ?? "";
  const loading = Boolean(loadingId && loadingId === productId);
  return <section className="miray-product-ingredients" aria-label="전성분">
    {disclosure ? <>
      {!existing && version?.versionLabel && <p>{version.versionLabel}</p>}
      <ExpandableIngredients text={text}>{note && <small>{note}</small>}</ExpandableIngredients>
    </> : <>
      <h3>{loading ? "전성분" : "전성분 미확인"}</h3>
      {loading ? <p role="status">전성분을 찾고 있어요.</p> : <><p>전성분 정보를 아직 확인하지 못했어요.</p><p>제품 용기의 전성분 표시를 확인해 주세요.</p></>}
    </>}
  </section>;
}

/**
 * Search display data never gets to invent portfolio provenance. A malformed
 * pair is omitted before a catalog result can enter the member's cosmetics
 * list; a web result with no verifiable pair is not registrable at all.
 */
function registrationCandidate(candidate: Candidate | null): ProductCandidate | null {
  const product = candidate?.registrationProduct;
  if (!product || product.evidenceStatus === "fixture_only") return null;
  const reference = evidenceReference(product,true);
  if (product.matchSource === "public_web" && !reference) return null;
  return {
    ...product,
    sourceUrl:reference?.sourceUrl,
    provenanceHash:reference?.provenanceHash,
  };
}

/** Search results become account data only through this explicit, evidence-preserving save. */
export default function MirayExplore({lookupLabel,discoverProductPhoto,devicePhotoText,deviceProductLookup=false,deferSavedListRead=false,search, savedCandidateStore, comparisonReader, onRegisterProduct, onOpenRoutine, registeredProductIds = [], active = true}: {
  /** A hidden tab retires searches, saved reads/writes and issued UI actions. */
  active?: boolean;
  deferSavedListRead?: boolean;
  deviceProductLookup?:boolean;
  devicePhotoText?:(image:Blob)=>Promise<string[]>;
  lookupLabel?:LabelLookup;
  discoverProductPhoto?:(image:Blob,options?:ProductSearchOptions)=>Promise<ProductCandidate[]>;
  search?: MirayExploreSearch;
  savedCandidateStore?: MiraySavedCandidatesStore;
  /** Explicit local TEST composition; does not enable a deployed comparison route. */
  comparisonReader?: CandidateComparisonReader;
  /** A fresh, structured catalog result may enter a member portfolio only after confirmation. */
  onRegisterProduct?: (product: ProductCandidate, usage?: "not_started"|"am"|"pm"|"both") => void;
  /** Opens the member's existing routine; it deliberately does not evaluate the selected candidate. */
  onOpenRoutine?: () => void;
  registeredProductIds?: readonly string[];
}) {
  const [recentSearches,setRecentSearches]=useState(readRecentSearches);
  type Binding = {live:boolean; search:MirayExploreSearch|undefined; store:MiraySavedCandidatesStore|undefined; active:boolean; revision:number; searchController:AbortController|null; saveAttempt:object|null; selectionEpoch:number};
  const binding = useMemo<Binding>(() => ({live:false,search,store:savedCandidateStore,active,revision:0,searchController:null,saveAttempt:null,selectionEpoch:0}), [search,savedCandidateStore,active,deferSavedListRead]);
  // A different result object or member binding gets a fresh lookup.
  const labels = useMemo(() => new WeakMap<Candidate, RetrievedLabel>(), [binding,lookupLabel]);
  const transfer=useProductTransferConfirmation(binding);
  const initial = (binding:Binding) => ({binding,query:"",results:[] as Candidate[],photoRevision:0,saved:[] as MiraySavedCandidate[],selected:null as Candidate|null,busy:false,message:"",savedRequested:!deferSavedListRead,savedReady:!binding.store,savedLoadFailed:false,
    savedMessage:binding.store ? (deferSavedListRead ? "" : "관심 제품을 불러오는 중이에요.") : "관심 제품 저장 연결을 준비 중이에요. 이 화면에서 임시로 저장하지 않아요.",savedReload:0,savingId:null as string|null,savedRevisionConflict:false,comparisonIds:[] as string[]});
  const [state,setState] = useState(() => initial(binding));
  // Mask the retired account's view during the replacement render itself.
  const view = state.binding === binding ? state : initial(binding);
  const {query,results,saved,selected,busy,message,savedRequested,savedReady,savedLoadFailed,savedMessage,savedReload,savingId,savedRevisionConflict,comparisonIds} = view;
  const owner = useRef<Binding|null>(null);
  const registeredSignature = JSON.stringify(registeredProductIds);
  const frame = useMemo(() => ({view,onRegisterProduct,onOpenRoutine,registeredSignature}), [view,onRegisterProduct,onOpenRoutine,registeredSignature]);
  const currentFrame = useRef<typeof frame|null>(null);
  const live = () => active && binding.live && owner.current === binding;
  const frameLive = () => live() && currentFrame.current === frame;
  const invalidateFrame = () => {if(currentFrame.current === frame) currentFrame.current = null;};
  const update = (patch:Partial<typeof state>|((previous:typeof state)=>Partial<typeof state>)) => {
    if(!live()) return;
    setState(previous => {const current=previous.binding===binding?previous:initial(binding);return {...current,...(typeof patch==="function"?patch(current):patch),binding};});
  };
  useLayoutEffect(() => {
    binding.live = true; owner.current = binding; setState(initial(binding));
    return () => {binding.live=false;binding.searchController?.abort();binding.searchController=null;binding.saveAttempt=null;if(owner.current===binding)owner.current=null;};
    // This exact search/store/tab binding owns the account view and pending work.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [binding]);
  useLayoutEffect(() => {currentFrame.current=frame;return()=>{if(currentFrame.current===frame)currentFrame.current=null;};},[frame]);

  useEffect(() => {
    if(!live() || !savedCandidateStore || !savedRequested) return;
    let reading=true;
    binding.revision=0;
    update({saved:[],savedReady:false,savedLoadFailed:false,savedMessage:"관심 제품을 불러오는 중이에요.",comparisonIds:[]});
    const read = async () => {
      try {
        const raw = await savedCandidateStore.read();
        if(!reading || !live()) return;
        const envelope = structuredClone(parseMiraySavedCandidatesEnvelope(raw));
        binding.revision=envelope.revision;
        update({saved:envelope.candidates.candidates,savedReady:true,savedRevisionConflict:false,savedMessage:"관심 제품을 불러왔어요."});
      } catch {
        if(reading && live()) update({savedLoadFailed:true,savedMessage:"관심 제품을 불러오지 못했어요. 연결을 확인해 주세요."});
      }
    };
    void read();return()=>{reading=false;};
    // Async completions are owned by this binding and this explicit reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [binding,savedReload,savedRequested]);

  const save = async (next:MiraySavedCandidate[], id:string, success:string, prepared?:object) => {
    if(!live() || !savedCandidateStore || savedRevisionConflict) return;
    if(prepared ? binding.saveAttempt !== prepared : !frameLive() || binding.saveAttempt || !savedReady) return;
    let fixed:ReturnType<typeof parseMiraySavedCandidatesEnvelope>;
    try {fixed=structuredClone(parseMiraySavedCandidatesEnvelope({revision:binding.revision,candidates:{version:"1.0.0",candidates:next}}));}
    catch {update({savedMessage:"제품 정보를 확인하지 못해 저장하지 않았어요."});return;}
    const attempt=prepared??{};binding.saveAttempt=attempt;invalidateFrame();update({savingId:id});
    try {
      const raw=await savedCandidateStore.save(structuredClone(fixed.candidates),fixed.revision);
      if(!live() || binding.saveAttempt!==attempt) return;
      const envelope=structuredClone(parseMiraySavedCandidatesEnvelope(raw));
      if(envelope.revision<=fixed.revision || candidateSignature(envelope.candidates.candidates)!==candidateSignature(fixed.candidates.candidates)) throw new Error("Unconfirmed candidate save");
      binding.revision=envelope.revision;
      const ids=new Set(envelope.candidates.candidates.map(c=>c.id));
      update(previous=>({saved:envelope.candidates.candidates,comparisonIds:previous.comparisonIds.filter(id=>ids.has(id)),savedMessage:success}));
    } catch(error) {
      if(live() && binding.saveAttempt===attempt) update({savedRevisionConflict:true,savedMessage:error instanceof MiraySavedCandidatesRevisionConflict ? error.message : "후보 저장을 확인하지 못했어요. 반영됐을 수 있으니 관심 제품을 다시 불러와 주세요."});
    } finally {
      if(binding.saveAttempt===attempt){binding.saveAttempt=null;update({savingId:null});}
    }
  };
  const saveSelected = async () => {
    if(!frameLive() || !selected || saved.some(item=>item.id===selected.id)) return;
    let candidate:MiraySavedCandidate;
    try {candidate=stored(selected);} catch(error){update({savedMessage:error instanceof Error ? error.message : "후보를 저장하지 못했어요."});return;}
    if(savedReady)return save([...saved,candidate],candidate.id,"관심 제품을 저장했어요.");
    if(!deferSavedListRead || savedRequested || !savedCandidateStore || binding.saveAttempt)return;
    // A detail view is local. Only an explicit save needs the current list/revision.
    const attempt={},epoch=binding.selectionEpoch;
    binding.saveAttempt=attempt;invalidateFrame();update({savingId:candidate.id});
    try {
      const envelope=parseMiraySavedCandidatesEnvelope(await savedCandidateStore.read());
      if(!live() || binding.saveAttempt!==attempt || binding.selectionEpoch!==epoch)return;
      binding.revision=envelope.revision;
      const list=envelope.candidates.candidates;
      update({saved:list,savedReady:true,savedMessage:"관심 제품을 불러왔어요."});
      if(!list.some(p=>p.id===candidate.id))await save([...list,candidate],candidate.id,"관심 제품을 저장했어요.",attempt);
    } catch {
      if(live() && binding.selectionEpoch===epoch)update({savedLoadFailed:true,savedMessage:"관심 제품을 불러오지 못해 추가하지 않았어요."});
    } finally {
      if(binding.saveAttempt===attempt){binding.saveAttempt=null;update({savingId:null});}
    }
  };
  const remove = (id:string) => {
    if(!frameLive() || !saved.some(item=>item.id===id)) return;
    return save(saved.filter(item=>item.id!==id),id,"관심 제품에서 삭제했어요.");
  };
  const choose = (candidate:Candidate) => {if(!frameLive())return;binding.selectionEpoch++;invalidateFrame();update({selected:structuredClone(candidate)});};
  const reload = () => {if(!frameLive() || binding.saveAttempt || !savedRevisionConflict && !savedLoadFailed)return;invalidateFrame();update({selected:null,savedRequested:true,savedReady:false,saved:[],comparisonIds:[],savedReload:savedReload+1});};
  const cancelSearch = () => {if(!frameLive() || !binding.searchController)return;invalidateFrame();binding.searchController.abort();binding.searchController=null;update({busy:false,message:"이번 검색 화면을 멈췄어요. 새 제품명으로 다시 검색할 수 있어요."});};
  const changeQuery = (value:string) => {if(!frameLive())return;binding.selectionEpoch++;invalidateFrame();binding.searchController?.abort();binding.searchController=null;update({query:value,photoRevision:view.photoRevision+1,busy:false,results:[],selected:null,message:""});};
  const beginPhotoCapture = () => {
    binding.selectionEpoch++;binding.searchController?.abort();binding.searchController=null;
    // The photo input owns preparation success/failure. Do not claim a crop is
    // visible before native decoding has actually produced its preview.
    invalidateFrame();update({selected:null,results:[],message:discoverProductPhoto?"":"사진의 제품명을 읽고 있어요."});
    const generation=binding.selectionEpoch;
    return ()=>live()&&binding.selectionEpoch===generation;
  };
  const acceptPhotoProducts=async(products:ProductCandidate[],current:()=>boolean)=>{
    if(!live()||!current())return;
    const found:Candidate[]=products.map(product=>{const display=productPresentation(product);return {id:product.id,title:display.name,detail:display.subtitle,source:"catalog",evidenceStatus:product.evidenceStatus,registrationProduct:product,sourceUrl:product.sourceUrl,provenanceHash:product.provenanceHash};});
    invalidateFrame();update({query:"",results:found,selected:found.length===1?found[0]:null,message:found.length===1?"사진에서 찾은 제품이에요.":"사진에서 찾은 제품 중 골라주세요."});
  };
  const findPhotoProducts = async (lines:string[],captureCurrent:()=>boolean) => {
    if(!live() || !captureCurrent())return 0;
    const local=photoProductMatches(lines);
    binding.searchController?.abort();
    const controller=new AbortController();binding.searchController=controller;invalidateFrame();
    const current=()=>live()&&captureCurrent()&&!controller.signal.aborted&&binding.searchController===controller;
    update({query:"",busy:true,results:[],selected:null,message:"사진에서 읽은 제품을 찾고 있어요."});
    try {
      if(!local.length || !search){if(current())update({message:"사진 속 제품을 찾지 못했어요. 제품명을 입력해 주세요."});return 0;}
      // One authenticated catalog read, never an external request per OCR line.
      const query=local.length===1?productNamePresentation(local[0].name).name:local[0].brand;
      const ids=new Set(local.map(p=>p.id));
      const found=(await search(query,undefined,{signal:controller.signal,catalogOnly:true})).filter(p=>p.source==="catalog"&&ids.has(p.id));
      if(!current())return 0;
      const fixed=structuredClone(found);
      update({query:local.length===1?productNamePresentation(local[0].name).name:local[0].brand,results:fixed,selected:fixed.length===1?fixed[0]:null,message:fixed.length===1?"사진에서 찾은 제품이에요. 제품명과 용량을 확인해 주세요.":fixed.length?`사진에서 찾은 제품 ${fixed.length}개 중 골라주세요.`:"사진 속 제품을 찾지 못했어요. 제품명을 입력해 주세요."});
      return fixed.length;
    } catch(error){if(current())update({message:"제품을 불러오지 못했어요. 제품명을 입력해 검색해 주세요."});if(error instanceof DOMException&&error.name==="AbortError")throw error;throw new Error("제품을 불러오지 못했어요. 제품명을 입력해 검색해 주세요.");}
    finally{if(binding.searchController===controller){binding.searchController=null;update({busy:false});}}
  };
  const submit = async (term=query) => {
    const text=term.trim();
    if(!frameLive() || !text || binding.searchController)return;
    if(!search){update({message:"제품 탐색 연결을 준비 중이에요. 확인된 검색 연결 전에는 예시 후보를 표시하지 않아요."});return;}
    setRecentSearches(writeRecentSearches([text,...readRecentSearches()]));
    update({query:text});
    binding.selectionEpoch++;const controller=new AbortController();binding.searchController=controller;invalidateFrame();update({busy:true,message:"",selected:null,results:[]});
    const current=()=>live() && !controller.signal.aborted && binding.searchController===controller;
    try {
      const [found,brandRows]=await Promise.all([search(text,stage=>{if(current())update({message:stage==="catalog" ? "등록된 제품에서 찾고 있어요." : "새 제품을 찾고 있어요."});},{signal:controller.signal,confirmExternalTransfer:transfer.confirm}),
        deviceProductLookup ? sheetBrandMatches(text).catch(()=>[]) : []]);
      if(!current())return;
      const serverById=new Map(found.map(row=>[row.id,row]));
      const localIds=new Set(brandRows.map(row=>row.id));
      const fixed=structuredClone([...brandRows.map(row=>serverById.get(row.id) ?? row), ...found.filter(row=>!localIds.has(row.id))]);
      update({results:fixed,message:fixed.length ? `제품 ${fixed.length}개를 찾았어요. 제품명과 용량을 확인해 주세요.` : "제품을 찾지 못했어요. 브랜드와 제품명을 다시 확인해 주세요."});
    }catch{if(current())update({message:"검색을 완료하지 못했어요. 잠시 후 다시 검색해 주세요."});}
    finally{if(binding.searchController===controller){binding.searchController=null;update({busy:false});}}
  };
  const selectedIsSaved = Boolean(selected && saved.some(item => item.id === selected.id));
  const selectedIsFixture = selected?.evidenceStatus === "fixture_only";
  const registrationProduct = registrationCandidate(selected);
  const selectedIsRegistered = Boolean(registrationProduct && registeredProductIds.includes(registrationProduct.id));
  const canRegisterSelected = Boolean(onRegisterProduct && registrationProduct);
  const comparison = comparisonIds.flatMap(id => {
    const item = saved.find(candidate => candidate.id === id);
    return item ? [restored(item)] : [];
  });
  const toggleComparison = (id:string) => {
    if(!frameLive() || !savedReady || !saved.some(item=>item.id===id && evidenceReference(restored(item))))return;
    invalidateFrame();update({comparisonIds:comparisonIds.includes(id) ? comparisonIds.filter(candidateId=>candidateId!==id) : comparisonIds.length<2 ? [...comparisonIds,id] : comparisonIds});
  };
  const register = () => {
    if(!frameLive() || !canRegisterSelected || !registrationProduct || selectedIsRegistered)return;
    invalidateFrame();
    onRegisterProduct?.(structuredClone(registrationProduct));
  };
  const openRoutine = () => {if(!frameLive() || !selected || !onOpenRoutine)return;invalidateFrame();update({});onOpenRoutine();};
  const saveBlocked = selectedIsSaved || Boolean(savingId) || savedRevisionConflict || selectedIsFixture || !savedCandidateStore || (!savedReady && (!deferSavedListRead || savedRequested || savedLoadFailed));
  const primaryAction = canRegisterSelected && !selectedIsRegistered ? "register"
    : savedRevisionConflict ? "reload-conflict" : savedLoadFailed ? "reload-failed"
    : selected && !saveBlocked ? "save" : comparison.length === 2 && comparisonReader ? "compare" : "search";
  if(!active)return <><h1>탐색</h1><p>제품을 검색하려면 탐색 화면을 열어 주세요.</p></>;
  return <div className="miray-explore">
    {transfer.content}
    <h1>탐색</h1>
    <form className="miray-explore-search" onSubmit={event=>{event.preventDefault();void submit();}}><label>제품명 또는 브랜드<input maxLength={200} value={query} onChange={event=>changeQuery(event.target.value)}/></label><div className="miray-explore-actions"><button className={primaryAction === "search" ? "miray-primary" : undefined} type="submit" disabled={busy || !query.trim()}>{busy ? "찾는 중…" : "검색"}</button>{busy && <button type="button" onClick={cancelSearch}>검색 그만두기</button>}</div></form>
    {recentSearches.length>0&&!busy&&!results.length&&!selected&&<section className="recent-searches" aria-label="최근 검색어">
      <div className="recent-search-heading"><h2>최근 검색어</h2><button type="button" onClick={()=>{if(frameLive())setRecentSearches(writeRecentSearches([]));}}>전체 삭제</button></div>
      <p className="recent-search-note">이 기기에 저장돼요</p>
      <ul>{recentSearches.map(term=><li key={term}><button type="button" disabled={busy} onClick={()=>void submit(term)}>{term}</button><button type="button" aria-label={`${term} 검색어 삭제`} onClick={()=>{if(frameLive())setRecentSearches(writeRecentSearches(readRecentSearches().filter(v=>v!==term)));}}><span aria-hidden="true">×</span></button></li>)}</ul>
    </section>}
    {discoverProductPhoto?<ProductDiscoveryPhotoSearch scope={binding} key={view.photoRevision} discover={(image,signal)=>discoverProductPhoto(image,{signal})} onProducts={acceptPhotoProducts} beginCapture={beginPhotoCapture} disabled={busy}/>
      :devicePhotoText&&<LocalProductPhotoSearch scope={binding} recognize={devicePhotoText} key={view.photoRevision} resolve={findPhotoProducts} beginCapture={beginPhotoCapture} disabled={busy}/>}
    {deviceProductLookup && !busy && !results.length && !message && !selected && <DeviceProductMatches key={query} query={query} onSelect={choose}/>}
    <p className="miray-explore-message" role="status" aria-live="polite">{message}</p>
    {results.map(p => <button className="miray-card miray-explore-result" key={p.id} onClick={() => choose(p)}><span>{displayTitle(p)}</span>{(visibleDetail(p) || evidenceLabel(p)) && <small>{[visibleDetail(p), evidenceLabel(p)].filter(Boolean).join(" ")}</small>}</button>)}
    {selected && <section className="miray-card miray-explore-detail" aria-label="제품 상세">
      <button type="button" onClick={()=>{if(!frameLive())return;invalidateFrame();update({selected:null});}}>검색 결과로 돌아가기</button>
      <h2>{displayTitle(selected)}</h2>
      {visibleDetail(selected) && <p>{visibleDetail(selected)}</p>}
      {evidenceLabel(selected) && <p>{evidenceLabel(selected)}</p>}
      <IngredientSection key={selected.id} candidate={selected} resultRow={results.find(row=>row.id===selected.id) ?? selected} lookup={active ? lookupLabel : undefined} labels={labels}/>
      {canRegisterSelected && <button className={primaryAction === "register" ? "miray-primary" : undefined} disabled={selectedIsRegistered} onClick={register}>{selectedIsRegistered ? "내 화장품에 추가됨" : "내 화장품에 추가"}</button>}
      <button className={primaryAction === "save" ? "miray-primary" : undefined} disabled={saveBlocked} onClick={() => void saveSelected()}>{selectedIsSaved ? "저장됨" : selectedIsFixture ? "미리보기 후보는 저장하지 않아요" : !savedCandidateStore ? "관심 제품 저장 연결 필요" : savingId === selected.id ? "저장 중…" : "관심 제품 저장"}</button>
      <p className={`miray-explore-message${savedReady && !savedLoadFailed && savedMessage === "관심 제품을 불러왔어요." ? " miray-explore-loaded-quiet" : ""}`} role={savedLoadFailed ? "alert" : "status"}>{savedMessage}</p>
      {onOpenRoutine && <button onClick={openRoutine}>현재 루틴 보기</button>}
    </section>}
    <h2 className="miray-explore-saved-heading">관심 제품</h2><p>나중에 살펴볼 제품을 모아두세요. 제품 두 개를 선택해 제품명과 용량을 비교할 수 있어요.</p>
    {!selected && <p className={`miray-explore-message${savedReady && !savedLoadFailed && savedMessage === "관심 제품을 불러왔어요." ? " miray-explore-loaded-quiet" : ""}`} role={savedLoadFailed ? "alert" : "status"}>{savedMessage}</p>}
    {!savedRequested && !savedReady && !savedLoadFailed && savedCandidateStore && <button disabled={Boolean(savingId)} onClick={()=>{if(frameLive()){invalidateFrame();update({savedRequested:true});}}}>관심 제품 보기</button>}
    {savedRevisionConflict && <button className={primaryAction === "reload-conflict" ? "miray-primary" : undefined} disabled={Boolean(savingId)} onClick={reload}>다른 기기의 관심 제품 다시 불러오기</button>}
    {savedLoadFailed && <button className={primaryAction === "reload-failed" ? "miray-primary" : undefined} onClick={reload}>관심 제품 다시 불러오기</button>}
    {savedReady && saved.length ? saved.map(item => {
      const candidate = restored(item);
      const addedToComparison = comparisonIds.includes(item.id);
      const comparisonFull = comparisonIds.length >= 2;
      const hasEvidence = evidenceReference(candidate) !== null;
      const comparisonDisabled = !addedToComparison && (!hasEvidence || comparisonFull);
      const comparisonText = addedToComparison ? "비교에서 빼기" : !hasEvidence ? "출처 확인이 필요한 후보는 비교에 추가할 수 없어요" : comparisonFull ? "비교는 두 개까지 선택할 수 있어요" : "비교에 추가";
      return <section className="miray-card miray-explore-saved" key={item.id}><button onClick={() => choose(candidate)}>{displayTitle(item)}</button>{evidenceLabel(candidate) && <small>{evidenceLabel(candidate)}</small>}<button aria-label={`${item.title} ${addedToComparison ? "비교에서 빼기" : "비교에 추가"}`} aria-pressed={addedToComparison} disabled={comparisonDisabled} onClick={() => toggleComparison(item.id)}>{comparisonText}</button><button disabled={Boolean(savingId) || savedRevisionConflict} onClick={() => void remove(item.id)}>{savingId === item.id ? "저장 취소 중…" : "저장 취소"}</button></section>;
    }) : savedReady && !savedLoadFailed ? <p>아직 관심 제품이 없어요.</p> : null}
    {comparison.length === 2 && <section className="miray-card miray-explore-comparison" aria-label="후보 비교"><h2>관심 제품 비교</h2><p>제품명과 용량을 나란히 확인해 주세요.</p>{comparison.map(candidate => <article key={candidate.id}><h3>{displayTitle(candidate)}</h3>{visibleDetail(candidate)&&<p>{visibleDetail(candidate)}</p>}{evidenceLabel(candidate) && <p>{evidenceLabel(candidate)}</p>}</article>)}<p>비교한 제품명과 용량을 확인하고, 전성분은 각 제품 상세에서 살펴보세요.</p></section>}
    {comparison.length === 2 && comparisonReader && <MirayCandidateComparison candidates={comparison} reader={comparisonReader} active={active} primaryAction={primaryAction === "compare"}/>}
  </div>;
}
