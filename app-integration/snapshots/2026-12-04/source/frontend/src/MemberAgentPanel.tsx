import {useEffect, useRef, useState} from "react";
import {object, type MemberKbClient} from "./memberKbReview";
import "./memberAgentPanel.css";

type Row={row_id:string;product_id:string;name:string;schedule:string;frequency:string;paused:boolean};
type Choice={id:string;label:string};
type Question={id:string;text:string;turn_index:number;choices:Choice[]};
type Response={status:"completed"|"held"|"awaiting_user";message:string;questions:Question[]};
type Agent={step:number;pending?:boolean;failed?:boolean;retryable?:boolean;response?:Response;proposal?:{routine:Row[]};daily_check?:{status:"awaiting_user"|"ready"|"held";message:string;questions:Question[]};daily?:{recommendation:Response;timeline?:{slot:string;time_label:string;title:string;summary:string}[]}};
type Change={action:string;row_id:string;product_id:string;schedule?:string;frequency?:string};
type Diff={action:string;row_id:string;before:Row|null;after:Row|null};
const slots:Record<string,string>={morning:"아침",evening:"저녁",both:"아침·저녁",not_used:"사용 안 함",unknown:"시간 미확인"};
const actions:Record<string,string>={keep:"유지",update:"시간·빈도 변경",pause:"잠시 쉬기",remove:"루틴에서 빼기"};

function parse(value:unknown):Agent {
  if(!object(value)||!Number.isInteger(value.step))throw new Error("안내를 확인하지 못했어요.");
  if(value.status==="agent_pending"||value.status==="agent_failed"){
    if(!object(value.result)||!["not_started","agent_result"].includes(String(value.result.status))||value.result.step!==value.step||typeof value.retryable!=="boolean")throw new Error("진행 상태를 확인하지 못했어요.");
    return {...parse(value.result),pending:value.status==="agent_pending",failed:value.status==="agent_failed",retryable:value.retryable};
  }
  if(value.status==="not_started"&&value.step===-1)return {step:-1};
  if(value.status!=="agent_result"||!object(value.response)||!["completed","held","awaiting_user"].includes(String(value.response.status))
      ||typeof value.response.message!=="string"||!Array.isArray(value.response.questions))throw new Error("안내를 확인하지 못했어요.");
  const response=value.response;
  const questions=response.questions;
  if(!Array.isArray(questions))throw new Error("질문을 확인하지 못했어요.");
  if(questions.some(q=>!object(q)||typeof q.id!=="string"||typeof q.text!=="string"||!Number.isInteger(q.turn_index)||!Array.isArray(q.choices)
      ||q.choices.some(c=>!object(c)||typeof c.id!=="string"||typeof c.label!=="string")))throw new Error("질문을 확인하지 못했어요.");
  if(response.status!=="awaiting_user"&&questions.length)throw new Error("안내 상태가 일치하지 않아요.");
  if(response.status==="completed"&&value.proposal!=null&&(!object(value.proposal)||!Array.isArray(value.proposal.routine)
      ||value.proposal.routine.some(r=>!object(r)||["row_id","product_id","name","schedule","frequency"].some(k=>typeof r[k]!=="string")||typeof r.paused!=="boolean")))throw new Error("루틴을 확인하지 못했어요.");
  if(value.daily!=null&&(!object(value.daily)||!object(value.daily.recommendation)||typeof value.daily.recommendation.message!=="string"
      ||!["completed","held"].includes(String(value.daily.recommendation.status))||!Array.isArray(value.daily.timeline)
      ||value.daily.timeline.some(m=>!object(m)||["slot","time_label","title","summary"].some(k=>typeof m[k]!=="string"))))throw new Error("오늘의 안내를 확인하지 못했어요.");
  if(value.daily_check!=null){
    const check=value.daily_check;
    if(!object(check)||!["awaiting_user","ready","held"].includes(String(check.status))||typeof check.message!=="string"||!Array.isArray(check.questions)
      ||check.questions.length!==(check.status==="awaiting_user"?1:0)
      ||check.questions.some(q=>!object(q)||typeof q.id!=="string"||typeof q.text!=="string"||q.turn_index!==value.step||!Array.isArray(q.choices)
        ||q.choices.some(c=>!object(c)||typeof c.id!=="string"||typeof c.label!=="string")))throw new Error("추가 확인을 불러오지 못했어요.");
  }
  return value as unknown as Agent;
}

