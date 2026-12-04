import {describe,it,expect} from 'vitest';
import {distributeWeekly,localRoutineDate,scheduledOn,scheduleLabel,validateWeeklyPlan} from './weeklySchedule';
import {parseMirayPortfolioEnvelope,portfolioFromWorkspace,workspaceFromPortfolio} from './mirayPortfolio';
describe('declared weekly intentions',()=>{
 it('distributes exact event counts and uses Korean midnight',()=>{
  expect(distributeWeekly(3,'pm').pm).toEqual([1,3,5]);
  expect(distributeWeekly(6,'both')).toEqual({mode:'weekdays',am:[1,3,5],pm:[1,3,5]});
  for(const period of ['am','pm','both'] as const)for(let n=1;n<=(period==='both'?14:7);n++){
   const p=distributeWeekly(n,period);expect(p.am.length+p.pm.length).toBe(n);expect(validateWeeklyPlan(p)).toEqual(p);
  }
  const p=distributeWeekly(3,'pm');
  expect(localRoutineDate(new Date('2026-11-17T15:00:00Z')).weekday).toBe(3);
  expect(scheduledOn(p,'pm',new Date('2026-11-17T15:00:00Z'))).toBe(true);
  expect(scheduledOn(p,'pm',new Date('2026-11-18T15:00:00Z'))).toBe(false);
  expect(scheduleLabel(distributeWeekly(6,'both'))).toContain('주 6회');
 });
 it('roundtrips with frequency unknown and category preserved',()=>{
  const products=[{id:'a',name:'크림',brand:'브랜드',option:'50mL',evidenceStatus:'owner_verified' as const,matchSource:'catalog' as const,category:'moisturizer' as const}];
  const p=portfolioFromWorkspace(products,{a:'unknown'},{a:'both'},{am:['a'],pm:['a']},{},{a:distributeWeekly(3,'pm')});
  const restored=parseMirayPortfolioEnvelope({revision:2,portfolio:p}).portfolio;
  expect(restored.products[0].frequency).toBe('unknown');
  expect(workspaceFromPortfolio(restored).products[0].category).toBe('moisturizer');
  expect(workspaceFromPortfolio(restored).weeklyPlans).toEqual(p.weekly_plans);
 });
});

it('checks an exact catalog pair in either editing order and ignores manual lookalikes', async()=>{
 const {separateScheduleDays}=await import('./weeklySchedule');
 const ret={id:'PKG-20260815-015',name:'아이오페 레티놀 슈퍼 바운스 세럼',brand:'아이오페',option:'',evidenceStatus:'owner_verified' as const};
 const acid={id:'폴라초이스-245794',name:'폴라초이스 바하 리퀴드 엑스폴리언트 118ml 기획 (+ 바하 리퀴드 30ml)',brand:'폴라초이스',option:'',evidenceStatus:'review_required' as const};
 const days={mode:'weekdays' as const,am:[],pm:[1,4]};
 const plans={[ret.id]:days,[acid.id]:days};
 expect(separateScheduleDays(ret,[ret,acid],plans)).toMatchObject([{name:acid.name,days:[1,4]}]);
 expect(separateScheduleDays(acid,[ret,acid],plans)).toMatchObject([{name:ret.name,days:[1,4]}]);
 expect(separateScheduleDays({...ret,matchSource:'manual'},[ret,acid],plans)).toEqual([]);
});

it('matches catalog retinol, AHA and BHA pairs in either registration order', async()=>{
 const {catalogRecords}=await import('./canonicalCatalog');
 const roles=Object.fromEntries(Object.values(catalogRecords).filter(r=>r.scheduleRole).map(r=>[r.id,{...r.scheduleRole!,name:r.name}]));
 const {separateScheduleDays,moveOffConflictingDays}=await import('./weeklySchedule');
 const products = Object.entries(roles).map(([id,record])=>({
   id,name:record.name,role:record.role,brand:catalogRecords[id].brand,option:'',evidenceStatus:'review_required' as const,matchSource:'catalog' as const
 }));
 const plans=Object.fromEntries(products.map(p=>[p.id,{mode:'weekdays' as const,am:[1,4],pm:[]}]));
 for(const p of products){
   const expected=products.filter(other=>other.role!==p.role && other.name!==p.name).map(other=>other.id);
   expect(separateScheduleDays(p,products,plans).map(other=>other.id)).toEqual(expected);
 }
 const ret=products.find(p=>p.name.includes('0.3 크림'))!;
 expect(separateScheduleDays({...ret,provenanceHash:'bad'},products,plans)).toEqual([]);
 expect(separateScheduleDays({...ret,id:'SHEET-SKINCARE-CRM-0431-38a700e453d7c870'},products,plans)).toEqual([]);
 expect(separateScheduleDays({...ret,id:'이니스프리-232913'},products,plans)).toEqual([]);
 expect(moveOffConflictingDays({mode:'weekdays',am:[1,3],pm:[1,5]},new Set([1,2]))).toEqual({mode:'weekdays',am:[3,4],pm:[3,5]});
 expect(moveOffConflictingDays(plans[ret.id],new Set([1,2,3,4,5,6]))).toBeUndefined();
});
