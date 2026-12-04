// Separate synthetic developer account; this script never deletes or resets a portfolio.
import {chromium} from 'playwright';
import {mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
const origin='http://127.0.0.1:62110';
const browser=await chromium.launch();
try{
 const page=await browser.newPage({viewport:{width:390,height:844}});
 await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
 const btn=name=>page.getByRole('button',{name,exact:true});
 await page.goto(origin+'/kb-app-development.html');
 await btn('개발 계정 A').click();
 await btn('테스트 화면 보기').waitFor();
 const setup=btn('빈 계정에 실제 제품 3종 검토 목록 불러오기');
 if(await setup.isEnabled()){
   // Existing review accounts must not be overwritten. The app checks emptiness.
   await setup.click();
   await page.waitForFunction(()=>!document.querySelector('aside button').disabled);
 }
 await btn('테스트 화면 보기').click();await btn('현재 상태로 루틴 점검').click();
 await page.getByRole('heading',{name:'평소 루틴부터 확인해요'}).waitFor();
 const confirm=btn('표시된 루틴이 평소 사용과 같아요');
 if(await confirm.isVisible()&&await confirm.isEnabled())await confirm.click();
 const concern=page.getByLabel('context.concern');await concern.waitFor();
 if(await concern.inputValue()==='recent_breakout'){
   await concern.selectOption('none');await page.waitForFunction(()=>document.querySelector('[aria-label="context.concern"]').value==='none'&&!document.querySelector('[aria-label="context.concern"]').disabled);
 }
 await concern.selectOption('recent_breakout');
 await page.waitForFunction(()=>document.querySelector('[aria-label="context.concern"]').value==='recent_breakout' && !document.querySelector('[aria-label="context.concern"]').disabled);
 const panel=page.getByRole('region',{name:'루틴 전체 점검'});
 await panel.getByRole('button',{name:'현재 루틴 확인',exact:true}).click();
 const text=async s=>await panel.getByText(s,{exact:false}).first().waitFor();
 await panel.getByText(/일반적인 루틴 조정보다|답변 수정/).first().waitFor();
 if(await panel.getByRole('button',{name:'둘 다 없어요'}).count()){
   await btn('둘 다 없어요').click();await btn('새 제품을 추가했어요').click();
 }else{
   await panel.getByText('답변 수정',{exact:true}).click();
   await panel.getByRole('combobox').first().selectOption('ordinary');
   const select=panel.getByRole('combobox').nth(1);
   if(await select.count())await select.selectOption('new');else await btn('새 제품을 추가했어요').click();
 }
 await text('이번에 추가한 제품과 시작한 시점');
 const outDir='../docs/launch_evidence/ledger/P3-A05-whole-routine-afa-20261117';
 await mkdir(outDir,{recursive:true});await panel.screenshot({path:outDir+'/new-product-result.png'});
 const details=panel.locator('details').filter({has:page.getByText('답변 수정',{exact:true})});
 if(!await details.evaluate(d=>d.open))await details.locator('summary').click();
 const change=panel.getByLabel(/트러블이 신경 쓰이기 시작한/);
 await change.selectOption('frequency');await text('횟수를 바꾼 제품만');
 assert.equal(await panel.getByText(/이번에 추가한 제품과 시작한/).count(),0);
 await change.selectOption('gear');await btn('그래요').click();await text('보호장비는 계속 착용');
 await change.selectOption('unknown');await text('영향을 줬는지는 확인되지 않았어요');
 assert.equal(await panel.getByLabel(/반복해서 쓸리거나/).count(),0);
 await panel.getByLabel(/일반적인 루틴 조정보다/).selectOption('exception');await text('일반적인 루틴 변경은 보류');
 console.log('PASS 390px loopback: confirmed uses → safety → recent change → new product; correction → frequency → gear/contact → unknown → safety hold.');
}finally{await browser.close()}
