import {useEffect,useRef,useState} from "react";
import {asHistory,type History,type MemberKbClient} from "./memberKbReview";

export type RecentReviewCache={recent?:{row?:History["records"][number];until:number}};
export function HomeLastReview({client,cache,open}:{client:MemberKbClient;cache:RecentReviewCache;open:(operation?:string)=>void}){
  const host=useRef<HTMLElement>(null);
  const [snapshot,setSnapshot]=useState(()=>cache.recent && cache.recent.until>Date.now()?cache.recent:undefined);
  useEffect(()=>{
    if(!client.latestSummary)return;
    const controller=new AbortController();
    const load=()=>{
      if(cache.recent && cache.recent.until>Date.now()){setSnapshot(cache.recent);return;}
      void client.latestSummary!(controller.signal).then(value=>{
        if(controller.signal.aborted)return;
        const recent={row:asHistory(value).records[0],until:Date.now()+60_000};
        cache.recent=recent;setSnapshot(recent);
      }).catch(()=>{if(!controller.signal.aborted)setSnapshot(undefined);});
    };
    const observer=typeof IntersectionObserver==="undefined"?null:new IntersectionObserver(entries=>{
      if(entries.some(e=>e.isIntersecting)){observer?.disconnect();load();}
    });
    if(observer&&host.current)observer.observe(host.current);else load();
    return ()=>{controller.abort();observer?.disconnect();};
  },[client,cache]);
  const row=snapshot?.row;
  return <section ref={host} className="home-last-review" aria-label="최근 저장한 점검">
    {row?.summary?.result ? <button type="button" className="home-review-card" aria-label="지난 점검 다시 보기"
      onClick={()=>open(row.operation_ref)}>
      <span><small>지난 점검{row.collected_at && Number.isFinite(Date.parse(row.collected_at))
        ? " "+new Date(row.collected_at).toLocaleDateString("ko-KR",{month:"long",day:"numeric",timeZone:"Asia/Seoul"}) : ""}</small>
        <span>{row.summary.result.replace(/\s*[·•]\s*/g," ")}</span></span>
      <span aria-hidden="true">›</span>
    </button> : <button type="button" className="home-text-action" onClick={()=>open(row?.operation_ref)}>저장한 점검 보기</button>}
  </section>;
}
