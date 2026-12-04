import {App as CapacitorApp} from "@capacitor/app";
import {Capacitor} from "@capacitor/core";
import {parseMirrorLink} from "./mirrorConnection";

export type MirrorLinkSource={subscribe:(receive:(code:string)=>void,signal:AbortSignal)=>Promise<()=>Promise<void>>};
export type MirrorAppBridge={
  addListener:(event:"appUrlOpen",callback:(event:{url:string})=>void)=>Promise<{remove:()=>Promise<void>}>;
  getLaunchUrl:()=>Promise<{url:string}|undefined>;
};
/** Only an approval code leaves this bridge. No credentials, persistence or
 * automatic approval. A cold-start URL is consumed once per loaded bundle. */
export function createIOSMirrorLinkSource(bridge:MirrorAppBridge,isIOS:()=>boolean):MirrorLinkSource{
  let launchConsumed=false;
  let launchPromise:ReturnType<MirrorAppBridge["getLaunchUrl"]>|undefined;
  return {async subscribe(receive,signal){
    if(!isIOS())throw new Error("미러 QR은 뽀피 앱에서 열어 주세요.");
    let live=true,eventReceived=false;
    const deliver=(value:string)=>{const code=parseMirrorLink(value);if(live&&!signal.aborted&&code)receive(code);};
    const handle=await bridge.addListener("appUrlOpen",event=>{eventReceived=true;deliver(event.url);});
    if(signal.aborted){live=false;await handle.remove();return async()=>{};}
    try{
      if(!launchConsumed){
        launchPromise??=bridge.getLaunchUrl();const launch=await launchPromise;
        if(!signal.aborted&&!launchConsumed){launchConsumed=true;if(launch&&!eventReceived)deliver(launch.url);}
      }
    }catch{live=false;await handle.remove();throw new Error("미러 QR을 다시 스캔해 주세요.");}
    return async()=>{live=false;await handle.remove();};
  }};
}
export function createCurrentIOSMirrorLinkSource(){
  return createIOSMirrorLinkSource(CapacitorApp,()=>Capacitor.isNativePlatform()&&Capacitor.getPlatform()==="ios");
}
