import {useRef,useState} from 'react';
type Row=Record<string,any>;

export function WholeRoutineResult({result}:{result:Row}){
 return <div>{result.decisions.map((decision:Row,index:number)=><article key={index}>
  <small>{decision.target?.split(',').map((id:string)=>result.names[id]).filter(Boolean).join(' / ')}</small><p>{decision.text}</p>
  <details><summary>판단 근거</summary>{decision.card} · {decision.evidence.join(', ')}</details>
 </article>)}{result.withheld.map((text:string)=><p key={text}>{text}</p>)}</div>
}

export default function WholeRoutineReview({revision,request}:{revision:number;request:(route:string,data:Row)=>Promise<any>}){
 const [out,setOut]=useState<Row|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [saved,setSaved]=useState(false);
 const [policy,setPolicy]=useState("adaptive");
 const lock=useRef(false);
 async function run(action:string,question?:string,value?:string){
   if(lock.current)return;
   lock.current=true;setBusy(true);setError('');
   try{
     const response=await request('afa/whole/'+action,{routine_policy:policy,draft_revision:revision,binding:out?.binding,revision:out?.revision,request_id:crypto.randomUUID(),question,value});
     if(action==='save')setSaved(true);
     else {setOut(response);setSaved(false)}
   }catch(e){setError(String(e))}finally{lock.current=false;setBusy(false)}
 }
 return <section className="kb-panel" aria-label="루틴 전체 점검"><h2>내 루틴 함께 살펴보기</h2>
 <label>개발 비교 방식 <select value={policy} disabled={busy} onChange={e=>{setPolicy(e.target.value);setOut(null);setSaved(false);setError('');}}>
 <option value="adaptive">답에 따라 질문 선택</option><option value="fixed">고정 순서</option></select></label>
 {!out&&<button className="kb-primary" disabled={busy} onClick={()=>run('open')}>현재 루틴 확인</button>}
 {out?.question&&<>{out.decisions.map((d:Row,i:number)=><p key={i}>{d.text}</p>)}<p>{out.names[out.question.scope]}</p><h3>{out.question.text}</h3>{Object.entries(out.question.choices).map(([v,t])=><button disabled={busy} key={v} onClick={()=>run('answer',out.question.id,v)}>{String(t)}</button>)}<button disabled={busy} onClick={()=>run('stop')}>여기까지 확인</button></>}
 {out&&!out.question&&<div aria-live="polite"><h3>확인한 내용</h3><WholeRoutineResult result={out}/>
  <button className="kb-primary" disabled={busy||saved} onClick={()=>run('save')}>{saved?'저장했어요':'이 점검 저장'}</button></div>}
 {!!out?.controls.length&&<details><summary>답변 수정</summary>{out.controls.map((q:Row)=><label key={q.id}>{out.names[q.scope]} {q.text}<select disabled={busy} value={q.value} onChange={e=>run('correct',q.id,e.target.value)}>{Object.entries(q.choices).map(([v,t])=><option value={v} key={v}>{String(t)}</option>)}</select></label>)}</details>}
 {busy&&<p role="status">확인하고 있어요.</p>}{error&&<p role="alert">{error}</p>}</section>
}
