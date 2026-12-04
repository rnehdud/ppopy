import {createBoundMemberResponseSessionLoader,runWithVerifiedMemberToken} from "./appMemberResponseSession";
import {memberStatusReadScope} from "./memberStatusReadScope";
import {checkedPublicAppTransportBase} from "./publicAppTransport";
import type {MemberBinding} from "./memberKbReview";

export type MirrorApproval={device_id:string;device_name:string;verification_number:string;state:"pending"|"approved"|"denied";scopes:string[]};
export type MirrorDevice={device_id:string;device_name:string;created_at:string;expires_at:string;active:boolean};
export type MirrorConnectionClient={
  approval:(code:string,decision:"preview"|"approve"|"deny",signal:AbortSignal)=>Promise<MirrorApproval>;
  devices:(signal:AbortSignal)=>Promise<MirrorDevice[]>;
  revoke:(deviceId:string,signal:AbortSignal)=>Promise<void>;
};
const object=(x:unknown):x is Record<string,unknown>=>x!==null&&typeof x==="object"&&!Array.isArray(x);
const uuid=(x:unknown)=>typeof x==="string"&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(x);
const invalid=()=>new Error("미러 연결 응답을 확인하지 못했어요.");
export function parseMirrorLink(value:string):string|null {
  try{
    const url=new URL(value);
    if(url.protocol!=="ppopy:"||url.hostname!=="mirror"||url.pathname!=="/connect"||url.search||url.username||url.password||url.port)return null;
    const params=new URLSearchParams(url.hash.slice(1));
    const entries=[...params.entries()];
    return entries.length===1&&entries[0][0]==="code"&&/^[A-Za-z0-9_-]{32}$/.test(entries[0][1])?entries[0][1]:null;
  }catch{return null;}
}
export function createMirrorConnectionClient(base:string,fetcher:typeof fetch,member:MemberBinding):MirrorConnectionClient {
  const url=checkedPublicAppTransportBase(base,fetcher);
  const bound=createBoundMemberResponseSessionLoader(member.loadToken,member.onMemberChanged);
  async function request(method:string,path:string,body:unknown,signal:AbortSignal):Promise<unknown>{
    const scope=memberStatusReadScope(bound,{signal});
    return scope.wait(()=>runWithVerifiedMemberToken(scope.load,member.onMemberChanged,async token=>{
      scope.gate();
      const response=await fetcher(url.origin+"/api/v1/app/mirror/"+path,{method,signal,cache:"no-store",credentials:"omit",redirect:"error",
        headers:{Authorization:"Bearer "+token,...(body===undefined?{}:{"Content-Type":"application/json"})},...(body===undefined?{}:{body:JSON.stringify(body)})});
      scope.gate();
      if(response.status===401){member.onMemberChanged();throw new Error("로그인 상태를 확인해 주세요.");}
      if(response.status!==200){
        let code:unknown;try{const value:unknown=await response.json();code=object(value)?value.error:undefined;}catch{/* fixed copy below */}
        if(code==="expired_token")throw new Error("연결 시간이 지났어요. 미러에서 새 QR을 표시해 주세요.");
        if(code==="device_limit_reached")throw new Error("연결된 미러를 해제한 뒤 다시 시도해 주세요.");
        if(code==="access_denied")throw new Error("이미 처리된 연결이에요. 미러에서 새 QR을 표시해 주세요.");
        throw new Error("연결 결과를 확인하지 못했어요. 미러와 연결 목록을 확인해 주세요.");
      }
      const value:unknown=await response.json();scope.gate();return value;
    }));
  }
  return {
    async approval(code,decision,signal){
      if(!/^[A-Za-z0-9_-]{32}$/.test(code))throw invalid();
      const value=await request("POST","approval",{user_code:code,decision},signal);
      if(!object(value)||Object.keys(value).sort().join(",")!=="device_id,device_name,scopes,state,verification_number"||!uuid(value.device_id)
        ||typeof value.device_name!=="string"||!value.device_name.trim()||value.device_name.length>80
        ||typeof value.verification_number!=="string"||!/^\d{6}$/.test(value.verification_number)
        ||!["pending","approved","denied"].includes(String(value.state))||JSON.stringify(value.scopes)!==JSON.stringify(["routine:read","result:read"]))throw invalid();
      return value as MirrorApproval;
    },
    async devices(signal){
      const value=await request("GET","devices",undefined,signal);
      if(!object(value)||Object.keys(value).join(",")!=="devices"||!Array.isArray(value.devices)||value.devices.length>100
        ||!value.devices.every(d=>object(d)&&Object.keys(d).sort().join(",")==="active,created_at,device_id,device_name,expires_at"
          &&uuid(d.device_id)&&typeof d.device_name==="string"&&typeof d.active==="boolean"
          &&typeof d.created_at==="string"&&Number.isFinite(Date.parse(d.created_at))&&typeof d.expires_at==="string"&&Number.isFinite(Date.parse(d.expires_at))))throw invalid();
      return value.devices as MirrorDevice[];
    },
    async revoke(deviceId,signal){
      if(!uuid(deviceId))throw invalid();
      const value=await request("POST","revoke",{device_id:deviceId},signal);
      if(!object(value)||Object.keys(value).join(",")!=="revoked"||value.revoked!==true)throw invalid();
    }
  };
}
