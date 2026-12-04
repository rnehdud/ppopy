import {useEffect,useRef,useState} from "react";
import type {MirrorApproval,MirrorConnectionClient,MirrorDevice} from "./mirrorConnection";
import "./mirrorConnection.css";
import mirrorPolicy from "../../skin_engine/config/app_mirror_connection.json";

export default function MirrorConnectionPanel({client,code,onClose}:{client:MirrorConnectionClient;code?:string;onClose?:()=>void}){
  const [devices,setDevices]=useState<MirrorDevice[]>([]);
  const [approval,setApproval]=useState<MirrorApproval|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[message,setMessage]=useState("");
  const lifetime=useRef<AbortController|null>(null);
  const mutation=useRef(false);
  useEffect(()=>{
    const controller=new AbortController();lifetime.current=controller;mutation.current=false;
    setDevices([]);setApproval(null);setError("");setMessage("");setBusy(true);
    const read=Promise.resolve().then(()=>code?client.approval(code,"preview",controller.signal).then(value=>{if(!controller.signal.aborted){setApproval(value);if(value.state==="approved")setMessage("이미 연결을 승인했어요. 미러 화면을 확인해 주세요.");}}):
      client.devices(controller.signal).then(value=>{if(!controller.signal.aborted)setDevices(value);}));
    void read.catch(e=>{if(!controller.signal.aborted)setError(e instanceof Error?e.message:"연결 상태를 확인하지 못했어요.");})
      .finally(()=>{if(!controller.signal.aborted)setBusy(false);});
    return()=>{controller.abort();if(lifetime.current===controller)lifetime.current=null;};
  },[client,code]);
  async function act(work:(signal:AbortSignal)=>Promise<void>){
    const controller=lifetime.current;
    if(!controller||controller.signal.aborted||mutation.current)return;
    mutation.current=true;setBusy(true);setError("");
    try{await work(controller.signal);}catch(e){if(!controller.signal.aborted)setError(e instanceof Error?e.message:"연결 결과를 확인하지 못했어요.");}
    finally{if(lifetime.current===controller&&!controller.signal.aborted){mutation.current=false;setBusy(false);}}
  }
  async function decide(decision:"approve"|"deny"){
    if(!code||!approval)return;
    await act(async signal=>{
      const next=await client.approval(code,decision,signal);
      if(signal.aborted)return;
      if(next.device_id!==approval.device_id||next.verification_number!==approval.verification_number)throw new Error("연결할 미러가 바뀌었어요. 새 QR을 확인해 주세요.");
      if(next.state!==(decision==="approve"?"approved":"denied"))throw new Error("연결 결과를 확인하지 못했어요. 미러 화면을 확인해 주세요.");
      setApproval(next);setMessage(decision==="approve"?"연결을 승인했어요. 미러 화면을 확인해 주세요.":"연결을 취소했어요.");
    });
  }
  return <section className="mirror-connection" aria-labelledby="mirror-connection-title">
    <h2 id="mirror-connection-title">스마트미러 연결</h2>
    {code?<>
      {approval?.state==="pending"&&<>
        <p><strong>{approval.device_name}</strong>에 최근 저장한 루틴과 점검 안내를 표시할까요?</p>
        <p>미러에 표시된 번호와 같은지 확인해 주세요.</p>
        <p className="mirror-verification" aria-label={"확인 번호 "+approval.verification_number.split("").join(" ")}>{approval.verification_number}</p>
        <p className="mirror-help">개인 안내가 미러 화면에 표시돼요. 앱에서 로그아웃하거나 연결을 해제하면 최대 {mirrorPolicy.max_display_staleness_seconds}초 안에 표시가 사라져요.</p>
        <div className="mirror-actions"><button className="miray-primary" disabled={busy} onClick={()=>void decide("approve")}>이 미러 연결</button>
          <button disabled={busy} onClick={()=>void decide("deny")}>취소</button></div>
      </>}
    </>:<>
      <p>미러에 표시된 QR을 휴대폰 카메라로 스캔해 연결해 주세요.</p>
      {!busy&&!devices.some(d=>d.active)&&<p className="mirror-help">연결된 미러가 없어요.</p>}
      <ul>{devices.filter(d=>d.active).map(device=><li key={device.device_id}><span>{device.device_name}</span>
        <button disabled={busy} aria-label={device.device_name+" 연결 해제"} onClick={()=>void act(async signal=>{
          await client.revoke(device.device_id,signal);if(signal.aborted)return;
          setDevices(current=>current.filter(d=>d.device_id!==device.device_id));setMessage("미러 연결을 해제했어요.");
        })}>연결 해제</button></li>)}</ul>
    </>}
    {busy&&<p role="status">연결 상태를 확인하고 있어요.</p>}
    {message&&<p role="status">{message}</p>}
    {error&&<p role="alert">{error}</p>}
    {onClose&&<button disabled={busy} onClick={onClose}>닫기</button>}
  </section>;
}
