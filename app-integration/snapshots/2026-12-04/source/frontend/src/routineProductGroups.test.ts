import catalog from "../../skin_engine/config/routine_display_catalog.json";
import {insertNewRoutineProducts, groupRoutineProducts, reorderRoutineSubset, routineProductCategory, isRoutineSunscreen, orderedRoutineGroups} from "./routineProductGroups";
import type {ProductCandidate} from "./productCatalog";

const cleanser = catalog.products.find(p => p.id === "PKG-20260815-010")!;
const serum = catalog.products.find(p => p.id === "토리든-258297")!;
const candidate = (record: typeof cleanser): ProductCandidate => ({...record, category:undefined, evidenceStatus:"review_required", matchSource:"catalog"});

it("recognizes explicit sunscreen names without treating cleansers or sets as sunscreen",()=>{
  expect(isRoutineSunscreen({...candidate(serum),id:"manual-sun",name:"촉촉 선크림",matchSource:"manual"})).toBe(true);
  expect(isRoutineSunscreen({...candidate(serum),id:"manual-cleanser",name:"선크림 클렌저",matchSource:"manual"})).toBe(false);
  expect(isRoutineSunscreen({...candidate(serum),id:"manual-set",name:"선크림 세트",matchSource:"manual"})).toBe(false);
  expect(isRoutineSunscreen({...candidate(serum),id:"manual-bundle",name:"선크림 + 패드",matchSource:"manual"})).toBe(false);
});

it("separates restored exact TEST identities without changing portfolio evidence or sale names", () => {
  const wash = candidate(cleanser), leave = candidate(serum);
  const before = JSON.stringify([leave,wash]);
  expect(groupRoutineProducts([leave,wash]).map(g => [g.label,g.products.map(p=>p.id)])).toEqual([
    ["에센스/세럼/앰플",[leave.id]],["클렌저",[wash.id]],
  ]);
  expect(JSON.stringify([leave,wash])).toBe(before);
});

it("does not infer cleansing from a name or reuse metadata from a different option or manual source", () => {
  const wash = candidate(cleanser);
  for (const product of [{...wash,option:"999mL"},{...wash,id:"unknown"},{...wash,matchSource:"manual" as const},{...wash,name:"different"}]) {
    expect(routineProductCategory(product)).toBeUndefined();
    expect(groupRoutineProducts([product])[0].key).toBe("unclassified");
    expect(groupRoutineProducts([product])[0].label).toBeUndefined();
  }
});

it("uses a supported explicit live catalog category even for an identity outside the frozen display set", () => {
  expect(routineProductCategory({...candidate(cleanser),id:"new-catalog",category:"cleanser"})).toBe("cleanser");
  expect(routineProductCategory({...candidate(cleanser),id:"new-catalog",category:undefined})).toBeUndefined();
});

it("reorders only a group's slots, preserving interleaving and every other product", () => {
  const full=["c1","s1","unknown","s2","c2"];
  expect(reorderRoutineSubset(full,["s2","s1"])).toEqual(["c1","s2","unknown","s1","c2"]);
  expect(reorderRoutineSubset(full,["s2","s2"])).toBe(full);
  expect(reorderRoutineSubset(full,["other","s1"])).toBe(full);
  expect(full).toEqual(["c1","s1","unknown","s2","c2"]);
});

it("sorts categories while retaining every product and the order within a category",()=>{
 const wash=candidate(cleanser),leave=candidate(serum),sun={...candidate(serum),id:"sun",category:"sunscreen" as const};
 const products=[sun,leave,wash,{...leave,id:"other",category:"serum" as const}];
 const groups=orderedRoutineGroups(products);
 expect(groups.flatMap(g=>g.products)).toEqual([wash,leave,products[3],sun]);
 expect(products.map(p=>p.id)).toEqual([sun.id,leave.id,wash.id,"other"]);
 expect(groups.map(g=>g.label)).toEqual(["클렌저","에센스/세럼/앰플","썬케어"]);
});

it("restores the category of an existing sheet product by exact identity", async () => {
  const {memberSheetCatalog} = await import("./memberSheetCatalog");
  const {byId} = await memberSheetCatalog();
  const id = "SHEET-SKINCARE-CRM-1289-246b066c506e7c7f";
  const {brand, name} = byId.get(id)!;
  const ampoule = {...candidate(serum), id, brand, name, option:""};
  expect(orderedRoutineGroups([ampoule], byId)[0].label).toBe("에센스/세럼/앰플");
  expect(orderedRoutineGroups([{...ampoule, option:"30mL"}], byId)[0].label).toBeUndefined();
});

it("shows the source cream and lotion types separately without changing their engine category", async () => {
  const {memberSheetCatalog} = await import("./memberSheetCatalog");
  const {byId} = await memberSheetCatalog();
  const lotionId = "SHEET-SKINCARE-CRM-1630-1939298b9b608651";
  const creamId = "SHEET-SKINCARE-CRM-0001-f6a12951a91dc2ce";
  const {brand, name} = byId.get(lotionId)!;
  const lotion = {...candidate(serum), id:lotionId, brand, name, option:"", category:"moisturizer" as const};
  const creamRow = byId.get(creamId)!;
  const cream = {...lotion, id:creamId, brand:creamRow.brand,name:creamRow.name};
  expect(orderedRoutineGroups([lotion,cream], byId).map(group=>group.label)).toEqual(["크림","로션"]);
  expect(routineProductCategory(lotion, byId)).toBe("moisturizer");
  expect(routineProductCategory(cream, byId)).toBe("moisturizer");
  expect(orderedRoutineGroups([{...lotion,name:"다른 로션"}], byId)[0].label).toBeUndefined();
  const legacyLotion = catalog.products.find(p=>p.id==="라운드랩-161508")!;
  expect(orderedRoutineGroups([candidate(legacyLotion)])[0].label).toBe("로션");
});

it('connects the exact registered Sister Ann sunscreen without classifying namesakes',()=>{
 const product:ProductCandidate={id:'found-bf925980690fe0749358f1b03e8cf213',brand:'씨스터앤',name:'에어핏 선크림',option:'50ml',matchSource:'catalog',evidenceStatus:'review_required'};
 expect(groupRoutineProducts([product])[0].label).toBe('썬케어');
 for(const mismatch of [{id:'manual-airfit'},{brand:'멜릭서'},{option:'100ml'},{matchSource:'manual' as const}]){
  expect(groupRoutineProducts([{...product,...mismatch}])[0].label).toBeUndefined();
 }
});

it('places new products by category while preserving all manually ordered existing products',()=>{
 const wash=candidate(cleanser),leave=candidate(serum),sun={...leave,id:'sun',category:'sunscreen' as const};
 expect(insertNewRoutineProducts([sun,leave,wash],[])).toEqual([wash,leave,sun]);
 expect(insertNewRoutineProducts([sun,leave,wash],[sun.id,leave.id])).toEqual([wash,sun,leave]);
 expect(insertNewRoutineProducts([sun,leave,wash],[sun.id,leave.id,wash.id])).toEqual([sun,leave,wash]);
});
