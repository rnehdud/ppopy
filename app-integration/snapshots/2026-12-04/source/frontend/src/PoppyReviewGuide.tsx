import type {ReactNode} from "react";
import "./poppyReviewGuide.css";

type Phase="intro"|"submitting"|"question"|"answered"|"result"|"saved";
const messages:Partial<Record<Phase,string>>={
  submitting:"답변을 보내고 있어요. 잠시만 기다려 주세요.",
  answered:"답변을 반영했어요.",
};

/** Plain status line for acknowledged app state; never an inference/progress claim.
 *  The former character companion was removed at the owner's request (2026-11-29). */
export function PoppyReviewGuide({phase,safety=false,children}:{phase:Phase;safety?:boolean;children?:ReactNode}){
  const message=messages[phase];
  if(!message&&!children)return null;
  if(phase==="answered"&&!children)return <p className="kb-a11y-status" role="status">{message}</p>;
  return <div className={`kb-guide${safety?" kb-guide-safety":""}`} data-phase={phase}>
    {message&&<p className={phase==="answered"?"kb-a11y-status":"kb-guide-message"} role="status">{message}</p>}
    {children}
  </div>;
}
