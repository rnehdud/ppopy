const {chromium}=require(require('path').resolve(__dirname,'../../../frontend/node_modules/playwright'));
const port=process.env.PORT||'5199',dir=process.argv[2];
(async()=>{const b=await chromium.launch(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{});
const shot=async(w,h,state,name,fn,opts={})=>{const c=await b.newContext({viewport:{width:w,height:h},deviceScaleFactor:2,locale:'ko-KR',timezoneId:'Asia/Seoul',isMobile:true,hasTouch:true,reducedMotion:opts.rm?'reduce':'no-preference'});const p=await c.newPage();
 await p.goto(`http://127.0.0.1:${port}/ui-design-review.html?state=${state}`);await p.waitForTimeout(900);
 const nav=n=>p.getByRole('navigation',{name:'주요 화면'}).getByRole('button',{name:n});
 try{await fn(p,nav);await p.waitForTimeout(400);const o=await p.evaluate(()=>document.documentElement.scrollWidth>document.documentElement.clientWidth);
 await p.screenshot({path:`${dir}/${name}.png`,fullPage:!opts.viewport});console.log(name,o?'OVERFLOW':'ok');}catch(e){console.log(name,'FAILED',e.message.split('\n')[0]);}
 await c.close();};
await shot(360,800,'long','long-cosmetics-360',async(p,nav)=>nav('화장품').click());
await shot(360,800,'long','long-routine-360',async(p,nav)=>{await nav('루틴').click();await p.getByRole('tab',{name:'저녁'}).first().click();});
await shot(360,800,'long','long-home-360',async()=>{});
// keyboard approximation: visual viewport shrunk to what remains above an iPhone keyboard
await shot(390,470,'filled','keyboard-explore-390',async(p,nav)=>{await nav('탐색').click();await p.getByLabel('제품명 또는 브랜드').first().focus();await p.keyboard.type('독도');},{viewport:true});
await shot(390,470,'filled','keyboard-week-date-390',async(p,nav)=>{await nav('화장품').click();await p.locator('button[data-schedule-product]').nth(2).click();await p.getByRole('radio',{name:'요일 정하기'}).click();},{viewport:true});
// disabled / loading states
await shot(390,844,'filled','question-busy-390',async(p)=>{await p.locator('.miray-primary').first().click();await p.waitForTimeout(600);await p.getByRole('button',{name:'현재 루틴 확인하고 점검',exact:true}).click();await p.getByRole('button',{name:'없어요',exact:true}).click();await p.waitForTimeout(80);},{viewport:true});
await shot(390,844,'filled','reduced-motion-question-390',async(p)=>{await p.locator('.miray-primary').first().click();await p.waitForTimeout(600);await p.getByRole('button',{name:'현재 루틴 확인하고 점검',exact:true}).click();},{viewport:true,rm:true});
await shot(390,844,'filled','focus-visible-390',async(p,nav)=>{await nav('루틴').click();await p.keyboard.press('Tab');for(let i=0;i<6;i++)await p.keyboard.press('Tab');},{viewport:true});
await b.close();})();
