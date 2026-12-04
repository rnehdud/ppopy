import {useEffect, useState} from "react";
import {sheetBrandMatches,memberSheetCatalog,type SheetProduct} from "./memberSheetCatalog";
import type {MirayExploreCandidate} from "./mirayExploreSearch";
import {catalogRecords} from "./canonicalCatalog";
import {canonicalProductQuery} from "./productSearchIdentity";
import {productNamePresentation} from "./productPresentation";

const normalize=(s:string)=>s.normalize("NFKC").toLowerCase().replace(/\s+/g,"");

// These are public, versioned facts shipped with the app, never member search history.
export default function DeviceProductMatches({query,onSelect}:{query:string;onSelect:(row:MirayExploreCandidate)=>void}){
  const key=normalize(canonicalProductQuery(query));
  const [brandRows,setBrandRows]=useState<MirayExploreCandidate[]>([]);
  const [labels,setLabels]=useState<Map<string,SheetProduct>>(new Map());
  const matches=key ? Object.values(catalogRecords).filter(p=>p.active&&p.origin==='legacy'&&normalize(p.brand+" "+p.name).includes(key)) : [];
  const needsLabels = matches.length > 0;
  useEffect(()=>{
    let active=true;
    void sheetBrandMatches(query).then(rows=>{if(active)setBrandRows(rows);}).catch(()=>{});
    if (needsLabels) void memberSheetCatalog().then(rows=>{if(active)setLabels(rows.byId);}).catch(()=>{});
    return ()=>{active=false;};
  },[query,needsLabels]);
  if(!key)return null;
  if(!matches.length && !brandRows.length)return null;
  return <section aria-label="제품 바로 보기"><h2>제품 바로 보기</h2>
    {brandRows.map(row=><button type="button" className="miray-card miray-explore-result" key={row.id} onClick={()=>onSelect(row)}>{row.title}{row.detail&&<small>{row.detail}</small>}</button>)}
    {matches.map(p=><details key={p.id} className="miray-card">
      <summary>{productNamePresentation(p.name).name}</summary>
      <p>{labels.get(p.id)?.text ? "전성분: "+labels.get(p.id)!.text : "제품 용기의 전성분 표시를 확인해 주세요."}</p>
    </details>)}
  </section>;
}
