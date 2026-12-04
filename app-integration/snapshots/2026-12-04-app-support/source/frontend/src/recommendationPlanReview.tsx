// Local synthetic viewport review of the production MemberKbPanel component.
import {createRoot} from "react-dom/client";
import MemberKbPanel from "./MemberKbPanel";
import AppVisualFrame from "./AppVisualFrame";
import type {MemberKbClient} from "./memberKbReview";
import fixture from "../../tests/fixtures/recommendation/plan-display.json";
import "./nativeShell.css";
import "./mirayWorkspace.css";
import "./mirayFigmaTabs.css";
import "./ppopyDesign.css";
const state=new URLSearchParams(location.search).get("state");
const result=structuredClone(fixture);
if(state==="long")for(const item of result.recommendation.core.items)item.scope_label="긴 제품 이름을 확인하는 합성 보습 제품 기획 구성품과 리필 포함 · 아침 · 얼굴";
if(state==="empty"){result.recommendation.core.items=[];result.recommendation.explanations=[];result.recommendation.core.unresolved=[];}
const client=(async()=>{
  if(state==="loading")await new Promise(()=>{});
  if(state==="error")throw new Error("연결을 확인한 뒤 다시 열어 주세요.");
  return {status:"completed",result};
}) as MemberKbClient;
createRoot(document.getElementById("root")!).render(<AppVisualFrame><div className="miray-workspace"><main className="miray-main"><MemberKbPanel initialHistory={"sha256:"+"a".repeat(64)} client={client} close={()=>{}} editRoutine={()=>{}}/></main></div></AppVisualFrame>);
