import {useEffect, useRef, useState, type ReactNode, type PointerEvent} from "react";

/** Horizontal reveal only; vertical movement stays available for page scrolling. */
export default function SwipeReveal({children, action, confirmation, label, resetKey}: {
  children:ReactNode; action:ReactNode; confirmation?:ReactNode; label:string; resetKey?:unknown;
}) {
  const [open,setOpen]=useState(false);
  const [offset,setOffset]=useState<number|null>(null);
  const gesture=useRef<{id:number;x:number;y:number;horizontal:boolean;vertical:boolean;origin:number}|null>(null);
  const suppressClick=useRef(false);
  const toggle=useRef<HTMLButtonElement>(null);
  useEffect(()=>{setOpen(false);setOffset(null);gesture.current=null;},[resetKey]);
  const finish=(event:PointerEvent<HTMLDivElement>,cancel=false)=>{
    const state=gesture.current;if(!state||event.pointerId!==state.id)return;
    if(state.horizontal){
      if(!cancel)setOpen(state.origin+event.clientX-state.x < -40);
      suppressClick.current=true;
    }
    gesture.current=null;setOffset(null);
    if(event.currentTarget.hasPointerCapture?.(event.pointerId))event.currentTarget.releasePointerCapture(event.pointerId);
  };
  return <div className="pp-swipe" data-open={open&&!confirmation} onKeyDown={event=>{
    if(event.key==="Escape"&&open&&!confirmation){event.stopPropagation();setOpen(false);toggle.current?.focus();}
  }}>
    <div className="pp-swipe-viewport">
      <div className="pp-swipe-action" hidden={!open||Boolean(confirmation)}>{action}</div>
      <div className="pp-swipe-content" style={{transform:`translateX(${confirmation?0:offset??(open?-96:0)}px)`}}
        onPointerDown={event=>{
          if(!event.isPrimary||event.button!==0||confirmation||(event.target as Element).closest('.miray-order-handle'))return;
          event.currentTarget.setPointerCapture?.(event.pointerId);
          suppressClick.current=false;gesture.current={id:event.pointerId,x:event.clientX,y:event.clientY,horizontal:false,vertical:false,origin:open?-96:0};
        }}
        onPointerMove={event=>{
          const state=gesture.current;if(!state||event.pointerId!==state.id||state.vertical)return;
          const dx=event.clientX-state.x,dy=event.clientY-state.y;
          if(!state.horizontal){
            if(Math.abs(dy)>10&&Math.abs(dy)>=Math.abs(dx)){state.vertical=true;return;}
            if(Math.abs(dx)<12||Math.abs(dx)<Math.abs(dy)*1.3)return;
            state.horizontal=true;event.currentTarget.setPointerCapture?.(event.pointerId);
          }
          event.preventDefault();setOffset(Math.max(-96,Math.min(0,state.origin+dx)));
        }}
        onPointerUp={event=>finish(event)} onPointerCancel={event=>finish(event,true)} onLostPointerCapture={event=>finish(event,true)}
        onClickCapture={event=>{if(suppressClick.current){suppressClick.current=false;if(event.detail>0){event.preventDefault();event.stopPropagation();}}}}>
        {children}
        <button type="button" ref={toggle} className="pp-swipe-keyboard" aria-label={`${label} 작업 메뉴`} aria-expanded={open}
          onClick={()=>setOpen(value=>!value)}>{open?'작업 메뉴 닫기':'작업 메뉴 열기'}</button>
      </div>
    </div>
    {confirmation}
  </div>;
}
