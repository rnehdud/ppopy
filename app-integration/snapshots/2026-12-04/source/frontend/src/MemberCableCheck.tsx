import {useEffect, useRef, useState} from "react";
import {registerPlugin} from "@capacitor/core";
import {asHistory, object, type MemberKbClient} from "./memberKbReview";

type Cable = {
  begin(args:{job:string}):Promise<{id:string}>;
  receive(args:{id:string}):Promise<{ready:boolean;answer?:string}>;
  close(args:{id:string}):Promise<void>;
};
const cable = registerPlugin<Cable>("MemberSlmCable");

export default function MemberCableCheck({client, onClose}:{client:MemberKbClient;onClose:()=>void}) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), [client]);
  async function run() {
    if (active.current) return;
    const abort = new AbortController();
    active.current = abort;
    const signal = abort.signal;
    let id: string | undefined;
    let step = "최근 점검 조회";
    setBusy(true);
    try {
      setMessage("최근에 저장한 점검을 열고 있어요.");
      const history = asHistory(await client("read", {command:"latest_summary"}, signal));
      const op = history.records[0]?.operation_ref;
      if (!op) { setMessage("저장한 점검이 없어요."); return; }
      step = "저장된 제품과 답변 조회";
      setMessage("저장 당시의 제품과 답변을 확인하고 있어요.");
      const response = await client("read", {command:"slm_request", operation_ref:op}, signal);
      if (!object(response)) throw Error();
      if (response.status === "explanation_saved") { setMessage("이미 이 점검에 해설이 저장돼 있어요."); return; }
      if (response.status === "context_unavailable") { setMessage("이 점검에는 해설에 필요한 제품 정보가 저장돼 있지 않아요."); return; }
      if (response.status !== "completed" || !object(response.request)) throw Error();
      signal.throwIfAborted();
      step = "아이폰에서 전송 준비";
      ({id} = await cable.begin({job:JSON.stringify({operation_ref:op, request:response.request})}));
      setMessage("Mac에서 해설을 확인하는 동안 이 화면을 열어 두세요.");
      step = "Mac 응답 확인";
      const deadline = Date.now() + 240000;
      while (Date.now() < deadline) {
        await new Promise(resolve => setTimeout(resolve, 1200));
        signal.throwIfAborted();
        const reply = await cable.receive({id});
        if (!reply.ready) continue;
        const answer:unknown = JSON.parse(reply.answer ?? "");
        if (!object(answer)) throw Error();
        if (answer.status === "no_grounded_output") { setMessage("근거가 충분한 해설을 만들지 못했어요. 기존 점검 안내를 확인해 주세요."); return; }
        if (answer.status !== "generated" || !object(answer.result) || answer.result.operation_ref !== op || typeof answer.signature !== "string") throw Error();
        setMessage("이 점검에 해설을 저장하고 있어요.");
        step = "해설 저장";
        const saved = await client("intake",{command:"save_slm_result",operation_ref:op,result:answer.result,signature:answer.signature},signal);
        if (!object(saved) || saved.status !== "explanation_saved") throw Error();
        setMessage("해설을 저장했어요. 홈에서 최근 점검을 열어 확인하세요.");
        return;
      }
      throw Error();
    } catch {
      if (!signal.aborted) setMessage(step + " 단계에서 멈췄어요. 다시 시도해 주세요.");
    } finally {
      if (id) await cable.close({id}).catch(() => {});
      if (active.current === abort) active.current = null;
      if (!signal.aborted) setBusy(false);
    }
  }
  return <main className="miray-main"><h1>최근 점검 해설</h1>
    <p>연결된 Mac에서 최근 점검 한 건의 제품과 답변을 읽고 해설을 만들어요.</p>
    <button disabled={busy} onClick={()=>void run()}>Mac에서 해설 확인</button>
    <button onClick={onClose}>홈으로</button><p role="status">{message}</p></main>;
}
