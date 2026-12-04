"""Version 14 safety-question adapter; pinned v10 remains unchanged."""
from copy import deepcopy

from ..dev_afa.decision import observation
from ..dev_afa import review_questions_adapter
from ..dev_afa.review_questions_adapter import contract
from .member_review_questions import presented, remembered as remembered_safety, risk_keys, pair, unresolved_prior_instruction, POLICY as CLARITY
from ..dev_afa.v5_policy import Budget, policy_config, fingerprint


class UnavailablePinnedContract(ValueError):
    """Valid stored policy whose execution contract is no longer installed."""


def walk(env, review, *, doc=None, prune=False):
    from .member_afa import _control
    from . import member_context
    if env.get('weekly_moisture'):
        from . import member_weekly_moisture as planner
    elif env.get('focused_questions'):
        from . import member_focused_questions as planner
    elif 'dryness_episode' in env:
        from . import member_dryness as planner
    else:
        planner = review_questions_adapter
    env = {**env, "review_day": review["day"], "memory_risk_keys": risk_keys(doc)}
    policy = review.get("policy_snapshot")
    if policy is None:
        policy = deepcopy(policy_config())
        review["policy_snapshot"] = policy
        review["policy_hash"] = fingerprint(policy)
        review["contract"] = current_contract = contract(env, policy)
    else:
        current_contract = contract(env, policy)
    if review.get("policy_hash") != fingerprint(policy):
        raise ValueError("Pinned AFA policy hash mismatch")
    if review.get("contract") != current_contract:
        raise UnavailablePinnedContract("Pinned AFA contract is unavailable; do not reinterpret the saved session")
    answers, reused = member_context.seed(env, review, doc) if doc and "memory" in review else ({}, [])
    accepted, controls = [], []
    env = {**env, "plan_constraints": review.get("plan_constraints", {}),
           "memory_risks": bool(review.get("memory", {}).get("risks")),
           "blocked_prior_instructions": unresolved_prior_instruction(doc),
           "memory_safety_question": {"text": member_context.POLICY["safety_question"],
               "choices": {"ordinary": "둘 다 없어요", "exception": "있어요", "unknown": "잘 모르겠어요", "skipped": "건너뛰기"}},
           "memory_safety_hold": member_context.POLICY["safety_hold"]}
    for q, item in reused:
        key = q["id"]
        value = review.get("corrections", {}).get(key, item["value"])
        if value not in q["choices"]:
            raise ValueError("Invalid remembered correction")
        if key in review.get("corrections", {}):
            answers[key] = observation(value, 0, at=review["day"])
        control = _control(q, env)
        control["text"] = "이전 확인 (" + item["confirmed_at"] + ") · " + control["text"]
        controls.append({**control, "current": value})
    for key, value in review["history"]:
        view = planner.snapshot(env, answers, policy=policy, versions=current_contract, include_plan=False)
        q = view.questions.get(key)
        habit = ("|" in key or key.startswith("plan_single:")) and key in view.questions
        if not q or (not habit and not q.eligible) or value not in q.choices or key in answers:
            if prune:
                continue
            raise ValueError("Answer is outside the current v5 acquisition path")
        answers[key] = observation(value, len(answers) + 1, at=review["day"])
        controls.append({**_control(q.public(), env), "current": value})
        accepted.append([key, value])
    issued = review.setdefault("issued_questions", [])
    pending = review.get("pending_question")
    limits = policy["operating_limits"]
    def step(credit):
        count = len(issued) - int(bool(credit))
        burden = sum(x["cost"] for x in issued) - (credit["cost"] if credit else 0)
        budget = Budget(None if limits["questions"] is None else max(0, limits["questions"] - count),
                        None if limits["burden"] is None else max(0, limits["burden"] - burden))
        return planner.select({**env, "plan_constraints": review.get("plan_constraints", {})}, answers,
                      policy=policy, budget=budget, stopped=review.get("user_stopped", False),
                      prior_omissions=review.get("omitted_targets", ()), versions=current_contract)
    result = step(pending)
    q = result["question"]
    if pending and (not q or q["id"] != pending["id"]):
        # An unanswered question still consumed presentation burden. Correcting
        # a prior answer must not refund it when a different question appears.
        result = step(None)
        q = result["question"]
        pending = None
        review.pop("pending_question", None)
    if q and not pending:
        record = {"id": q["id"], "cost": q["cost"], "sequence": len(issued) + 1,
                  "policy_hash": review["policy_hash"]}
        issued.append(record)
        review["pending_question"] = dict(record)
    if not q:
        review.pop("pending_question", None)
    review["omitted_targets"] = result["acquisition"]["optional_omissions"]
    result["question_accounting"] = {"offered_count": len(issued), "offered_burden": sum(x["cost"] for x in issued),
                                     "answered_count": len(accepted), "status": "design_cost_not_measured_time"}
    for item in result["execution_plan"].get("editable_actions", []):
        key = item["action_key"]
        controls.append({"path": "plan.constraint:" + key, "text": item["text"],
                         "options": ["NOW", "BLOCKED", "DECLINED"],
                         "labels": {"NOW": "실행할 수 있어요",
                                    "BLOCKED": "지금 실행하기 어려워요", "DECLINED": "이 행동은 원하지 않아요"},
                         "current": review.get("plan_constraints", {}).get(key, {}).get("placement", "NOW")})
    if q:
        controls.append({"path": "afa.stop", "text": "이번 점검 마치기", "options": ["stop"],
                         "labels": {"stop": "확인한 내용으로 마칠게요"}, "current": "continue"})
    elif review.get("user_stopped"):
        controls.append({"path": "afa.resume", "text": "남은 확인 이어가기", "options": ["resume"],
                         "labels": {"resume": "이어서 확인할게요"}, "current": "stopped"})
    if q and any(q["id"].endswith(f) for f in CLARITY["fields"]):
        q = {**q, "field": next(f for f in CLARITY["fields"] if q["id"].endswith(f))}
        result["question"] = presented(q, doc)
    return result, controls, accepted


