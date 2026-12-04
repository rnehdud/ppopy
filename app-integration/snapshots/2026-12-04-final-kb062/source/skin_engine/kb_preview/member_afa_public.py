"""App-only v10 projection after the original authorization/replay checks.

Never feed this lossy view into result_digest, protected storage or recovery.
Legacy result contracts pass through unchanged. Unknown internal fields are
excluded by allowlists, including nested objects in the public display.
"""
VERSION = "poppy-afa-public-v1"
QUESTION = {"path": None, "text": None, "options": [None], "labels": "strings", "current": None}
DISPLAY = {
    "schema": None, "policy": None, "kb_version": None,
    "questions": [QUESTION], "guidance": [{"text": None, "bucket": None}],
    "cards": [{"card": None, "title": None, "version": None, "status": None, "text": None,
               "sources": [None], "scope": [None], "source_details": [{"id": None, "title": None, "url": None}]}],
    "action_review": {"kind": None, "title": None, "body": None, "message": None, "question": None, "answer": None},
    "behavior_guidance": {"version": None, "unresolved_concerns": [None], "actions": [{
        "action_id": None, "action": None, "bucket": None, "scope_label": None,
        "use_ids": [None], "card_ids": [None], "source_ids": [None], "kb_version": None,
        "observations": [{"field": None, "value": None, "text": None}]}]},
    "uses": [{"id": None, "product_id": None, "session": None, "site": None, "temporary_name": None}],
    "reused_context": [None], "review_summary": {"concern": None, "routine": None, "result": None},
}


def _pick(value, shape):
    if value is None:
        return None
    if shape is None:
        if type(value) not in (str, int, float, bool):
            raise ValueError("Public scalar required")
        return value
    if shape == "strings":
        if type(value) is not dict or any(type(k) is not str or type(v) is not str for k, v in value.items()):
            raise ValueError("Public labels required")
        return dict(value)
    if isinstance(shape, list):
        if type(value) is not list:
            raise ValueError("Public list required")
        return [_pick(item, shape[0]) for item in value]
    if type(value) is not dict:
        raise ValueError("Public object required")
    return {k: _pick(value[k], sub) for k, sub in shape.items() if k in value}


def display_view(display):
    if "recommendation_view" in display:
        # Public shape is deliberately independent of the internal plan schema.
        # Never traverse its facts, condition bindings, audit or model trace.
        shape = {"core": {"plan_id": None, "plan_revision": None, "schema": None,
            "termination": None, "judgment": {"status": None}, "unresolved": [None],
            "items": [{"unit_id": None, "action_id": None, "core_text": None, "scope_label": None,
                "must_display": None, "decision_status": None, "execution_stage": None,
                "target": DISPLAY["uses"],
                "relations": [{"kind": None, "action_key": None, "review_ref": None}]}]},
            "explanations": [{"unit_id": None, "status": None, "text": None,
                "sources": [{"id": None, "kind": None, "title": None, "url": None}]}]}
        public = (display_view({k: v for k, v in display.items() if k != "recommendation_view"})
                  if display.get("policy") in ("member-whole-afa-v10", "member-whole-afa-v12", "member-whole-afa-v14", "member-whole-afa-v16") else _pick(display, DISPLAY))
        public["recommendation"] = _pick(display["recommendation_view"], shape)
        from .member_result import SCHEMA
        if 'context_display' in display.get('recommendation_plan', {}):
            from copy import deepcopy
            public['recommendation']['context'] = deepcopy(display['recommendation_plan']['context_display'])
        public['schema'] = SCHEMA  # existing outer display + explicit new inner contract
        if display.get("recommendation_plan", {}).get("invalidated_scopes") and "afa_status" in public:
            public["afa_status"].update(judgment="PARTIAL", all_required_resolved=False, all_target_resolved=False, plan_status="PARTIAL")
        return public
    if display.get("policy") not in ("member-whole-afa-v10", "member-whole-afa-v12", "member-whole-afa-v14", "member-whole-afa-v16"):
        if "afa_v5" in display:
            raise ValueError("Unsupported adaptive public contract")
        return display  # legacy is already the public contract; no payload copy
    internal = display["afa_v5"]
    public = _pick(display, DISPLAY)
    status = {
        "version": VERSION,
        "control": internal["control"], "stop_reason": internal["stop_trigger"],
        "judgment": internal["judgment"]["status"],
        "all_required_resolved": internal["acquisition"]["all_required_resolved"],
        "all_target_resolved": internal["acquisition"]["all_target_resolved"],
        "plan_status": internal["execution_plan"].get("status", "NEEDS_INFO"),
        "assignments": _pick(internal["execution_plan"].get("assignments", []),
                             [{"action_key": None, "placement": None}]),
    }
    public["afa_status"] = _pick(status, {"version": None, "control": None, "stop_reason": None,
        "judgment": None, "all_required_resolved": None, "all_target_resolved": None, "plan_status": None,
        "assignments": [{"action_key": None, "placement": None}]})
    plan = internal["execution_plan"]
    if "presentation" in plan:
        gaps = list(public.get("behavior_guidance", {}).get("unresolved_concerns", []))
        if not status["all_required_resolved"]:
            gaps.append("필수 조건이나 실행할 방법이 아직 확인되지 않은 부분이 있어요. 확인된 다른 안내는 함께 볼 수 있어요.")
        elif not status["all_target_resolved"]:
            gaps.append("현재 유효한 기본안은 있지만, 부담을 줄일 대안은 일부 확인되지 않았어요.")
        if plan.get("blocked") or plan.get("declined"):
            gaps.append("실행하기 어렵거나 원하지 않는 행동도 필요한 안내에서 제외하지 않았어요. 이 부분의 실행계획은 미완료예요.")
        public["afa_plan"] = {
            "version": "poppy-afa-plan-v1", "execution_observed": False,
            "items": _pick(plan["presentation"], [{"action_key": None, "text": None, "placement": None, "selected": None,
                "next_step_trigger_ref": None, "delay_permission_ref": None}]),
            "unresolved": list(dict.fromkeys(gaps)),
            "burden_summary": "표시된 부담은 계획에 포함된 행동을 기준으로 해요. 실제 이행 시간·비용·피부 변화는 측정하지 않았어요.",
        }
    return public


def response_view(value):
    """Cover turn, completion and saved-read envelopes at the HTTP boundary."""
    for key in ("display", "result"):
        if isinstance(value.get(key), dict):
            display = display_view(value[key])
            if "recommendation_view" in value[key] or value[key].get("policy") in ("member-whole-afa-v10", "member-whole-afa-v12", "member-whole-afa-v14", "member-whole-afa-v16"):
                # Do not copy a large audit/snapshot just to discard it.
                return _pick(value, {"operation_ref": None, "step": None, "status": None,
                    "answer_controls": [QUESTION], "action_controls": {
                        "can_revise": None, "editing": None, "allow_change": None}}) | {key: display}
    return value
