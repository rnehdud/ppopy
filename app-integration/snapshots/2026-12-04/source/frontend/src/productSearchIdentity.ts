import aliases from '../../skin_engine/config/brand_aliases.json';
import {catalogRecords} from './canonicalCatalog';
import {productNamePresentation} from './productPresentation';

const brandPatterns = Object.entries(aliases.brands).flatMap(([brand,spec]) =>
  spec.aliases.filter(entry=>entry.search_enabled).map(entry=>{
    const escaped=entry.value.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
    return {brand,pattern:new RegExp(`(^|[^\\p{L}\\p{N}])${escaped}(?=$|[^\\p{L}\\p{N}])`,'giu')};
  })
);

/** Normalize only complete brand/term tokens. */
export function canonicalProductQuery(query:string):string {
  let value=query.normalize('NFKC').trim().replace(/(^|\s)썬크림(?=$|\s)/gu,'$1선크림');
  for(const {brand,pattern} of brandPatterns)
    value=value.replace(pattern,(_,prefix:string)=>prefix+brand);
  return value;
}
const normal=(s:string)=>canonicalProductQuery(s).toLowerCase().replace(/[^\p{L}\p{N}]/gu,'');
const tokens=(s:string)=>canonicalProductQuery(s).toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(s=>s.length>=2&&!/^\d/.test(s));
const generic=new Set(['토너','크림','앰플','세럼','선크림','선블록','클렌저','클렌징','수분','the','cream','serum','toner']);

function preparePhotoIndex() {
  return Object.values(catalogRecords).filter(p=>p.active).map(p=>{
    const name=productNamePresentation(p.name).name;
    const brandKey=normal(p.brand);
    const terms=[...new Set(tokens(name).filter(t=>!generic.has(t) && normal(t)!==brandKey))];
    return {p, brandKey, nameKey:normal(name), terms:terms.map(normal)};
  });
}
// Only public catalog terms are reused. Photo text stays local to each lookup.
let photoIndex: ReturnType<typeof preparePhotoIndex> | undefined;

/** Local public index narrows identity only. Full facts still come from the catalog. */
export function photoProductMatches(lines:readonly string[]) {
  const text=normal(lines.slice(0,100).join(' '));
  if(!text)return [];
  photoIndex ??= preparePhotoIndex();
  const ranked=photoIndex.map(({p,brandKey,nameKey,terms})=>{
    const hits=terms.filter(t=>text.includes(t)).length;
    const brand=brandKey.length>0&&text.includes(brandKey);
    const exact=text.includes(nameKey);
    return {p,score:exact?1000:brand?100+hits:hits>=2?hits:0};
  }).filter(v=>v.score>0).sort((a,b)=>b.score-a.score||a.p.id.localeCompare(b.p.id));
  if(!ranked.length)return [];
  // Do not combine unrelated brands into one server query. Tied brands are ambiguous.
  const top=ranked[0];
  if(ranked.some(v=>v.score===top.score&&v.p.brand!==top.p.brand))return [];
  const strongest=ranked.filter(v=>v.p.brand===top.p.brand&&v.score===top.score);
  return strongest.slice(0,5).map(v=>v.p);
}
