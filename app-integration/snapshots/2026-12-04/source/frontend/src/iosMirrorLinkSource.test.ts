import {expect,it,vi} from "vitest";
import {createIOSMirrorLinkSource,type MirrorAppBridge} from "./iosMirrorLinkSource";
const code="c".repeat(32),url="ppopy://mirror/connect#code="+code;
function bridge(){
  let receive!:(event:{url:string})=>void;
  const remove=vi.fn(async()=>{});
  const b:MirrorAppBridge={addListener:vi.fn(async(_event,callback)=>{receive=callback;return {remove};}),getLaunchUrl:vi.fn(async()=>({url}))};
  return {b,remove,emit:(value:string)=>receive({url:value})};
}
it("delivers the exact code once on cold start and filters unrelated or credential URLs",async()=>{
  const {b,emit,remove}=bridge(),source=createIOSMirrorLinkSource(b,()=>true),receive=vi.fn(),signal=new AbortController();
  const cleanup=await source.subscribe(receive,signal.signal);
  expect(receive).toHaveBeenCalledExactlyOnceWith(code);
  for(const bad of ["https://example.test/#code="+code,"ppopy://mirror/connect#access_token="+code])emit(bad);
  expect(receive).toHaveBeenCalledTimes(1);
  signal.abort();emit(url);expect(receive).toHaveBeenCalledTimes(1);await cleanup();expect(remove).toHaveBeenCalledOnce();
  const next=vi.fn();await source.subscribe(next,new AbortController().signal);expect(next).not.toHaveBeenCalled();
});
it("does not replay the cold URL over a newer warm-open event",async()=>{
  const {b,emit}=bridge();let resolve!:(value:{url:string})=>void;
  b.getLaunchUrl=vi.fn(()=>new Promise<{url:string}>(r=>{resolve=r;}));const source=createIOSMirrorLinkSource(b,()=>true),receive=vi.fn();
  const pending=source.subscribe(receive,new AbortController().signal);await Promise.resolve();
  emit("ppopy://mirror/connect#code="+"d".repeat(32));resolve({url});await pending;
  expect(receive).toHaveBeenCalledExactlyOnceWith("d".repeat(32));
});
it("preserves the launch URL for a live subscriber after StrictMode cancellation",async()=>{
  const {b}=bridge();let resolve!:(value:{url:string})=>void;
  b.getLaunchUrl=vi.fn(()=>new Promise<{url:string}>(r=>{resolve=r;}));const source=createIOSMirrorLinkSource(b,()=>true);
  const old=new AbortController(),first=vi.fn(),second=vi.fn();
  const pending=source.subscribe(first,old.signal);await Promise.resolve();old.abort();
  const next=source.subscribe(second,new AbortController().signal);await Promise.resolve();resolve({url});
  await Promise.all([pending,next]);expect(first).not.toHaveBeenCalled();expect(second).toHaveBeenCalledExactlyOnceWith(code);
  expect(b.getLaunchUrl).toHaveBeenCalledOnce();
});
it("does not access the native bridge outside iOS",async()=>{
  const {b}=bridge();await expect(createIOSMirrorLinkSource(b,()=>false).subscribe(vi.fn(),new AbortController().signal)).rejects.toThrow();
  expect(b.addListener).not.toHaveBeenCalled();
});
