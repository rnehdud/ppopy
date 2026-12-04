const {chromium}=require(require('path').resolve(__dirname,'../../../frontend/node_modules/playwright'));
(async()=>{const b=await chromium.launch(process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{});const out=[];
for(const w of [360,390,430]){const c=await b.newContext({viewport:{width:w,height:740},deviceScaleFactor:2,locale:'ko-KR',timezoneId:'Asia/Seoul',isMobile:true,hasTouch:true});const p=await c.newPage();
 const go=async()=>{await p.goto('http://127.0.0.1:5199/ui-design-review.html');await p.waitForTimeout(800);};
 const nav=n=>p.getByRole('navigation',{name:'주요 화면'}).getByRole('button',{name:n});
 for(const tab of ['홈','화장품','루틴','탐색']){await go();await nav(tab).click();await p.waitForTimeout(300);
  await p.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight));await p.waitForTimeout(300);
  const r=await p.evaluate(()=>{const nav=document.querySelector('.miray-tabs').getBoundingClientRect();const btns=[...document.querySelectorAll('main:not([hidden]) button')].filter(b=>b.offsetParent);const last=btns.at(-1).getBoundingClientRect();return {navTop:nav.top,lastBottom:last.bottom,lastText:btns.at(-1).textContent.trim().slice(0,20)}});
  out.push({w,tab,...r,clear:r.lastBottom<=r.navTop});
  await p.screenshot({path:`after/bottom-${tab}-${w}.png`});}
 await c.close();}
console.log(out.map(o=>`${o.w} ${o.tab}: last "${o.lastText}" bottom ${o.lastBottom.toFixed(0)} navTop ${o.navTop.toFixed(0)} ${o.clear?'CLEAR':'OVERLAP'}`).join('\n'));await b.close();})();
