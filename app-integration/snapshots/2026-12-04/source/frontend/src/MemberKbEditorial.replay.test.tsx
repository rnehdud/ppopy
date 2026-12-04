import {readFileSync} from "node:fs";
import {resolve} from "node:path";
import {fireEvent,render,screen,waitFor} from "@testing-library/react";
import {expect,it} from "vitest";
import MemberKbPanel from "./MemberKbPanel";
import {asTurn,type MemberKbClient} from "./memberKbReview";

// Captured by the real member dispatcher against disposable PG17. This UI
// replays those responses; it does not claim another live server/device test.
const flow=JSON.parse(readFileSync(resolve(process.cwd(),"../docs/launch_evidence/ledger/P3-A05-kb-member-editorial-local-20261112/synthetic-http-flow.json"),"utf8"));

it("shows the captured Luna question and the same saved result after reopening",async()=>{
  expect(flow.data_kind).toBe("disposable_PG17_synthetic_fixture");
  expect(flow.runtime_model_calls).toBe(0);
  expect(flow.first.display.editorial.luna_copy_keys).toEqual(["method.tools"]);
  const first=asTurn(flow.first),q=first.display.questions[0];
  const commands:string[]=[];
  const client:MemberKbClient=async(_,request)=>{
    commands.push(String(request.command));
    switch(request.command){
      case "draft":return flow.draft;
      case "active":return {records:[{operation_ref:first.operation_ref,started_at:"2026-11-12T00:00:00Z"}]};
      case "session":return flow.first;
      case "answer":
        expect(request.path).toBe(q.path);expect(request.value).toBe("skipped");
        return flow.answered;
      case "finish":return flow.completed;
      case "list_summaries":return {records:[{operation_ref:first.operation_ref,collected_at:"2026-11-12T00:00:00Z"}]};
      case "read":return flow.reopened;
      default:throw Error("Unexpected request "+request.command);
    }
  };
  render(<MemberKbPanel client={client} navigation={{operation:first.operation_ref}} close={()=>{}} editRoutine={()=>{}}/>);
  fireEvent.click(await screen.findByText("결과 확인"));
  expect(await screen.findByText(q.text)).toBeVisible();
  expect(q.text).toContain("무엇을 사용해 세안하나요?");
  fireEvent.click(screen.getByRole("button",{name:"건너뛰기"}));
  await waitFor(()=>expect(screen.queryByText(q.text)).toBeNull());
  fireEvent.click(screen.getByText("점검 저장"));
  await screen.findByText("저장했어요.");
  fireEvent.click(screen.getByText("저장한 점검 보기"));
  fireEvent.click(await screen.findByRole("button",{name:/11월.*상세/}));
  await waitFor(()=>expect(commands.at(-1)).toBe("read"));
  expect(flow.reopened.result).toEqual(flow.answered.display);
  expect(screen.queryByText(flow.reopened.result.editorial.version)).toBeNull();
  expect(commands.filter(c=>c==="answer"||c==="finish")).toEqual(["answer","finish"]);
});
