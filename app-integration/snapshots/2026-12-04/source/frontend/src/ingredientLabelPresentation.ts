// Display names only. Keep the catalog transcription, market, order and product identity intact.
// Paired against Abib's US 50 mL label and Hyundai Duty Free item 56799250001401.
const ingredientNames: ReadonlyMap<string,string> = new Map([
  ["houttuynia cordata extract","약모밀추출물"], ["glycerin","글리세린"], ["water","정제수"],
  ["methylpropanediol","메틸프로판다이올"], ["dipropylene glycol","다이프로필렌글라이콜"],
  ["glycereth-26","글리세레스-26"], ["chondrus crispus extract","아이리쉬모스추출물"],
  ["saccharum officinarum (sugarcane) extract","사탕수수추출물"], ["mentha aquatica extract","워터민트추출물"],
  ["sodium hyaluronate","소듐하이알루로네이트"], ["gaultheria procumbens (wintergreen) leaf extract","파스향나무잎추출물"],
  ["butylene glycol","부틸렌글라이콜"], ["hydroxyethyl urea","하이드록시에틸우레아"], ["panthenol","판테놀"],
  ["ammonium acryloyldimethyltaurate/vp copolymer","암모늄아크릴로일다이메틸타우레이트/브이피코폴리머"],
  ["acrylates/c10-30 alkyl acrylate crosspolymer","아크릴레이트/C10-30알킬아크릴레이트크로스폴리머"],
  ["tromethamine","트로메타민"], ["caprylyl glycol","카프릴릴글라이콜"], ["succinic acid","석시닉애씨드"],
  ["1,2-hexanediol","1,2-헥산다이올"], ["xanthan gum","잔탄검"]
]);
export function koreanIngredientText(raw:string):string {
  // Only whole declared names, never substring-match a different plant part or concentration.
  return raw.split(/(,\s+)/u).map((s,i)=>i%2?s:ingredientNames.get(s.toLowerCase())??s).join("");
}
import {acceptedMarketLabels} from "../../skin_engine/config/domestic_ingredient_display.json";
import {catalogRecords} from './canonicalCatalog';
export const isDomesticMarket = (value:string) => acceptedMarketLabels.includes(value);
export function standaloneDisplayName(id:string):string | undefined {
  return catalogRecords[id]?.standaloneName;
}

export function standaloneVersionLabel(id?:string) {
  return id ? catalogRecords[id]?.standaloneLabel : undefined;
}
