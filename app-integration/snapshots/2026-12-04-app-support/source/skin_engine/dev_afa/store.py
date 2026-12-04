"""Persist one scoped review per confirmed use inside the existing synthetic account."""
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4

from ..kb_preview.app_bridge import digest
from ..kb_preview.app_store import Conflict
from .decision import STATUS_TEXT, observation, scoped_state
from .policy import control


def now():
    return datetime.now(ZoneInfo("Asia/Seoul"))


def scope_stamp(uid, doc, base, judges, role, day):
    return digest([uid, doc["revision"], doc["portfolio_revision"], doc["portfolio_fingerprint"], doc["rows"],
                      doc["context"], doc["context_confirmation"], doc["morning_water_only"],
                      base, [j.versions for j in judges.values() if j.role == role], day.isoformat()])


def dispatch(judges, bridge, account_state, action, payload):
    topic = payload.get("topic", "cleansing")
    judge = judges[topic]
    doc = account_state["current"]
    if doc is None or not bridge.confirmed(doc) or payload.get("draft_revision") != doc["revision"]:
        raise Conflict("달라진 루틴을 다시 열고 확인해 주세요.")
    if doc["portfolio_revision"] != account_state["portfolio"]["revision"]:
        raise Conflict("현재 제품 목록을 다시 확인해 주세요.")
    uid = payload["target"]
    base = scoped_state(bridge, doc, uid, judge.role)
    timestamp = now()
    for value in base["facts"].values():
        if value.get("source") == "user_report" and value.get("observed_at"):
            if datetime.fromisoformat(value["observed_at"]).date() != timestamp.date():
                value["state"] = "stale"
    context = scope_stamp(uid,doc,base,judges,judge.role,timestamp.date())
    sessions = account_state.setdefault("routine_afa_reviews", {})
    scope_key = uid if topic == "cleansing" else f"{uid}:{judge.role}"
    scope = sessions.get(scope_key)
    if scope is None or scope["context"] != context or "topics" not in scope:
        if action != "open":
            raise Conflict("사용 회차나 근거 버전이 달라졌어요. 점검을 다시 열어 주세요.")
        scope = sessions[scope_key] = {
            "context": context, "revision": 0, "answers": {}, "topics": {}, "reset_previous": scope is not None or scope_key in account_state.get("afa_reviews", {}),
        }
    if action == "open" and topic not in scope["topics"]:
        scope["topics"][topic] = {
            "binding": uuid4().hex, "spent": 0, "stopped": False, "receipts": {},
            "presented": 0, "displayed": None, "reset_previous": scope["reset_previous"],
        }
    review = scope["topics"].get(topic)
    if review is None or action != "open" and payload.get("binding") != review["binding"]:
        raise Conflict("현재 점검을 다시 열어 주세요.")
    if action not in ("open", "answer", "correct", "stop", "resume"):
        raise ValueError("Unknown review action")

    def result():
        merged = {**base, "facts": {**base["facts"], **scope["answers"]}}
        return control(judge, merged, budget=judge.config["budget"] - review["spent"], stopped=review["stopped"])

    if action != "open":
        operation = [action, payload.get("revision"), payload.get("question"), payload.get("value")]
        if action == "resume" and not review["stopped"] and payload.get("request_id") not in review["receipts"]:
            raise Conflict("중단한 점검만 이어갈 수 있어요.")
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 80:
            raise ValueError("Missing submission ID")
        if request_id in review["receipts"]:
            if review["receipts"][request_id] != digest(operation):
                raise Conflict("이미 처리된 요청이에요.")
        else:
            if type(payload.get("revision")) is not int or payload["revision"] != scope["revision"]:
                raise Conflict("이전 화면의 응답이에요. 저장한 점검을 다시 열어 주세요.")
            revision = scope["revision"] + 1
            if action in ("answer", "correct"):
                key = payload["question"]
                q = judge.questions[key]
                value = payload["value"]
                if value not in q["choices"]:
                    raise ValueError("표시된 선택지를 확인해 주세요.")
                if action == "answer":
                    current = result()["question"]
                    if not current or current["id"] != key:
                        raise Conflict("현재 표시된 질문을 확인해 주세요.")
                    review["spent"] += q["cost"]
                elif q["field"] not in scope["answers"]:
                    raise Conflict("이번 점검에서 답한 항목을 선택해 주세요.")
                scope["answers"][q["field"]] = observation(value, revision, at=timestamp.isoformat())
                for view in scope["topics"].values():
                    view.pop("result", None)
                review["stopped"] = False
            else:
                review["stopped"] = action == "stop"
            review["reset_previous"] = False
            scope["revision"] = revision
            review["receipts"][request_id] = digest(operation)
    outcome = result()
    question = outcome["question"]
    display = [scope["revision"], question["id"]] if question else None
    if display and review["displayed"] != display:
        review["presented"] += 1
    review["displayed"] = display
    controls = []
    for q in judge.questions.values():
        answer = scope["answers"].get(q["field"])
        if answer:
            controls.append({**q, "value": answer["value"] if answer["state"] == "known" else answer["state"]})
    review["result"] = {k: outcome[k] for k in ("kind", "reason", "decisions", "basis", "missing", "withheld_scope")}
    review["versions"] = judge.versions
    if review["result"]["kind"] == "ABSTAIN":
        labels = {q["field"]: q["text"] for q in judge.questions.values()}
        needed = [labels[f] for f in outcome["missing"] if f in labels]
    else:
        needed = []
    return {**outcome, "reset_previous": review["reset_previous"], "needed": needed, "message": STATUS_TEXT.get(outcome["reason"], ""), "controls": controls,
            "target": uid, "binding": review["binding"], "revision": scope["revision"], "versions": judge.versions,
            "presented": review["presented"], "spent": review["spent"]}
