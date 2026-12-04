import {useEffect,useRef,useState} from "react";
import type {MirrorConnectionClient} from "./mirrorConnection";
import type {MirrorLinkSource} from "./iosMirrorLinkSource";

/** A screen belongs to one authenticated client lifetime. New login, provider
 * replacement and logout cannot inherit a prior code or pending response. */
export function useMirrorConnectionEntry(client:MirrorConnectionClient|undefined,source:MirrorLinkSource|undefined,active:boolean){
  const [entry,setEntry]=useState<{client:MirrorConnectionClient;source:MirrorLinkSource|undefined;code?:string}|null>(null);
  const owner=useRef<object|null>(null);
  useEffect(()=>{
    const lifetime={};owner.current=lifetime;setEntry(null);
    if(!client||!active)return()=>{if(owner.current===lifetime)owner.current=null;};
    let remove:(()=>Promise<void>)|undefined;const controller=new AbortController();
    if(source)void source.subscribe(code=>{
      if(owner.current===lifetime)setEntry({client,source,code});
    },controller.signal).then(cleanup=>{if(owner.current===lifetime)remove=cleanup;else void cleanup().catch(()=>{});})
      .catch(()=>{/* No stale link or automatic retry; settings remain available. */});
    return()=>{controller.abort();if(owner.current===lifetime)owner.current=null;void remove?.().catch(()=>{});};
  },[client,source,active]);
  const current=active&&client&&entry?.client===client&&entry.source===source?entry:null;
  return {entry:current,open:()=>{if(active&&client&&owner.current)setEntry({client,source});},close:()=>setEntry(null)};
}
