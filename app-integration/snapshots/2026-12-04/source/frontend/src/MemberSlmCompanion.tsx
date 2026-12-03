import {useEffect, useRef, useState} from "react";
import {CapacitorHttp} from "@capacitor/core";
import {asHistory, object, type MemberKbClient} from "./memberKbReview";

// Built only into the private Mac simulator companion. The member session
// stays inside the regular authenticated client for both AWS requests.
export default function MemberSlmCompanion({client}:{client:MemberKbClient}) {
  const [watch, setWatch] = useState(false);
  const [cycle, setCycle] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const last = useRef<string | null>(null);
  useEffect(() => {
    last.current = null;
    return () => {last.current = null;};
  }, [client]);
  useEffect(() => {
    if (!watch && cycle === 0) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function check() {
      const signal = abort.signal;
      try {
        setBusy(true);
        setMessage("최근에 저장한 점검을 확인하고 있어요.");
        const history = asHistory(await client("read", {command:"latest_summary"}, signal));
        const op = history.records[0]?.operation_ref;
        if (!op || op === last.current) {
          setMessage(op ? "최근 점검을 확인했어요." : "저장한 점검이 없어요.");
          return;
        }
        const job = await client("read", {command:"slm_request", operation_ref:op}, signal);
        if (!object(job)) throw new Error();
        if (job.status === "explanation_saved" || job.status === "context_unavailable") {
          last.current = op;
          setMessage(job.status === "explanation_saved" ? "이미 해설을 저장한 점검이에요." : "이전 버전에서 저장해 모델에 전달할 정보가 없어요.");
          return;
        }
        if (job.status !== "completed" || !object(job.request)) throw new Error();
        setMessage("Mac에서 점검 해설을 만들고 있어요.");
        signal.throwIfAborted();
        const reply = await CapacitorHttp.post({
          url:"http://127.0.0.1:4193/review", disableRedirects:true,
          headers:{"Content-Type":"application/json", Authorization:"Bearer " + import.meta.env.VITE_MAC_WORKER_KEY},
          connectTimeout:5000, readTimeout:90000, responseType:"json",
          data:{operation_ref:op, request:job.request},
        });
        signal.throwIfAborted();
        if (reply.status !== 200 || !object(reply.data)) throw new Error();
        if (reply.data.status === "no_grounded_output") {
          last.current = op;
          setMessage("해설을 확인할 근거가 부족해 기존 점검 안내를 유지했어요.");
          return;
        }
        if (reply.data.status !== "generated" || !object(reply.data.result) || typeof reply.data.signature !== "string") throw new Error();
        const saved = await client("intake", {command:"save_slm_result", operation_ref:op,
          result:reply.data.result, signature:reply.data.signature}, signal);
        if (!object(saved) || saved.status !== "explanation_saved") throw new Error();
        last.current = op;
        setMessage("해설을 저장했어요. 아이폰에서 이 점검을 열어 보세요.");
      } catch {
        if (!signal.aborted) setMessage("점검을 처리하지 못했어요. Mac 모델과 계정 연결을 확인한 뒤 다시 시도해 주세요.");
      } finally {
        if (!signal.aborted) {
          setBusy(false);
          if (watch) timer = setTimeout(() => {void check();}, 5 * 60_000);
        }
      }
    }
    void check();
    return () => {abort.abort(); clearTimeout(timer);};
  }, [client, cycle, watch]);
  return <main className="miray-main"><h1>Mac 루틴 해설</h1>
    <p>이 계정에서 가장 최근에 저장한 점검으로 해설을 만들어요.</p>
    <button disabled={busy} onClick={() => {last.current = null; setCycle(n => n + 1);}}>최근 점검 확인</button>
    <label><input type="checkbox" checked={watch} disabled={busy}
      onChange={event => {setCycle(0); setWatch(event.target.checked);}}/>5분마다 최근 점검 확인</label>
    <p role="status">{message}</p>
  </main>;
}
