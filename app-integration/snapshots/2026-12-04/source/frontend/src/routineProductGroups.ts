import {canonicalRecord} from "./canonicalCatalog";
import type {ProductCandidate} from "./productCatalog";

export type RoutineProductCategory = "cleanser" | "toner" | "serum" | "moisturizer" | "spot" | "sunscreen";
const categories = new Set<string>(["cleanser", "toner", "serum", "moisturizer", "spot", "sunscreen"]);
export const isRoutineProductCategory = (value: unknown): value is RoutineProductCategory => typeof value === "string" && categories.has(value);

const displayLabels = {
  cleanser: "클렌저",
  toner: "스킨/토너",
  serum: "에센스/세럼/앰플",
  cream: "크림",
  lotion: "로션",
  sunscreen: "썬케어",
} as const;
type DisplayType = keyof typeof displayLabels;

/** Public display metadata only. Exact identity/option match survives portfolio v1.2 restoration. */
export type RoutineCategoryIndex = ReadonlyMap<string, {brand:string; name:string; category:string | null}>;

export function routineProductCategory(product: ProductCandidate, sheet?: RoutineCategoryIndex): RoutineProductCategory | undefined {
  if (product.matchSource !== "catalog") return undefined;
  if (isRoutineProductCategory(product.category)) return product.category;
  const record = canonicalRecord(product);
  if (isRoutineProductCategory(record?.category)) return record.category;
  const sheetRow = product.option === "" ? sheet?.get(product.id) : undefined;
  if (sheetRow?.brand === product.brand && sheetRow.name === product.name && isRoutineProductCategory(sheetRow.category)) {
    return sheetRow.category;
  }
}

/** Only explicit sunscreen names or catalog classification trigger the morning default. */
export function isRoutineSunscreen(product: ProductCandidate): boolean {
  const category = routineProductCategory(product);
  if (category) return category === "sunscreen";
  const name = product.name.normalize("NFKC");
  if (/클렌징|클렌싱|클렌저|리무버|cleanser|remover|세트|[+＆&]/i.test(name)) return false;
  return /선크림|썬크림|선스틱|썬스틱|선로션|썬로션|선세럼|썬세럼|선쿠션|썬쿠션|자외선차단제|\bsunscreen\b/i.test(name);
}

function displayType(product: ProductCandidate, sheet?: RoutineCategoryIndex): DisplayType | undefined {
  const category = routineProductCategory(product, sheet);
  if (category === "moisturizer") {
    if (product.id.startsWith("SHEET-")) {
      const record = product.option === "" ? sheet?.get(product.id) : undefined;
      if (!canonicalRecord(product) && (!record || record.brand !== product.brand || record.name !== product.name || record.category !== category)) return;
      const type = canonicalRecord(product)?.displayType;
      return type === "cream" || type === "lotion" ? type : undefined;
    }
    // The existing catalog search option carries the recorded form before volume.
    const form = product.option.split("·", 1)[0].trim();
    return form === "크림제" ? "cream" : form === "로션제" ? "lotion" : undefined;
  }
  return category === "spot" ? undefined : category;
}

export function groupRoutineProducts(products: ProductCandidate[], sheet?: RoutineCategoryIndex) {
  const groups = new Map<DisplayType | "unclassified", {label?: string; products: ProductCandidate[]}>();
  for (const product of products) {
    const category = displayType(product, sheet) ?? "unclassified";
    let group = groups.get(category);
    if (!group) {
      group = {label:category === "unclassified" ? undefined : displayLabels[category], products:[]};
      groups.set(category, group);
    }
    group.products.push(product);
  }
  return Array.from(groups, ([key, group]) => ({key, ...group}));
}

/** Replace only this group's slots; all other groups, membership and order remain intact. */
export function reorderRoutineSubset(fullOrder: string[], reordered: string[]): string[] {
  const ids = new Set(reordered);
  if (ids.size !== reordered.length || reordered.some(id => !fullOrder.includes(id))) return fullOrder;
  let index = 0;
  return fullOrder.map(id => ids.has(id) ? reordered[index++] : id);
}

export function routineCategoryLabel(product: ProductCandidate, sheet?: RoutineCategoryIndex) {
  const type = displayType(product, sheet);
  return type ? displayLabels[type] : undefined;
}

function categoryRank(product:ProductCandidate, sheet?:RoutineCategoryIndex) {
  const order:readonly string[]=Object.keys(displayLabels),type=displayType(product,sheet);
  return type?order.indexOf(type):order.length;
}

/** Default category order for new routines; existing/manual order is preserved separately. */
export function sortRoutineProducts(products:ProductCandidate[], sheet?:RoutineCategoryIndex) {
  return [...products].sort((a,b)=>categoryRank(a,sheet)-categoryRank(b,sheet));
}

/** Keep every product, grouped in the shared category order. */
export function orderedRoutineGroups(products: ProductCandidate[], sheet?: RoutineCategoryIndex) {
  const result:ReturnType<typeof groupRoutineProducts> = [];
  for (const product of sortRoutineProducts(products, sheet)) {
    const group = groupRoutineProducts([product], sheet)[0];
    const last = result[result.length-1];
    if (last?.key === group.key) last.products.push(product);
    else result.push({...group});
  }
  return result;
}

/** Preserve saved/manual order; category placement applies only to newly added members. */
export function insertNewRoutineProducts(products:ProductCandidate[], savedOrder:string[], sheet?:RoutineCategoryIndex) {
  const byId=new Map(products.map(product=>[product.id,product]));
  const result=savedOrder.flatMap(id=>{const product=byId.get(id);byId.delete(id);return product?[product]:[];});
  for(const product of sortRoutineProducts([...byId.values()],sheet)){
    const position=result.findIndex(existing=>categoryRank(existing,sheet)>categoryRank(product,sheet));
    if(position<0)result.push(product);else result.splice(position,0,product);
  }
  return result;
}
