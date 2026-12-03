import {expect,it} from 'vitest';
import {canonicalProductQuery,photoProductMatches} from './productSearchIdentity';
import {catalogRecords} from './canonicalCatalog';
const products=Object.values(catalogRecords).filter(p=>p.active);
it('maps an attested brand alias only at word boundaries',()=>{
 expect(canonicalProductQuery('Abib')).toBe('아비브');expect(canonicalProductQuery('ABIB 선크림')).toBe('아비브 선크림');
 expect(canonicalProductQuery('씨스터앤 썬크림')).toBe('씨스터앤 선크림');
 expect(canonicalProductQuery('Abibish')).toBe('Abibish');expect(canonicalProductQuery('unrelated')).toBe('unrelated');
});
it('uses the same aliases for local photo lookup, preserving distinct product identities',()=>{
 const matches=photoProductMatches(['Abib']);
 expect(matches.length).toBeGreaterThan(0);
 expect(matches.every(p=>p.brand==='아비브'&&catalogRecords[p.id].active)).toBe(true);
 const product=products.find(p=>p.name.includes('131 앰플'))!;
 expect(photoProductMatches([product.name]).map(p=>p.name)).toContain(product.name);
 expect(photoProductMatches(['크림','정제수','50ml'])).toEqual([]);
});
