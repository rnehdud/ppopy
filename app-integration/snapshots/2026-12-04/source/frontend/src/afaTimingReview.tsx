import {useState} from 'react';

// QA build only: numeric response timings, bounded memory, no persistence or upload.
const enabled=import.meta.env.VITE_AFA_TIMING_REVIEW==='1';
const names=new Set(['total','bootstrap','prepare','auth','read','work','release','assess','db',
  'db_account','db_loop_read','db_loop_write','db_loop_reserve','db_begin_transaction',
  'db_execute_statement','db_commit_transaction','db_rollback_transaction',
  'db_origin_probe','db_fused_read','db_fused_write','kms','app','db_calls']);
const commands=new Set(['overview','start_afa','answer','finish','session','read','list_summaries','cancel']);
type Row={sequence:number;command:string;clientMs:number;status:number;metrics:Record<string,{ms:number;count:number}>};
const rows:Row[]=[];let sequence=0;

export function parseTiming(header:string|null):Row['metrics']{
  const values:Row['metrics']={};
  if(!header||header.length>4096)return values;
  for(const item of header.split(',')){
    const match=/^\s*([a-z_]+)(?:;dur=(\d+(?:\.\d+)?))?(?:;desc="(\d+)")?\s*$/.exec(item);
    if(!match||!names.has(match[1]))continue;
    const ms=Number(match[2]??0),count=Number(match[3]??0);
    if(Number.isFinite(ms)&&ms<=300000&&Number.isSafeInteger(count)&&count<=100000)
      values[match[1]]={ms,count};
  }
  return values;
}

export function recordAfaTiming(command:unknown,response:Response,started:number){
  if(!enabled||typeof command!=='string'||!commands.has(command))return;
  rows.push({sequence:++sequence,command,status:response.status,clientMs:Math.round(performance.now()-started),metrics:parseTiming(response.headers.get('Server-Timing'))});
  if(rows.length>32)rows.shift();
}

export function AfaTimingReview(){
  const [open,setOpen]=useState(false),[snapshot,setSnapshot]=useState<Row[]>([]);
  if(!enabled)return null;
  return <aside><button type="button" onClick={()=>{setOpen(!open);setSnapshot([...rows]);}}>QA 시간 기록</button>
    {open&&<section aria-label="QA numeric timings"><p>단위 ms · 서버 구간과 DB/KMS는 서로 겹쳐요. 앱 종료 시 기록은 사라져요.</p>
      <button type="button" onClick={()=>setSnapshot([...rows])}>기록 새로 보기</button>
      {[...snapshot].reverse().map(row=><section key={row.sequence}><h3>{row.sequence}. {row.command} · HTTP {row.status}</h3>
        <p>클라이언트 {row.clientMs}</p><p style={{fontSize:'12px',overflowWrap:'anywhere'}}>{Object.entries(row.metrics).map(([key,value])=>`${key}=${value.ms}/${value.count}`).join(' · ')}</p>
      </section>)}
    </section>}
  </aside>;
}
