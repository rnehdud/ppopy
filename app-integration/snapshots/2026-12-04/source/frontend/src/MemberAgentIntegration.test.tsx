import {render,screen,waitFor} from "@testing-library/react";
import {expect,it,vi} from "vitest";
import MemberKbPanel from "./MemberKbPanel";
import type {MemberKbClient} from "./memberKbReview";
it.each([false,true])("only bridges saved structured AFA results (%s)",async structured=>{
 const op="sha256:"+"a".repeat(64);
 const result={schema:"poppy-kb-choice-result-v1",...(structured?{afa_status:{version:"poppy-afa-public-v1",control:"STOP",stop_reason:"ALL_TARGET_DECISIONS_RESOLVED",judgment:"COMPLETE",all_required_resolved:true,all_target_resolved:true,plan_status:"READY",assignments:[]}}:{}),questions:[],guidance:[],cards:[],action_review:null};
 const fn=vi.fn(async(_:unknown,p:Record<string,unknown>)=>p.command==="agent_result"?{status:"not_started",step:-1}:{status:"completed",result,agent_available:true});
 render(<MemberKbPanel initialHistory={op} client={fn as MemberKbClient} close={()=>{}} editRoutine={()=>{}}/>);
 await screen.findByRole("heading",{name:"저장한 점검"});
 await waitFor(()=>expect(fn.mock.calls.length).toBeGreaterThan(0));
 if(structured)await screen.findByRole("heading",{name:"내 루틴 안내"});
 else expect(screen.queryByRole("heading",{name:"내 루틴 안내"})).toBeNull();
 expect(fn.mock.calls.some(c=>c[1].command==="agent_result")).toBe(structured);
});