function Message({text}:{text:string}){
  const sections:{heading:string;lines:string[]}[]=[];
  for(const line of text.replace(/\[(?:ID:\s*)?ref:[a-zA-Z0-9_.:-]+\]/g,"").split("\n")){
    const heading=line.match(/^###\s+(.+)$/);
    if(heading)sections.push({heading:heading[1],lines:[]});
    else{
      if(!sections.length)sections.push({heading:"",lines:[]});
      sections[sections.length-1].lines.push(line);
    }
  }
  return <>{sections.map(({heading,lines},i)=>{
    const content=lines.join("\n").trim();
    if(!content)return null;
    const body=<p style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{content}</p>;
    return heading==="확인한 답변"
      ?<details key={i}><summary>확인한 답변 보기</summary>{body}</details>
      :<section key={i}>{heading&&<h3>{heading}</h3>}{body}</section>;
  })}</>;
}

function rowText(row:Row|null){return row?`${row.name} · ${row.paused?"잠시 쉬기":slots[row.schedule]??"시간 미확인"} · ${/^[0-7]$/.test(row.frequency)?`주 ${row.frequency}일`:"빈도 미확인"}`:"루틴에서 제외";}

export default function MemberAgentPanel({client,operationRef,onRoutineSaved,autoStart=false}:{client:MemberKbClient;operationRef:string;onRoutineSaved:()=>void;autoStart?:boolean}){
  const [agent,setAgent]=useState<Agent|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const [changes,setChanges]=useState<Record<string,Change>>({}),[diff,setDiff]=useState<Diff[]|null>(null),[handoff,setHandoff]=useState<Record<string,unknown>|null>(null);
  const [saved,setSaved]=useState(false),[confirmed,setConfirmed]=useState(false);
  const controller=useRef<AbortController|null>(null),inFlight=useRef(false);
  const errorRef=useRef<HTMLParagraphElement>(null);
  useEffect(()=>{if(error)errorRef.current?.focus();},[error]);
  useEffect(()=>{
    const abort=new AbortController();controller.current=abort;inFlight.current=true;setBusy(true);
    setAgent(null);setChanges({});setDiff(null);setHandoff(null);setSaved(false);setConfirmed(false);setError("");
    client("read",{command:"agent_result",operation_ref:operationRef},abort.signal)
      .then(async value=>{
        if(abort.signal.aborted)return;
        const loaded=parse(value);setAgent(loaded);
        if(autoStart&&loaded.step===-1&&!loaded.pending&&!loaded.failed){
          const started=await client("intake",{command:"agent_turn",operation_ref:operationRef,expected_step:-1,selection:null},abort.signal);
          if(!abort.signal.aborted)setAgent(parse(started));
        }
      })
      .catch(()=>{if(!abort.signal.aborted)setError("안내를 불러오지 못했어요. 다시 불러와 주세요.");})
      .finally(()=>{if(!abort.signal.aborted){setBusy(false);inFlight.current=false;}});
    return ()=>{abort.abort();controller.current?.abort();inFlight.current=false;};
  },[client,operationRef,autoStart]);
  useEffect(()=>{
    if(!agent?.pending)return;
    const abort=new AbortController();
    const timer=setTimeout(async()=>{
      try{
        const value=await client("read",{command:"agent_result",operation_ref:operationRef},abort.signal);
        if(!abort.signal.aborted){setAgent(parse(value));setError("");}
      }catch{
        if(!abort.signal.aborted){setError("연결을 확인하고 있어요. 앱을 다시 열어도 결과를 불러올 수 있어요.");setAgent(old=>old?{...old}:old);}
      }
    },5000);
    return ()=>{clearTimeout(timer);abort.abort();};
  },[agent,client,operationRef]);
  async function request(command:string,data:Record<string,unknown>={}){
    if(inFlight.current)return;
    inFlight.current=true;setBusy(true);setError("");
    const abort=new AbortController();controller.current=abort;
    try{
      const result=await client(command==="agent_result"?"read":"intake",{command,operation_ref:operationRef,...data},abort.signal);
      abort.signal.throwIfAborted();
      if(command==="agent_proposal"){
        if(!object(result)||result.status!=="proposal"||!Array.isArray(result.routine_diff)||!object(result.aws_handoff_payload))throw new Error();
        setDiff(result.routine_diff as Diff[]);setHandoff(result.aws_handoff_payload);setConfirmed(false);
      }else if(command==="agent_approve"){
        if(!object(result)||result.status!=="routine_updated"||result.saved!==true)throw new Error();
        setSaved(true);setDiff(null);setHandoff(null);setChanges({});
        try {
          await client("read",{command:"draft"},abort.signal);abort.signal.throwIfAborted();
          onRoutineSaved();
        } catch {
          if(!abort.signal.aborted)setError("저장은 완료됐지만 최신 루틴을 불러오지 못했어요. 루틴 화면에서 다시 확인해 주세요.");
        }
      }else{
        setAgent(parse(result));setDiff(null);setHandoff(null);setConfirmed(false);
      }
    }catch{
      if(!abort.signal.aborted){setDiff(null);setHandoff(null);setConfirmed(false);setError("처리를 완료하지 못했어요. 루틴이나 점검이 바뀌었을 수 있어요. 다시 불러온 뒤 확인해 주세요.");}
    }finally{if(!abort.signal.aborted){setBusy(false);inFlight.current=false;}}
  }
  function change(row:Row,value:Partial<Change>){
    setChanges(old=>({...old,[row.row_id]:{...(old[row.row_id]??{action:"keep",row_id:row.row_id,product_id:row.product_id}),...value}}));
    setDiff(null);setHandoff(null);setConfirmed(false);
  }
  const ready=agent?.response?.status==="completed"&&!agent.pending&&!agent.failed;
  const canChange=ready&&!agent.daily_check&&(!agent.daily||agent.daily.recommendation.status==="completed");
  return <section className="kb-result-group member-agent" aria-label="루틴 안내와 변경">
    <h2>내 루틴 안내</h2>
    {busy&&<p role="status">안내를 확인하고 있어요.</p>}
    {agent?.pending&&<p role="status">맞춤 안내를 준비 중이에요. 처음에는 몇 분 걸릴 수 있어요. 앱을 닫아도 완료된 안내는 다시 열어 확인할 수 있어요.</p>}
    {agent?.failed&&<p role="status">안내 준비를 완료하지 못했어요. {agent.retryable?"다시 시도해 주세요.":"현재 점검 안내를 확인하고, 잠시 후 새로 점검해 주세요."}</p>}
    {error&&<p ref={errorRef} tabIndex={-1} role="alert">{error}</p>}
    {saved&&<p role="status">루틴을 저장했어요.</p>}
    {agent?.response&&<Message text={agent.response.message}/>}
    {agent?.daily_check&&<p role="status">{agent.daily_check.message}</p>}
    <fieldset disabled={busy||saved||agent?.pending} style={{border:0,padding:0,minWidth:0}}>
      {agent?.failed&&agent.retryable&&<button className="kb-secondary" type="button" onClick={()=>void request("agent_retry",{expected_step:agent.step})}>안내 준비 다시 시도</button>}
      {agent?.step===-1&&!agent.pending&&!agent.failed&&<button className="kb-secondary" type="button" onClick={()=>void request("agent_turn",{expected_step:-1,selection:null})}>루틴 안내 확인</button>}
      {!agent?.pending&&!agent?.failed&&agent?.response?.status==="awaiting_user"&&agent.response.questions.map(q=><section key={q.id}><h3>{q.text}</h3>
        {q.choices.map(c=><button className="kb-secondary" type="button" key={c.id} onClick={()=>void request("agent_turn",{expected_step:agent.step,selection:{question_id:q.id,turn_index:q.turn_index,choice_id:c.id}})}>{c.label}</button>)}
      </section>)}
      {ready&&<>
        {agent.daily_check?.questions.map(q=><section key={q.id}><h3>{q.text}</h3>{q.choices.map(c=><button className="kb-secondary" type="button" key={c.id} onClick={()=>void request("agent_daily_answer",{expected_step:agent.step,selection:{question_id:q.id,turn_index:q.turn_index,choice_id:c.id}})}>{c.label}</button>)}</section>)}
        {agent.daily_check?.status!=="awaiting_user"&&<button className="kb-secondary" type="button" onClick={()=>void request("agent_daily",{expected_step:agent.step})}>오늘의 루틴 안내</button>}
        {agent.daily&&!agent.daily_check&&<section aria-label="오늘의 루틴"><Message text={agent.daily.recommendation.message}/>
          {agent.daily.recommendation.status==="completed"&&agent.daily.timeline?.map((moment,i)=><section key={i}><h3>{moment.time_label} {moment.title}</h3><p>{moment.summary}</p></section>)}
        </section>}
        {canChange&&agent.proposal&&<details><summary>루틴 변경 선택</summary>
          <p>변경할 제품을 선택하고, 저장 전에 바뀌는 내용을 확인해 주세요. 요일 계획은 루틴 편집에서 함께 바꿀 수 있어요.</p>
          {agent.proposal.routine.map(row=>{
            const item=changes[row.row_id];
            return <section key={row.row_id}><h3>{row.name}</h3><p>{rowText(row)}</p>
              <label>변경 <select value={item?.action??"keep"} onChange={e=>change(row,{action:e.target.value,schedule:undefined,frequency:undefined})}>{Object.entries(actions).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
              {item?.action==="update"&&<><label>사용 시간 <select value={item.schedule??row.schedule} onChange={e=>change(row,{schedule:e.target.value})}>{Object.entries(slots).filter(([key])=>["morning","evening","both"].includes(key)).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
                <label>주 사용 일수 <select value={item.frequency??row.frequency} onChange={e=>change(row,{frequency:e.target.value})}><option value="unknown">모름</option>{Array.from({length:8},(_,i)=><option key={i} value={String(i)}>{i}일</option>)}</select></label></>}
            </section>;
          })}
          <button className="kb-secondary" type="button" disabled={!Object.values(changes).some(c=>c.action!=="keep")} onClick={()=>void request("agent_proposal",{approved_changes:Object.values(changes).filter(c=>c.action!=="keep")})}>변경 전후 확인</button>
        </details>}
        {diff&&handoff&&<section aria-label="변경 전후"><h3>변경 전후</h3>{diff.map(row=><section key={row.row_id}><p>변경 전: {rowText(row.before)}</p><p>변경 후: {rowText(row.after)}</p></section>)}
          <label className="agent-confirmation"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>선택한 변경을 확인했으며 루틴에 저장할게요.</label>
          <button className="miray-primary" type="button" disabled={!confirmed} onClick={()=>void request("agent_approve",{aws_handoff_payload:handoff})}>승인하고 저장</button>
        </section>}
      </>}
      <button className="kb-secondary" type="button" onClick={()=>void request("agent_result")}>다시 불러오기</button>
    </fieldset>
  </section>;
}
