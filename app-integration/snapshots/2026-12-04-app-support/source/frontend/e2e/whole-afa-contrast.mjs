// Run against a disposable loopback AFA store. Never replace a populated account.
import assert from 'node:assert/strict';
import {writeFile} from 'node:fs/promises';
import {chromium} from 'playwright';
const [origin,version,file,mode]=process.argv.slice(2);
const holdOnly=mode==='hold-on-seeded-disposable-store';
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) && ['before','after'].includes(version) && file);
const browser=await chromium.launch(),results=[];
try {
 for(const [account,n] of [['developer-a',3],['developer-b',12]].slice(0,holdOnly?1:2)){
  const page=await browser.newPage({viewport:{width:390,height:844}});page.setDefaultTimeout(9000);
  await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
  await page.goto(origin+'/kb-app-development.html');
  if(!holdOnly)await page.evaluate(async({account,n})=>{
   const api='/api/kb-app/',h={'Content-Type':'application/json','X-KB-Token':(await(await fetch(api+'bootstrap')).json()).csrf};
   async function call(k,body){const r=await fetch(api+k,{method:'POST',headers:h,body:JSON.stringify(body)});if(!r.ok)throw Error(k+':'+r.status);return r.json()}
   h['X-Dev-Session']=(await call('login',{account})).token;
   const current=await call('portfolio/read',{});if(current.revision!==0)throw Error('Use an empty disposable store');
   const catalog=(await(await fetch(api+'catalog',{headers:h})).json()).products;
   const ids=['CLN-0001','official-lead-celimax-52',...catalog.filter(p=>p.id!=='CLN-0001'&&p.roles.includes('cleanser')).slice(0,n-3).map(p=>p.id),'official-lead-celimax-65'];
   await call('portfolio/save',{expectedRevision:0,portfolio:{version:'1.2.0',products:ids.map(id=>({id,name:catalog.find(p=>p.id===id).name,frequency:'7',brand:'',option:'',match_source:'catalog',evidence_status:'review_required',depletion_status:'not_tracking',source_url:null,provenance_hash:null})),periods:{am:ids,pm:ids.slice(0,2)}}});
  },{account,n});
  const btn=name=>page.getByRole('button',{name,exact:true});
  await btn('개발 계정 '+(n===3?'A':'B')).click();await btn('테스트 화면 보기').click();await btn('현재 상태로 루틴 점검').click();
  await page.getByRole('heading',{name:'평소 루틴부터 확인해요'}).waitFor();
  const confirm=btn('표시된 루틴이 평소 사용과 같아요');if(await confirm.isVisible() && await confirm.isEnabled())await confirm.click();
  for(const field of ['discomfort','concern']){
   const sel=page.getByLabel('context.'+field); await sel.waitFor();
   const value=holdOnly?(field==='discomfort'?'current':'dryness'):'none';if(await sel.inputValue()!==value){await Promise.all([page.waitForResponse(r=>r.url().endsWith('/onboarding/edit')),sel.selectOption(value)]);await page.waitForFunction(([f,v])=>{const s=document.querySelector('[aria-label="context.'+f+'"]');return s && !s.disabled && s.value===v},[field,value])}
  }
  const panel=page.getByRole('region',{name:'루틴 전체 점검'});
  async function act(button,op){const [r]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/afa/whole/'+op)),button.click()]);assert(r.ok());return r.json()}
  let out=await act(panel.getByRole('button',{name:'현재 루틴 확인',exact:true}),'open');
  const qlog=[],bank={safety:'ordinary','sun.outdoor_time':'prolonged','sun.reapplication':'none','context.ordinary_sunscreen':'ordinary'};
  while(out.question){const q=out.question,v=bank[q.id.split('|').pop()];assert(v && q.choices[v]);qlog.push([q.id,q.text,q.choices[v]]);out=await act(panel.getByRole('button',{name:q.choices[v],exact:true}),'answer')}
  await panel.getByRole('heading',{name:'확인한 내용'}).waitFor();
  assert.equal(qlog.length,holdOnly?(version==='before'?1:0):(version==='before'?0:3));
  assert.equal(out.decisions.some(d=>d.id==='reapply_after_outdoor_time'),!holdOnly&&version==='after');
  for(const d of out.decisions)await panel.getByText(d.text,{exact:true}).waitFor();
  results.push({n,questions:qlog,shown:await panel.innerText(),actions:out.decisions.map(d=>[d.target,d.id]),version:out.policy});
  if(!holdOnly && version==='after'){
   const snapshot=await act(panel.getByRole('button',{name:'이 점검 저장',exact:true}),'save');
   assert(snapshot.saved);
   await panel.getByRole('button',{name:'저장했어요'}).waitFor();
   await panel.getByText('답변 수정',{exact:true}).click();
   const correction=panel.getByLabel(qlog[0][1],{exact:false});
   const [response]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/afa/whole/correct')),correction.selectOption('none')]);
   const fixed=await response.json();assert(response.ok()&&!fixed.question&&!fixed.decisions.length);
   await panel.getByText('현재 확인한 정보에서 바로 바꿀 사용 방법은 정해지지 않았어요.').waitFor();
   await btn('저장한 KB 점검 불러오기').click();
   await page.getByRole('button',{name:/^현재 루틴 점검 ·/}).click();
   const history=page.getByRole('article',{name:'저장한 현재 루틴 점검'});
   await history.getByText(out.decisions[0].text,{exact:true}).waitFor();
   await history.getByText('그때의 답변').click();
   await history.getByText(/오래 야외에 있어요/).waitFor();
   results.at(-1).reopened=true;
   results.at(-1).corrected={outdoor:'none',question:fixed.question,actions:fixed.decisions,shown:await panel.innerText()};
  }
  await page.close()
 }
 await writeFile(file,JSON.stringify(results,null,2)+'\n');console.log('PASS',version,results.map(x=>[x.n,x.questions.length,x.actions]));
}finally{await browser.close()}
