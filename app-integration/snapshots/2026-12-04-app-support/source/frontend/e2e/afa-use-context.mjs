// Run against an isolated loopback Vite proxy. Each scenario owns a fresh API store.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {mkdir, mkdtemp, writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import path from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {chromium} from "playwright";

const [origin, apiPort, outDir] = process.argv.slice(2);
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) && /^\d+$/.test(apiPort) && outDir);
const existing = await fetch("http://127.0.0.1:"+apiPort+"/api/kb-app/bootstrap").catch(()=>null);
assert(!existing,"Choose a free API port for the disposable comparison");
const root = path.resolve("..");
const directory = await mkdtemp(path.join(tmpdir(),"ppopy-use-context-"));
await mkdir(outDir,{recursive:true});
const ids = ["SYN-M","SYN-A","SYN-R"];
const [cream,acid,retinoid] = ["r1~evening","r2~evening","r3~evening"];
const pair = acid+","+retinoid;
const banks = [
  ["layered", {["pair:"+pair]:"sequential"}, ["method_B-G13_sequential",pair]],
  ["mixed_in_jar", {["pair:"+pair]:"container_mix"}, ["method_B-G04_container_mix",pair]],
  ["palm_mix", {["pair:"+pair]:"palm_mix"}, ["method_B-G04_palm_mix",pair]],
  ["cream_days", {days_target:cream, ["days:"+cream]:"3"}, ["review_actual_frequency",cream]],
  ["last_product_days", {days_target:retinoid, ["days:"+retinoid]:"1"}, ["review_actual_frequency",retinoid]],
  ["planned_but_unused", {days_target:acid, ["days:"+acid]:"0"}, ["review_unused_slot",acid]],
  ["cannot_compare_but_recalls_days", {days_target:"unknown", ["days:"+cream]:"4"}, ["review_actual_frequency",cream]],
  ["expired", {quality_product:"r2","quality_detail:r2":"expired"}, ["quality_hold","각질관리 패드"]],
  ["changed_texture", {quality_product:"r3","quality_detail:r3":"texture"}, ["quality_hold","레티노이드"]],
  ["old_only", {quality_product:"r2","quality_detail:r2":"old"}, []],
  ["stored_then_layered", {quality_product:"r2","quality_detail:r2":"old",["pair:"+pair]:"sequential"},
    ["method_B-G13_sequential",pair]],
  ["stored_then_changed_days", {quality_product:"r2","quality_detail:r2":"old",days_target:retinoid,
    ["days:"+retinoid]:"1"}, ["review_actual_frequency",retinoid]],
  ["uncertain_storage", {quality_product:"r2","quality_detail:r2":"unknown"}, ["quality_unresolved",""]],
  ["separate", {}, []],
  ["separate_instructions", {["pair:"+pair]:"sequential",["label:"+pair+":sequential"]:"special"}, ["method_guard","별도 지시"]],
];