def edit(bridge, original, key, value):
    from .member_afa import _environment
    doc = deepcopy(original)
    review = doc["afa_review"]
    current, controls, _ = walk(_environment(bridge, doc), review, doc=doc)
    if key.startswith("plan.constraint:"):
        control = next((c for c in controls if c["path"] == key), None)
        if not control or value not in control["options"]:
            raise ValueError("Execution constraint was not offered")
        action = key.removeprefix("plan.constraint:")
        review.setdefault("plan_constraints", {})[action] = {"placement": value, "reason_ref": "user_report"}
        _, _, review["history"] = walk(_environment(bridge, doc), review, doc=doc, prune=True)
        return doc
    if key == "afa.resume":
        if value != "resume" or not review.get("user_stopped"):
            raise ValueError("Invalid resume request")
        review["user_stopped"] = False
        return doc
    if key == "afa.stop":
        if value != "stop":
            raise ValueError("Invalid stop request")
        review["user_stopped"] = True
        return doc
    if key in ("context.discomfort", "context.concern", "context.goal"):
        field = key.split(".")[1]
        from .onboarding import CONTEXT
        if value not in CONTEXT[field] and not (field == "concern" and value == "recent_breakout"):
            raise ValueError("Invalid context correction")
        doc = bridge.edit(doc, {key: "other" if value == "recent_breakout" else value})
        review = doc["afa_review"]
        if field == "concern":
            review["care_concern_checked"] = True
            review["recent_change_concern"] = value == "recent_breakout"
    else:
        from . import member_context
        reused = member_context.seed(_environment(bridge, doc), review, doc)[1] if "memory" in review else []
        remembered = next((q for q, _ in reused if q["id"] == key), None)
        if remembered:
            if value not in remembered["choices"]:
                raise ValueError("Invalid remembered answer")
            review.setdefault("corrections", {})[key] = value
            _, _, accepted = walk(_environment(bridge, doc), review, doc=doc, prune=True)
            review["history"] = accepted
            return doc
        prior = next((item for item in review["history"] if item[0] == key), None)
        if prior is not None:
            controls = walk(_environment(bridge, doc), review, doc=doc)[1]
            control = next((c for c in controls if c["path"] == key), None)
            if not control or value not in control["options"]:
                raise ValueError("Invalid v5 correction")
            prior[1] = value
        else:
            q = current["question"]
            if not q or q["id"] != key or value not in q["choices"]:
                raise ValueError("Answer was not offered")
            if value == "changed":
                review.setdefault("changed_safety", []).append(key)
                review.pop("pending_question", None)
                return doc
            if value == "same":
                value = remembered_safety(doc)[key]["value"]
            review["history"].append([key, value])
            review.pop("pending_question", None)
            if key == "memory_safety":
                review["memory_safety"] = value
    _, _, accepted = walk(_environment(bridge, doc), review, doc=doc, prune=True)
    review["history"] = accepted
    vals = dict(accepted)
    review["memory_safety"] = "ordinary" if not unresolved_prior_instruction(doc) and all(vals.get(k) == "ordinary" for k in pair("memory_safety")) else None
    return doc
