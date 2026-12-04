import {expect,it} from 'vitest';
import {catalogRecords} from './canonicalCatalog';
import {memberSheetCatalog,sheetBrandMatches} from './memberSheetCatalog';
it('registers only active single records and resolves every saved version from the same catalog',async()=>{
 const {byId,byChoice,byBrand}=await memberSheetCatalog();
 expect(new Set([...byBrand.values()].flat())).toEqual(new Set(Object.values(catalogRecords).filter(r=>r.active).map(r=>r.id)));
 for(const [id,row] of Object.entries(catalogRecords)){
  expect(byId.get(id)?.version).toBe(row.version);
  expect(byId.get(id)?.name).toBe(row.name);
  if(row.origin==='sheet')expect(byChoice.get('s'+row.version.slice(0,16))).toBe(row.name);
 }
 const candidates=await sheetBrandMatches('토리든');
 for(const candidate of candidates){
   expect(candidate.registrationProduct?.name).toBe(catalogRecords[candidate.id].name);
   expect(catalogRecords[candidate.id].active).toBe(true);
   expect(candidate.evidenceStatus).toBe('review_required');
 }
});