async function seed(page) {
  return page.evaluate(async ({ids})=>{
    const base="/api/kb-app/";
    const csrf=(await (await fetch(base+"bootstrap")).json()).csrf;
    const headers={"Content-Type":"application/json","X-KB-Token":csrf};
    async function api(route,payload){
      const response=await fetch(base+route,{method:"POST",headers,body:JSON.stringify(payload)});
      const data=await response.json();
      if(!response.ok) throw Error(route+" "+JSON.stringify(data));
      return data;
    }
    headers["X-Dev-Session"]=(await api("login",{account:"developer-a"})).token;
    const current=await api("portfolio/read",{});
    if(current.revision!==0)throw Error("Use an empty disposable account");
    const catalog=(await (await fetch(base+"catalog",{headers})).json()).products;
    const today=new Intl.DateTimeFormat("en-US",{weekday:"short",timeZone:"Asia/Seoul"}).format(new Date());
    const weekday=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].indexOf(today)+1;
    const twice=[weekday,(weekday+2)%7+1].sort((a,b)=>a-b);
    const weekly_plans=Object.fromEntries(ids.map((k,i)=>[k,{mode:i?"weekdays":"daily",am:[],pm:i?twice:[1,2,3,4,5,6,7]}]));
    const portfolio={version:"1.3.0",morning_water_only:false,weekly_plans,periods:{am:[],pm:ids},
      products:ids.map(id=>({id,name:catalog.find(p=>p.id===id).name,brand:"",option:"",category:null,frequency:"unknown",
        match_source:"catalog",evidence_status:"review_required",depletion_status:"not_tracking",source_url:null,provenance_hash:null}))};
    await api("portfolio/save",{expectedRevision:0,portfolio});
    return portfolio;
  },{ids});
}
async function verify(page, name, bank, policy, expected) {
  const panel=page.getByRole("region",{name:"루틴 전체 점검"});
  await panel.getByLabel("개발 비교 방식").selectOption(policy);
  async function act(button,route) {
    const [res]=await Promise.all([page.waitForResponse(r=>r.url().endsWith("/afa/whole/"+route)),button.click()]);
    const data=await res.json();assert(res.ok(),JSON.stringify(data));return data;
  }
  let result=await act(panel.getByRole("button",{name:"현재 루틴 확인",exact:true}),"open");
  const trace=[];
  while(result.question) {
    const q=result.question;
    const val=bank[q.id] ?? (["quality_product","days_target"].includes(q.id)?"none":q.id.startsWith("days:")?(q.id.endsWith(cream)?"7":"2"):
      q.id.startsWith("pair:")?"apart":q.id.startsWith("label:")?"ordinary":undefined);
    assert(q.choices[val],name+" "+q.id+" "+val);assert(trace.length<4);
    trace.push([q.id,val]);
    result=await act(panel.getByRole("button",{name:q.choices[val],exact:true}),"answer");
  }
  await panel.getByRole("heading",{name:"확인한 내용"}).waitFor();
  for(const d of result.decisions)await panel.getByText(d.text,{exact:true}).waitFor();
  const shown=await panel.innerText();
  const got=result.decisions.map(d=>[d.id,d.target]);
  const isHold=expected[0]?.startsWith("quality_")||expected[0]==="method_guard";
  const matched=isHold?(!got.length&&result.reason===expected[0]&&shown.includes(expected[1])):
    JSON.stringify(got)===JSON.stringify(expected.length?[expected]:[])&&(!expected.length?!result.reason.startsWith("quality_"):true);
  if(!matched)assert(!got.length&&!result.reason.startsWith("quality_"),"Unexpected guidance: "+name);
  if(["layered","expired","last_product_days"].includes(name))await panel.screenshot({path:path.join(outDir,name+"-"+policy+".png")});
  if(name==="expired"){
    const saved=await act(panel.getByRole("button",{name:"이 점검 저장",exact:true}),"save");assert(saved.saved);
    await panel.getByText("답변 수정",{exact:true}).click();
    const select=panel.getByLabel(/사용기한이나 개봉 후 기간/);
    const [res]=await Promise.all([page.waitForResponse(r=>r.url().endsWith("/afa/whole/correct")),select.selectOption("none")]);
    const corrected=await res.json();assert(res.ok()&&corrected.question&&!corrected.controls.some(q=>q.id.startsWith("quality_detail:")));
    assert(!corrected.withheld.some(t=>t.includes("사용 방법 변경은 보류")));
    const history=page.getByRole("button",{name:"저장한 KB 점검 불러오기",exact:true});
    await history.click();
    const records=page.getByRole("button",{name:/^현재 루틴 점검 ·/});
    await records.first().waitFor();
    await records.first().click();
    const archived=page.getByRole("article",{name:"저장한 현재 루틴 점검"});
    await archived.getByText(result.withheld[0],{exact:true}).waitFor();
  }
  return {trace, actions:got, guidance:result.decisions.map(d=>d.text),reason:result.reason,holds:result.withheld,matched};
}
const browser=await chromium.launch();
const results=[];
try{
  for(const [name,bank,expected] of banks){
    const server=spawn(process.env.PPOPY_PYTHON || "python3",["-m","skin_engine.kb_preview.app_server","--afa","--port",apiPort,
      "--frontend-port",new URL(origin).port,"--directory",path.join(directory,name)],{cwd:root,stdio:["ignore","ignore","inherit"]});
    const closed=once(server,"exit");
    const page=await browser.newPage({viewport:{width:390,height:844}});
    try{
      let ready=false;
      for(let i=0;i<100&&!ready;i++){
        if(server.exitCode!==null)throw Error("API process exited");
        try{ready=(await fetch("http://127.0.0.1:"+apiPort+"/api/kb-app/bootstrap")).ok}catch{}
        if(!ready)await delay(100);
      }
      assert(ready);
      await page.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      await page.goto(origin+"/kb-app-development.html");
      const plan=await seed(page);
      const btn=text=>page.getByRole("button",{name:text,exact:true});
      await btn("개발 계정 A").click();await btn("테스트 화면 보기").click();await btn("루틴 점검하기").click();
      const confirm=btn("표시된 루틴이 평소 사용과 같아요");
      await confirm.waitFor();if(await confirm.isEnabled())await confirm.click();
      for(const field of ["discomfort","concern"]){
        const el=page.getByLabel("context."+field);await el.waitFor();
        if(await el.inputValue()!=="none"){
          await Promise.all([page.waitForResponse(r=>r.url().endsWith("/onboarding/edit")),el.selectOption("none")]);
          await page.waitForFunction(f=>{const s=document.querySelector('[aria-label="context.'+f+'"]');return s&&!s.disabled&&s.value==="none"},field);
        }
      }
      const row={name, bank, expected};
      for(const policy of ["fixed","adaptive"])row[policy]=await verify(page,name,bank,policy,expected);
      results.push(row);await writeFile(path.join(outDir,"browser.json"),JSON.stringify({plan,budget:4,results},null,2)+"\n");
      console.log(name,...["fixed","adaptive"].map(k=>[row[k].matched,row[k].trace.length]));
    }finally{await page.close();server.kill();await closed}
  }
}finally{await browser.close()}
