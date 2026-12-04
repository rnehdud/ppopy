import {act,fireEvent,render,screen,waitFor} from "@testing-library/react";
import {expect,it,vi} from "vitest";
import AppLaunchShell from "./AppLaunchShell";
import type {MirrorConnectionClient} from "./mirrorConnection";
import type {MirrorLinkSource} from "./iosMirrorLinkSource";
import type {SessionVault} from "./appSessionVault";

it("connects a QR to the authenticated shell, requires approval and exposes settings management",async()=>{
  let receive!:(code:string)=>void;
  const source:MirrorLinkSource={subscribe:vi.fn(async(callback)=>{receive=callback;return async()=>{};})};
  const client:MirrorConnectionClient={approval:vi.fn<MirrorConnectionClient["approval"]>(async(_code,decision)=>({device_id:"11111111-1111-4111-8111-111111111111",
    device_name:"합성 미러",verification_number:"012345",state:decision==="approve"?"approved":"pending",scopes:["routine:read","result:read"]})),
    devices:vi.fn(async()=>[]),revoke:vi.fn()};
  const vault:SessionVault={load:async()=>null,save:async()=>{},clear:async()=>{}};
  render(<AppLaunchShell initialAuthenticated connectionsEnabled newNavigationEnabled={false} sessionVault={vault}
    mirrorClientFactory={()=>client} mirrorLinkSource={source}/>);
  await waitFor(()=>expect(source.subscribe).toHaveBeenCalledOnce());
  await act(async()=>receive("a".repeat(32)));
  expect(await screen.findByText("012345")).toBeInTheDocument();
  expect(client.approval).toHaveBeenCalledExactlyOnceWith("a".repeat(32),"preview",expect.any(AbortSignal));
  fireEvent.click(screen.getByRole("button",{name:"이 미러 연결"}));
  expect(await screen.findByText("연결을 승인했어요. 미러 화면을 확인해 주세요.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button",{name:"닫기"}));
  fireEvent.click(screen.getByRole("button",{name:"설정"}));
  fireEvent.click(screen.getByRole("button",{name:"스마트미러 연결"}));
  expect(await screen.findByText("연결된 미러가 없어요.")).toBeInTheDocument();
  expect(client.devices).toHaveBeenCalledOnce();
});
