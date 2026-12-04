import {afterEach,expect,it,vi} from "vitest";
import {createMirrorConnectionClient} from "./mirrorConnection";
import {createPublicAppTransport,type PublicClientTransportBinding,type PublicNativeRequest} from "./publicAppTransport";
import mirror from "../../skin_engine/config/app_mirror_connection.json";
import kb from "../../skin_engine/config/kb_choice_member_candidate.json";

const origin="https://abcdefghij.execute-api.ap-northeast-2.amazonaws.com";
const binding:PublicClientTransportBinding={api_id:"abcdefghij",api_stage:"$default",origin,
  auth_version_arn:"arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-synthetic-auth:2",
  server_source_manifest_sha256:"a".repeat(64),binding_receipt_sha256:"b".repeat(64),route_contract_version:kb.version};
const token="a".repeat(43),code="c".repeat(32),deviceId="11111111-1111-4111-8111-111111111111";
const approval={device_id:deviceId,device_name:"합성 미러",verification_number:"012345",state:"pending",scopes:["routine:read","result:read"]};
const controller=()=>new AbortController();
const reply=(request:PublicNativeRequest,body:unknown,status=200)=>({url:request.url,status,body:JSON.stringify(body),headers:{"Content-Type":"application/json","Cache-Control":"no-store"}});
afterEach(()=>{mirror.runtime_enabled=false;});

it("keeps shipped mirror paths OFF and does not call the native port",async()=>{
  expect(mirror.runtime_enabled).toBe(false);
  const send=vi.fn(),transport=createPublicAppTransport(binding,send,async()=>{});
  const client=createMirrorConnectionClient(origin,transport.fetcher,{loadToken:async()=>token,onMemberChanged:vi.fn()});
  await expect(client.devices(controller().signal)).rejects.toThrow();
  expect(send).not.toHaveBeenCalled();
});

it("uses the original member transport for preview, approval, list and revoke",async()=>{
  mirror.runtime_enabled=true;
  const send=vi.fn(async(request:PublicNativeRequest)=>{
    if(request.url.endsWith("/devices"))return reply(request,{devices:[]});
    if(request.url.endsWith("/revoke"))return reply(request,{revoked:true});
    const decision=JSON.parse(request.body!).decision;
    return reply(request,{...approval,state:decision==="approve"?"approved":"pending"});
  });
  const transport=createPublicAppTransport(binding,send,async()=>{});
  const client=createMirrorConnectionClient(origin,transport.fetcher,{loadToken:async()=>token,onMemberChanged:vi.fn()});
  expect((await client.approval(code,"preview",controller().signal)).state).toBe("pending");
  expect((await client.approval(code,"approve",controller().signal)).state).toBe("approved");
  expect(await client.devices(controller().signal)).toEqual([]);
  await client.revoke(deviceId,controller().signal);
  expect(send.mock.calls.map(([r])=>[r.method,new URL(r.url).pathname.split("/").at(-1)])).toEqual([
    ["POST","approval"],["POST","approval"],["GET","devices"],["POST","revoke"]]);
  expect(send.mock.calls[2][0].headers["content-type"]).toBeUndefined();
  expect(send.mock.calls[2][0].body).toBeNull();
  expect(JSON.parse(send.mock.calls[3][0].body!)).toEqual({device_id:deviceId});
  expect(send.mock.calls.every(([r])=>r.headers.authorization==="Bearer "+token)).toBe(true);
  transport.retire();
});

it.each(["authorization","token","read","session"])("keeps device-only %s outside the member transport",async path=>{
  mirror.runtime_enabled=true;const send=vi.fn();const transport=createPublicAppTransport(binding,send,async()=>{});
  await expect(transport.fetcher(origin+"/api/v1/app/mirror/"+path,{method:path==="session"?"DELETE":"POST",
    headers:{Authorization:"Bearer "+token,...(path==="session"?{}:{"Content-Type":"application/json"})},
    ...(path==="session"?{}:{body:"{}"})})).rejects.toThrow();
  expect(send).not.toHaveBeenCalled();
});

it("withholds an old approval response after account rotation without replay",async()=>{
  mirror.runtime_enabled=true;let current=token;
  const changed=vi.fn();const send=vi.fn(async(request:PublicNativeRequest)=>{
    current="b".repeat(43);return reply(request,{...approval,state:"approved"});
  });
  const transport=createPublicAppTransport(binding,send,async()=>{});
  const client=createMirrorConnectionClient(origin,transport.fetcher,{loadToken:async()=>current,onMemberChanged:changed});
  await expect(client.approval(code,"approve",controller().signal)).rejects.toThrow();
  expect(changed).toHaveBeenCalled();expect(send).toHaveBeenCalledOnce();
});

it("requires a fresh transport when the enable policy changes",async()=>{
  mirror.runtime_enabled=true;const send=vi.fn();const transport=createPublicAppTransport(binding,send,async()=>{});
  const client=createMirrorConnectionClient(origin,transport.fetcher,{loadToken:async()=>token,onMemberChanged:vi.fn()});
  mirror.runtime_enabled=false;
  await expect(client.devices(controller().signal)).rejects.toThrow();expect(send).not.toHaveBeenCalled();
});
