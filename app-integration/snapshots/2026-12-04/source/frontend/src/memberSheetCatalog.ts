import {catalogRecords} from "./canonicalCatalog";
import type {MirayExploreCandidate} from "./mirayExploreSearch";
import {canonicalProductQuery} from "./productSearchIdentity";
import {isRoutineProductCategory} from "./routineProductGroups";
import {productPresentation} from "./productPresentation";

const brandKey = (name:string) => name.normalize("NFKC").trim().toLowerCase().replace(/\s+/g, "");

export type SheetProduct = {
  name: string;
  brand: string;
  category: string | null;
  version: string;
  text: string | null;
  status: "usable" | "shared_label" | "conflict" | "missing" | "unconfirmed";
};

type CatalogMetadata = (typeof catalogRecords)[string];
type MetadataIndex = {
  byId: Map<string, CatalogMetadata>;
  byChoice: Map<string, string>;
  byBrand: Map<string, string[]>;
};

let metadata: MetadataIndex | undefined;

export function catalogMetadata(): MetadataIndex {
  if (metadata) return metadata;
  const byId = new Map(Object.entries(catalogRecords));
  const byChoice = new Map<string, string>();
  const byBrand = new Map<string, string[]>();
  for (const [id, record] of byId) {
    if (record.origin === "sheet") {
      const suffix = record.version.slice(0, 16);
      const choice = "s" + suffix;
      if (!id.endsWith("-" + suffix) || byChoice.has(choice)) throw new Error("제품 버전을 확인하지 못했어요.");
      byChoice.set(choice, record.name);
    }
    if (record.active) {
      const key = brandKey(record.brand);
      if (!byBrand.has(key)) byBrand.set(key, []);
      byBrand.get(key)!.push(id);
    }
  }
  metadata = {byId, byChoice, byBrand};
  return metadata;
}

type SheetIndex = Omit<MetadataIndex, "byId"> & {byId: Map<string, SheetProduct>};
let pending: Promise<SheetIndex> | undefined;

export function memberSheetCatalog(): Promise<SheetIndex> {
  pending ??= import("virtual:poppy-catalog-labels").then(module => {
    const index = catalogMetadata();
    const byId = new Map<string, SheetProduct>();
    for (const [id, record] of index.byId) byId.set(id, {...record, ...module.default[id]});
    return {...index, byId};
  }).catch(error => {
    pending = undefined;
    throw error;
  });
  return pending;
}

export async function sheetBrandMatches(query:string):Promise<MirayExploreCandidate[]> {
  const key = brandKey(canonicalProductQuery(query));
  if (!key) return [];
  const catalog = catalogMetadata();
  return (catalog.byBrand.get(key) ?? []).map(id => {
    const row = catalog.byId.get(id)!;
    const product = {id, name:row.name, brand:row.brand, option:catalogRecords[id].option,
      matchSource:"catalog" as const, evidenceStatus:"review_required" as const,
      ...(isRoutineProductCategory(row.category) ? {category:row.category} : {})};
    const display = productPresentation(product);
    return {id, title:display.name, detail:display.subtitle, source:"catalog", evidenceStatus:product.evidenceStatus,
      registrationProduct:product};
  });
}
