import {createRequire} from 'node:module';
import {mkdir,writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const root=resolve(import.meta.dirname,'../..');
const require=createRequire(resolve(root,'frontend/package.json'));
const {chromium}=require('@playwright/test');
const AxeBuilder=require('@axe-core/playwright').default;
const output=resolve(root,'output/poppy_independent');
await mkdir(output,{recursive:true});
const browser=await chromium.launch({headless:true});
const context=await browser.newContext({viewport:{width:1440,height:1100}});
const page=await context.newPage();
const failures=[],consoleErrors=[],network=[],accessibility=[];
page.on('pageerror',e=>consoleErrors.push(String(e)));
page.on('console',m=>{if(m.type()==='error')consoleErrors.push(m.text());});
page.on('request',r=>network.push({url:r.url(),method:r.method()}));
await page.route('**/*',r=>new URL(r.request().url()).origin==='http://127.0.0.1:5198'?r.continue():r.abort());
const check=(condition,message)=>{if(!condition)failures.push(message);};
let layouts=0;
const views=[...['home','products','question','result'].map(screen=>({screen,state:'normal'})),...['empty','confirm','loading','error'].map(state=>({screen:'products',state})),...['hold','blocked'].map(state=>({screen:'result',state}))];
for(const theme of ['warm','clear'])for(const v of views){
  for(const width of [320,390,430])for(const fontPercent of [100,200]){
    await page.setViewportSize({width,height:1000});
    await page.goto(`http://127.0.0.1:5198/?theme=${theme}&screen=${v.screen}&state=${v.state}`);
    if(fontPercent===200)await page.evaluate(()=>document.documentElement.style.fontSize='32px');
    const overflow=await page.evaluate(()=>({document:document.documentElement.scrollWidth>innerWidth+1,phone:document.querySelector('.phone').scrollWidth>document.querySelector('.phone').clientWidth+1,clip:[...document.querySelectorAll('.app-content button,.app-content h2,.app-content p,.app-tabs button')].filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>e.textContent.slice(0,70))}));
    check(!overflow.document&&!overflow.phone&&!overflow.clip.length,`Overflow ${theme}/${v.screen}/${v.state}/${width}/${fontPercent}: ${JSON.stringify(overflow)}`);
    layouts++;
  }
  await page.setViewportSize({width:1440,height:1100});
  await page.goto(`http://127.0.0.1:5198/?theme=${theme}&screen=${v.screen}&state=${v.state}`);
  const axe=await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21a','wcag21aa']).analyze();
  accessibility.push({theme,...v,violations:axe.violations.map(x=>({id:x.id,impact:x.impact,nodes:x.nodes.length}))});
  check(!axe.violations.length,`Accessibility ${theme}/${v.screen}/${v.state}: ${axe.violations.map(x=>x.id)}`);
  await page.locator('.phone').screenshot({path:resolve(output,`${theme}-${v.screen}-${v.state}.png`)});
}
await page.goto('http://127.0.0.1:5198/?view=compare');
await page.screenshot({path:resolve(output,'comparison-home.png'),fullPage:true});
await page.goto('http://127.0.0.1:5198/?view=compare&screen=result');
await page.screenshot({path:resolve(output,'comparison-result.png'),fullPage:true});
await page.goto('http://127.0.0.1:5198/posters.html');
const posterAxe=await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21a','wcag21aa']).analyze();
check(!posterAxe.violations.length,`Poster accessibility: ${posterAxe.violations.map(v=>v.id)}`);
for(let i=1;i<=2;i++)await page.locator(`#poster-0${i}`).screenshot({path:resolve(output,`content-0${i}.png`)});
await page.screenshot({path:resolve(output,'content-board.png'),fullPage:true});
for(const width of [320,390,430])for(const fontPercent of [100,200]){
  await page.setViewportSize({width,height:1000});
  await page.goto('http://127.0.0.1:5198/posters.html');
  if(fontPercent===200)await page.evaluate(()=>document.documentElement.style.fontSize='32px');
  check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),`Poster reflow ${width}/${fontPercent}`);
}
await page.setViewportSize({width:1440,height:1100});
for(const discomfort of ['none_reported','unknown','user_refused']){
  await page.goto('http://127.0.0.1:5198/?screen=question');
  await page.locator('[data-question=concern_presence][data-answer=reported]').click();
  await page.locator(`[data-question=discomfort_presence][data-answer=${discomfort}]`).click();
  check(await page.getByRole('heading',{name:'입력 내용을 확인해요'}).count()===1,`Question branching ${discomfort}`);
  check(await page.getByText('어떤 불편감이 있었나요?',{exact:true}).count()===0,`Unrequested detail ${discomfort}`);
  const text=await page.locator('.question-review').innerText();
  check(text.includes({none_reported:'없었어요',unknown:'잘 모르겠어요',user_refused:'답하지 않을게요'}[discomfort]),`Answer preserved ${discomfort}`);
  await page.locator('[data-action=q-finish]').click();
  check(await page.locator('[data-section=ingredient_plan]').count()===0,`Question created a recommendation ${discomfort}`);
}
await page.goto('http://127.0.0.1:5198/?screen=question');
await page.locator('[data-question=concern_presence][data-answer=none_reported]').click();
await page.locator('[data-question=discomfort_presence][data-answer=reported]').click();
check(await page.locator('[data-action=q-next]').isDisabled(),'Details empty must not continue');
await page.locator('[data-question=discomfort_types][data-answer=tightness]').click();
await page.locator('[data-action=q-next]').click();
check((await page.locator('.question-review').innerText()).includes('当')===false,'Korean-only presentation');
check((await page.locator('.question-review').innerText()).includes('당김'),'Selected detail preserved');
for(const scenario of ['keep','adjust']){
  await page.goto(`http://127.0.0.1:5198/?screen=result&scenario=${scenario}`);
  check(await page.locator('[data-section=ingredient_plan] li').count()===6,`Full six ingredients ${scenario}`);
  check((await page.locator('[data-section=unmet_gaps]').innerText()).includes('정확한 농도'),`Uncertainty visible ${scenario}`);
}
await page.goto('http://127.0.0.1:5198/?screen=result&scenario=hold');
check(await page.locator('[data-section=ingredient_plan]').count()===0,'Abstention must have no recommendation');
check(await page.getByRole('heading',{name:'지금 정보로는 판단을 보류해요'}).count()===1,'Hold visible');
await page.goto('http://127.0.0.1:5198/');
await page.locator('#demo').click();
check(await page.locator('[data-case]').count()===3,'Three demo cases');
await page.locator('[data-case=adjust]').click();
check((await page.locator('[data-section=aggravating_factors]').innerText()).includes('세안'),'Adjustment case evidence');
await page.goto('http://127.0.0.1:5198/?state=error');
await page.locator('[data-action=read-example]').click();
check((await page.locator('.inline-status').innerText()).includes('실제 계정 데이터는 조회하지'),'Explicit recovery remains synthetic');
await page.goto('http://127.0.0.1:5198/');
await page.keyboard.press('Tab');
check(await page.evaluate(()=>document.activeElement.classList.contains('skip')),'Keyboard skip target');
const storage=await page.evaluate(()=>({local:localStorage.length,session:sessionStorage.length,cookie:document.cookie}));
check(storage.local===0&&storage.session===0&&storage.cookie==='','No local persistent user data');
check(network.every(r=>r.method==='GET'&&new URL(r.url).origin==='http://127.0.0.1:5198'),'Local GET only');
check(consoleErrors.length===0,`Browser errors: ${consoleErrors.join('; ')}`);
const report={checkedDate:'2026-10-09',scope:'isolated synthetic design prototype',layoutChecks:layouts,axeScreens:accessibility.length,accessibility,posters:{count:2,layoutChecks:6,axePages:1,violations:posterAxe.violations.map(v=>v.id)},flows:['question_none','question_unknown','question_refused','conditional_details','keep_complete_palette','adjust_complete_palette','hold_no_recommendation','three_case_demo','explicit_synthetic_recovery','keyboard_skip'],storage,network:{requests:network.length,methods:[...new Set(network.map(r=>r.method))],origins:[...new Set(network.map(r=>new URL(r.url).origin))]},consoleErrors,failures,result:failures.length?'FAIL':'PASS',limits:['Chromium desktop automation only; no VoiceOver or physical iPhone test','200% CSS font sizing verifies reflow; OS text scaling remains untested','Fixed fixtures do not validate customer outcomes or production integrations']};
await writeFile(resolve(output,'verification.json'),JSON.stringify(report,null,2)+'\n');
await browser.close();
console.log(JSON.stringify({result:report.result,layoutChecks:layouts,axeScreens:accessibility.length,failures},null,2));
if(failures.length)process.exitCode=1;
