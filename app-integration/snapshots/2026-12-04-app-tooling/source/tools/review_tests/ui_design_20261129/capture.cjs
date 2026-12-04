// Usage: node capture.cjs <outdir> [widths=390] [only=name,name]
const {chromium}=require(require('path').resolve(__dirname,'../../../frontend/node_modules/playwright'));
const fs=require('fs'),path=require('path');
const out=process.argv[2];const widths=(process.argv[3]||'390').split(',').map(Number);const only=process.argv[4]?process.argv[4].split(','):null;
const URL='http://127.0.0.1:'+(process.env.PORT||'5199')+'/ui-design-review.html';
fs.mkdirSync(out,{recursive:true});
(async()=>{
const browser=await chromium.launch(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{});
const report=[];
for(const w of widths){
 const ctx=await browser.newContext({viewport:{width:w,height:844},deviceScaleFactor:2,locale:'ko-KR',timezoneId:'Asia/Seoul',hasTouch:true,isMobile:true});
 const page=await ctx.newPage();page.setDefaultTimeout(6000);
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 const nav=n=>page.getByRole('navigation',{name:'주요 화면'}).getByRole('button',{name:n});
 const btn=(n,exact=true)=>page.getByRole('button',{name:n,exact});
 async function snap(name,full=true){
  if(only&&!only.includes(name))return;
  await page.waitForTimeout(350);
  const f=path.join(out,`${name}-${w}.png`);await page.screenshot({path:f,fullPage:full});
  const m=await page.evaluate(()=>({sw:document.documentElement.scrollWidth,cw:document.documentElement.clientWidth}));
  report.push({name,w,overflow:m.sw>m.cw,errors:[...errors]});
 }
 async function go(state='filled'){await page.goto(URL+'?state='+state);await page.waitForTimeout(900);}
 const steps=[
  ['home',async()=>{await go();}],
  ['cosmetics',async()=>{await go();await nav('화장품').click();}],
  ['schedule-editor',async()=>{await go();await nav('화장품').click();await page.locator('button[data-schedule-product]').first().click();}],
  ['routine-am',async()=>{await go();await nav('루틴').click();}],
  ['routine-pm',async()=>{await go();await nav('루틴').click();await page.getByRole('tab',{name:'저녁'}).first().click();}],
  ['routine-week',async()=>{await go();await nav('루틴').click();await btn('주간 계획').click();}],
  ['review-start',async()=>{await go();await nav('홈').click();await page.locator('.miray-primary').first().click();await page.waitForTimeout(700);}],
  ['review-context',async()=>{await go();await page.locator('.miray-primary').first().click();await page.waitForTimeout(700);await btn('현재 루틴 확인하고 점검').click();}],
  ['review-question',async()=>{await go();await page.locator('.miray-primary').first().click();await page.waitForTimeout(700);await btn('현재 루틴 확인하고 점검').click();await btn('없어요').click();await page.waitForTimeout(400);if(await btn('현재 루틴 확인하고 점검').isVisible().catch(()=>false))await btn('현재 루틴 확인하고 점검').click();await page.waitForTimeout(500);}],
  ['review-result',async()=>{await go();await page.locator('.miray-primary').first().click();await page.waitForTimeout(700);await btn('현재 루틴 확인하고 점검').click();await btn('없어요').click();await page.waitForTimeout(400);if(await btn('현재 루틴 확인하고 점검').isVisible().catch(()=>false))await btn('현재 루틴 확인하고 점검').click();await page.waitForTimeout(500);await page.locator('.kb-conversation-options button').first().click();await page.waitForTimeout(500);await page.locator('.kb-conversation-options button').nth(1).click();await page.waitForTimeout(500);}],
  ['review-saved',async()=>{await go();await page.locator('.miray-primary').first().click();await page.waitForTimeout(700);await btn('현재 루틴 확인하고 점검').click();await btn('없어요').click();await page.waitForTimeout(400);if(await btn('현재 루틴 확인하고 점검').isVisible().catch(()=>false))await btn('현재 루틴 확인하고 점검').click();await page.waitForTimeout(500);await page.locator('.kb-conversation-options button').first().click();await page.waitForTimeout(500);await page.locator('.kb-conversation-options button').nth(1).click();await page.waitForTimeout(500);await btn('점검 저장').click();await page.waitForTimeout(500);}],
  ['history',async()=>{await go();await page.locator('.miray-primary').first().click();await page.waitForTimeout(700);await btn('저장한 점검 보기').click();await page.waitForTimeout(500);}],
  ['explore',async()=>{await go();await nav('탐색').click();}],
  ['explore-search',async()=>{await go();await nav('탐색').click();const s=page.getByLabel('제품명 또는 브랜드').first();await s.fill('라운드랩');await s.press('Enter');await page.waitForTimeout(700);}],
  ['explore-detail',async()=>{await go();await nav('탐색').click();const s=page.getByLabel('제품명 또는 브랜드').first();await s.fill('독도 로션');await s.press('Enter');await page.waitForTimeout(700);await page.locator('.miray-explore-result').first().click();await page.waitForTimeout(500);}],
  ['routine-week-pm',async()=>{await go();await nav('루틴').click();await btn('주간 계획').click();await page.getByRole('tab',{name:'저녁'}).first().click();}],
  ['routine-edit',async()=>{await go();await nav('루틴').click();await btn('아침 루틴 수정').click();}],
  ['empty-home',async()=>{await go('empty');}],
  ['empty-cosmetics',async()=>{await go('empty');await nav('화장품').click();}],
  ['error-home',async()=>{await go('error');}],
  ['loading-home',async()=>{await go('loading');}],
 ];
 for(const [name,fn] of steps){
  if(only&&!only.includes(name))continue;
  errors.length=0;
  try{await fn();await snap(name);}catch(e){report.push({name,w,failed:String(e.message).split('\n')[0]});}
 }
 await ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(report,null,1));
console.log(report.map(r=>`${r.name}-${r.w}: ${r.failed?'FAILED '+r.failed:(r.overflow?'OVERFLOW ':'ok')+(r.errors?.length?' ERR '+r.errors.join('|'):'')}`).join('\n'));
})();
