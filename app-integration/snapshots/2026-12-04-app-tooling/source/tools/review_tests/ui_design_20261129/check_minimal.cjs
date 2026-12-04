// Local member components with synthetic stores; no live account or engine.
const {chromium}=require(require('path').resolve(__dirname,'../../../frontend/node_modules/playwright'));
const fs=require('fs'),assert=require('node:assert/strict');
const out=process.argv[2];fs.mkdirSync(out,{recursive:true});
(async()=>{
 const browser=await chromium.launch();const report=[];
 try{
  for(const width of [360,390,430]){
   const context=await browser.newContext({viewport:{width,height:844},locale:'ko-KR',timezoneId:'Asia/Seoul',isMobile:true,hasTouch:true});
   const page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
   await page.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1'?route.continue():route.abort());
   await page.goto('http://127.0.0.1:5199/ui-design-review.html?state=plan');
   await page.getByRole('button',{name:'루틴 점검하기',exact:true}).click();
   await page.getByRole('button',{name:'현재 루틴 확인하고 점검',exact:true}).click();
   await page.getByRole('button',{name:'없어요',exact:true}).click();
   await page.getByRole('button',{name:'거품을 낸 뒤 힘주어 문질러요',exact:true}).click();
   await page.getByRole('button',{name:'얼굴 전체에 한 번',exact:true}).click();
   await page.getByRole('button',{name:'점검 저장',exact:true}).waitFor();
   assert.equal(await page.locator('img[src*="popo"],.poppy-companion').count(),0);
   const text=await page.locator('.member-kb').evaluate(element=>{
    const copy=element.cloneNode(true);copy.querySelectorAll('.kb-a11y-status').forEach(node=>node.remove());return copy.textContent;
   });
   const announcement=page.locator('.kb-a11y-status');
   assert.equal(await announcement.getAttribute('role'),'status');
   assert.equal(await announcement.evaluate(e=>getComputedStyle(e).clipPath),'inset(50%)');
   for(const forbidden of ['질문 한도','부담 한도','선택한 실행계획','안내를 정리했어요','fixture:condition','fixture:permission','합성 검토용 부담','답변을 반영했어요'])assert(!text.includes(forbidden),forbidden);
   for(const required of ['나중에 할 일','지금 하기 어려운 일','추가로 확인할 점','시작할 조건은 이 화면에서 확인할 수 없어요.'])assert(text.includes(required),required);
   assert(!(await page.getByText('세안할 때 힘주어 문지른다고 답했어요.',{exact:true}).count()));
   const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>document.documentElement.clientWidth);
   assert(!overflow);assert.equal(errors.length,0);
   await page.screenshot({path:`${out}/plan-${width}.png`,fullPage:true});
   await page.getByText('안내에 참고한 내용',{exact:true}).click();
   await page.getByText('세안할 때 힘주어 문지른다고 답했어요.',{exact:true}).waitFor({state:'visible'});
   await page.screenshot({path:`${out}/evidence-${width}.png`,fullPage:true});
   report.push({width,overflow,errors,characterAbsent:true,internalCopyAbsent:true,unresolvedVisible:true,evidenceExpandable:true});
   await context.close();
  }
  fs.writeFileSync(`${out}/minimal-report.json`,JSON.stringify(report,null,2));console.log(JSON.stringify(report));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
