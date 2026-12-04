import {render,screen,waitFor,fireEvent,cleanup} from "@testing-library/react";
import {afterEach,describe,it,expect,vi} from "vitest";
import MirrorConnectionPanel from "./MirrorConnectionPanel";
import {parseMirrorLink,type MirrorApproval,type MirrorConnectionClient} from "./mirrorConnection";

afterEach(cleanup);
const code="x".repeat(32);
const pending:MirrorApproval={device_id:"11111111-1111-4111-8111-111111111111",device_name:"거실 미러",verification_number:"012345",state:"pending",scopes:["routine:read","result:read"]};
function client():MirrorConnectionClient{return {approval:vi.fn<MirrorConnectionClient["approval"]>(async(_code,decision)=>({...pending,state:decision==="preview"?"pending":decision==="approve"?"approved":"denied"})),devices:vi.fn(async()=>[]),revoke:vi.fn(async()=>{})};}

describe("mirror approval",()=>{
  it("previews only and waits for explicit approval",async()=>{
    const api=client();render(<MirrorConnectionPanel client={api} code={code}/>);
    expect(await screen.findByText("012345")).toBeTruthy();
    expect(api.approval).toHaveBeenCalledTimes(1);
    expect(api.approval).toHaveBeenCalledWith(code,"preview",expect.any(AbortSignal));
    fireEvent.click(screen.getByRole("button",{name:"이 미러 연결"}));
    expect(await screen.findByText("연결을 승인했어요. 미러 화면을 확인해 주세요.")).toBeTruthy();
    expect(api.approval).toHaveBeenCalledWith(code,"approve",expect.any(AbortSignal));
    expect(screen.queryByRole("button",{name:"이 미러 연결"})).toBeNull();
  });
  it("does not approve on cancel",async()=>{
    const api=client();render(<MirrorConnectionPanel client={api} code={code}/>);
    fireEvent.click(await screen.findByRole("button",{name:"취소"}));
    expect(await screen.findByText("연결을 취소했어요.")).toBeTruthy();
    expect(api.approval).toHaveBeenLastCalledWith(code,"deny",expect.any(AbortSignal));
  });
  it("does not turn a failed mutation into success or repeat it",async()=>{
    const api=client();api.approval=vi.fn(async(_code,decision)=>{if(decision!=="preview")throw new Error("연결 결과를 확인하지 못했어요.");return pending;});
    render(<MirrorConnectionPanel client={api} code={code}/>);
    fireEvent.click(await screen.findByRole("button",{name:"이 미러 연결"}));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(api.approval).toHaveBeenCalledTimes(2);
    expect(screen.queryByText("연결을 승인했어요. 미러 화면을 확인해 주세요.")).toBeNull();
  });
  it("clears an old account result when the client changes",async()=>{
    let resolve!:(v:MirrorApproval)=>void;
    const old=client();old.approval=vi.fn(()=>new Promise<MirrorApproval>(r=>{resolve=r;}));
    const view=render(<MirrorConnectionPanel client={old} code={code}/>);
    await waitFor(()=>expect(old.approval).toHaveBeenCalled());
    const next=client();next.approval=vi.fn(async()=>{throw new Error("연결 시간이 지났어요.");});
    view.rerender(<MirrorConnectionPanel client={next} code={code}/>);
    resolve(pending);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText("012345")).toBeNull();
  });
  it("revokes exactly the selected device",async()=>{
    const api=client();api.devices=vi.fn(async()=>[{device_id:pending.device_id,device_name:"거실 미러",created_at:"2026-12-02T00:00:00Z",expires_at:"2026-12-03T00:00:00Z",active:true}]);
    render(<MirrorConnectionPanel client={api}/>);
    fireEvent.click(await screen.findByRole("button",{name:"거실 미러 연결 해제"}));
    expect(await screen.findByText("미러 연결을 해제했어요.")).toBeTruthy();
    expect(api.revoke).toHaveBeenCalledWith(pending.device_id,expect.any(AbortSignal));
  });
});

it("accepts only the designated QR link and no credential-bearing alternatives",()=>{
  expect(parseMirrorLink("ppopy://mirror/connect#code="+code)).toBe(code);
  for(const url of ["https://elsewhere.test/#code="+code,"ppopy://mirror/connect?code="+code,
    "ppopy://user@mirror/connect#code="+code,"ppopy://mirror/connect#code="+code+"&code="+code,
    "ppopy://mirror/connect#access_token="+code,"ppopy://mirror/connect#code=123456"])
    expect(parseMirrorLink(url)).toBeNull();
});
