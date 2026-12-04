import {expect,it} from 'vitest';
import {productPresentation,productNamePresentation} from './productPresentation';
import {catalogRecords} from './canonicalCatalog';

it('uses the stored single name consistently for every exact historical label',()=>{
  for(const row of Object.values(catalogRecords).filter(r=>r.active))for(const old of row.originalNames){
    const product={id:row.id,name:old,brand:row.brand,option:row.option,matchSource:'catalog' as const,evidenceStatus:'review_required' as const};
    const before=JSON.stringify(product);
    expect(productPresentation(product).name).toBe(row.name);
    expect(JSON.stringify(product)).toBe(before);
    expect(row.name).not.toContain('기획');
  }
});
it('does not rewrite unknown manual labels, mixed sets, formulas or SPF from a regex',()=>{
  for(const name of ['임의 크림 50ml 기획 (+10ml)','토너+크림 세트','나이아신아마이드 10% + 징크 1%','SPF50+ 40ml'])
    expect(productNamePresentation(name)).toEqual({name,originalName:null});
});
it('resolves an evidenced original sales label without deleting its provenance',()=>{
 const row=catalogRecords['토리든-258297'];
 expect(productNamePresentation(row.originalNames[0])).toEqual({name:'토리든 다이브인 저분자 히알루론산 세럼 50ml',originalName:row.originalNames[0]});
});
it('keeps ambiguous historical offers out of current registration',()=>{
 const row=catalogRecords['SHEET-CLEANSER-CLN-0408-d3640d178c0e13fd'];
 expect(row.active).toBe(false);
 expect(row.originalNames[0]).toContain('기획');
 expect(row.name).toContain('단품 확인 필요');
});
it('preserves real product terms and unambiguous options',()=>{
 for(const id of ['SHEET-SKINCARE-CRM-0662-864061515962984e','SHEET-SUNSCREEN-SUN-0209-6ec653c45b13cd09']){
   expect(catalogRecords[id].active).toBe(true);
   expect(catalogRecords[id].name).toContain('+');
 }
 const p={id:'manual',name:'크림',brand:'브랜드',option:'21호 · 50mL',evidenceStatus:'review_required' as const};
 expect(productPresentation(p).subtitle).toBe('브랜드 21호 50mL');
});
