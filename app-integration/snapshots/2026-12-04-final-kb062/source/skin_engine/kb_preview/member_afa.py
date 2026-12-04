"""Whole-routine selection inside the authenticated, metered member workflow."""
from copy import deepcopy
from datetime import date
from functools import lru_cache
from zoneinfo import ZoneInfo

from ..dev_afa.decision import TOPICS, RoutineDecision, observation
from ..dev_afa.whole import POLICY, prepare, select
from .app_bridge import canonical, digest
from .member_result import SCHEMA, stored_bytes, review_summary

LEGACY_VERSION = "member-whole-afa-v1"
DRYNESS_VERSION = "member-whole-afa-v2"
BREAKOUT_VERSION = "member-whole-afa-v3"
UNKNOWN_VERSION = "member-whole-afa-v4"
SELECTION_VERSION = "member-whole-afa-v5"
LABEL_VERSION = "member-whole-afa-v6"
REMOVAL_VERSION = "member-whole-afa-v7"
MEMORY_VERSION = "member-whole-afa-v8"
VERSION = "member-whole-afa-v9"
ADAPTIVE_VERSION = "member-whole-afa-v10"
CLARITY_VERSION = "member-whole-afa-v11"
CLARITY_ADAPTIVE_VERSION = "member-whole-afa-v12"
REVIEW_VERSION = "member-whole-afa-v13"
REVIEW_ADAPTIVE_VERSION = "member-whole-afa-v14"
CARE_VERSION = "member-whole-afa-v15"
CARE_ADAPTIVE_VERSION = "member-whole-afa-v16"


@lru_cache(maxsize=2)
def _judges(bridge):
    return {topic: RoutineDecision(bridge, topic, member_candidate=True) for topic in TOPICS}


def begin(doc, now, concern, *, policy_version=None, bridge=None, focused_questions=True):
    from ..dev_afa.v5_policy import policy_config
    candidate = policy_config()
    version = policy_version or (ADAPTIVE_VERSION if candidate["member_default_enabled"] else CARE_VERSION)
    if version not in (VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION):
        raise ValueError("Unsupported new member AFA version")
    doc["afa_review"] = {"version": version, "day": now.astimezone(ZoneInfo("Asia/Seoul")).date().isoformat(),
                         "recent_change_concern": concern == "recent_breakout", "history": []}
    if bridge is not None and version in (CARE_VERSION, CARE_ADAPTIVE_VERSION):
        from .member_dryness import binding
        from .member_product_facts import capture
        if focused_questions:
            from .member_focused_questions import binding as focus_binding
            from . import member_weekly_moisture
            doc["afa_review"]["focused_question_contract"] = focus_binding()
            doc["afa_review"]["weekly_moisture_contract"] = member_weekly_moisture.binding()
        capture(doc, bridge)
        doc["afa_review"]["dryness_episode_contract"] = binding()


def _environment(bridge, doc):
    review = doc["afa_review"]
    if review["version"] not in (LEGACY_VERSION, DRYNESS_VERSION, BREAKOUT_VERSION, UNKNOWN_VERSION, SELECTION_VERSION, LABEL_VERSION, REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION):
        raise ValueError("Unsupported member AFA policy")
    from .member_product_facts import evaluation_bridge
    judges = _judges(bridge)
    bridge = evaluation_bridge(bridge, doc)
    pin = review.get("dryness_episode_contract")
    focused = pin is not None and doc["context"].get("concern") == "dryness" and not review["recent_change_concern"]
    if focused:
        from . import member_dryness
        if pin != member_dryness.binding():
            from .member_afa_v5 import UnavailablePinnedContract
            raise UnavailablePinnedContract("Original dryness episode contract required")
    env = prepare(judges, bridge, doc, date.fromisoformat(review["day"]),
                  review_dryness=review["version"] != LEGACY_VERSION, review_removal=review["version"] in (REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION),
                  review_plans=focused or review["version"] in (ADAPTIVE_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_ADAPTIVE_VERSION))
    if (focused and env["context"].get("concern") == "dryness" and not env["eyes"]
            and (env.get("prior") or {}).get("kind") != "eye"):
        env["dryness_episode"] = member_dryness.context(env, doc, bridge)
    env["explore_unknowns"] = review["version"] in (UNKNOWN_VERSION, SELECTION_VERSION, LABEL_VERSION, REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION)
    env["automatic_review"] = review["version"] in (VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION)
    env["selection_defaults"] = review["version"] in (SELECTION_VERSION, LABEL_VERSION, REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION)
    env["removal_label_review"] = review["version"] == LABEL_VERSION
    if review["recent_change_concern"]:
        if review["version"] in (BREAKOUT_VERSION, UNKNOWN_VERSION, SELECTION_VERSION, LABEL_VERSION, REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION):
            from ..dev_afa.breakout import product_context
            env["breakout"] = product_context(bridge, doc)
        env["context"] = {**env["context"], "concern": "recent_breakout"}
    env["care_concern_checked"] = review.get("care_concern_checked", False)
    env["precaution_care"] = review["version"] in (CARE_VERSION, CARE_ADAPTIVE_VERSION)
    if "focused_question_contract" in review:
        from . import member_focused_questions
        pin = review["focused_question_contract"]
        env["ask_actual_removal"] = pin == member_focused_questions.binding()
        env["routine_foam"] = env["ask_actual_removal"] or pin == member_focused_questions.binding(previous_foam=True)
        if not env["routine_foam"] and review["focused_question_contract"] != member_focused_questions.binding(legacy=True):
            from .member_afa_v5 import UnavailablePinnedContract
            raise UnavailablePinnedContract("Original focused question contract required")
        env["focused_questions"] = True
        if "weekly_moisture_contract" in review:
            from . import member_weekly_moisture
            env["weekly_moisture_binary"] = review["weekly_moisture_contract"] == member_weekly_moisture.binding()
            compact_days = (env["weekly_moisture_binary"]
                            or review["weekly_moisture_contract"] == member_weekly_moisture.binding(compact_legacy=True))
            explicit_days = review["weekly_moisture_contract"] == member_weekly_moisture.binding(explicit_legacy=True)
            if not compact_days and not explicit_days and review["weekly_moisture_contract"] != member_weekly_moisture.binding(legacy=True):
                from .member_afa_v5 import UnavailablePinnedContract
                raise UnavailablePinnedContract("Original weekly moisture contract required")
            env["weekly_moisture"] = member_weekly_moisture.schedule(doc, bridge.engine.catalog, explicit=explicit_days, compact=compact_days)
    return env


def _walk(env, review, *, doc=None, prune=False):
    if review["version"] in (REVIEW_VERSION, CARE_VERSION):
        from .member_review_questions import walk
        return walk(env, review, doc=doc, prune=prune)
    if review["version"] == CLARITY_VERSION:
        from .member_question_clarity import walk
        return walk(env, review, doc=doc, prune=prune)
    from . import member_context
    answers, reused = member_context.seed(env, review, doc) if doc and 'memory' in review else ({}, [])
    controls = []
    for q, item in reused:
        key = q['id']
        value = review.get('corrections', {}).get(key, item['value'])
        if value not in q['choices']:
            raise ValueError('Invalid context correction')
        if key in review.get('corrections', {}):
            answers[key] = observation(value, 0, at=review['day'])
        control = _control(q, env)
        prefix = '이번 점검에서 수정 · ' if key in review.get('corrections', {}) else '이전 확인 (' + item['confirmed_at'] + ') · '
        control['text'] = prefix + control['text']
        controls.append({**control, 'current': value})
    accepted = []
    safety = review.get('memory_safety')
    if review.get('memory', {}).get('risks'):
        q = dict(id='memory_safety', scope=None, text=member_context.POLICY['safety_question'],
                 choices={'ordinary':'둘 다 없어요', 'exception':'있어요', 'unknown':'잘 모르겠어요', 'skipped':'건너뛰기'})
        if safety is not None:
            controls.append({**_control(q, env), 'current':safety})
        if safety != 'ordinary':
            return dict(question=q if safety is None else None, decisions=[],
                        withheld=[member_context.POLICY['safety_hold']], policy=POLICY['version'],
                        kind='ASK' if safety is None else 'ABSTAIN'), controls, []
    if safety == 'ordinary' and env['context'].get('discomfort') == 'none':
        for judge, base in env['groups']:
            answers[base['target']+'|'+judge.guard] = observation('ordinary', 0, at=review['day'])
    def next_step():
        return select(env, answers, max(0, POLICY["budget"] - len(accepted) - int(safety is not None)))
    independent = member_context.habit_questions(env) if review['version'] in (MEMORY_VERSION, VERSION, CLARITY_VERSION) else {}
    for key, value in review["history"]:
        q = next_step()["question"]
        if key in independent and (not q or q['id'] != key):
            # A changed answer can alter question order without making an
            # already explicit, same-scope habit unknown again.
            q = independent[key]
        if not q or q["id"] != key or value not in q["choices"] or key in answers:
            if prune:
                continue
            raise ValueError("Answer is outside the offered AFA path")
        answers[key] = observation(value, len(answers) + 1, at=review["day"])
        control = _control(q, env)
        control["labels"][value] = q["choices"][value]
        controls.append({**control, "current": value})
        accepted.append([key, value])
    return next_step(), controls, accepted


def _control(q, env):
    if env.get('focused_questions') and 'conflicting' in q['choices']:
        q = {**q, 'choices': {k:v for k,v in q['choices'].items() if k!='conflicting'}}
    name = env["names"].get(q["scope"])
    return {"path": q["id"], "text": (name + " · " if name else "") + q["text"],
            "options": list(q["choices"]), "labels": {key: label for key, label in q["choices"].items()
                if q["id"] != "breakout_catalog" or not (key.startswith("s") and key != "skipped")}}


def edit(bridge, original, key, value):
    if value == "conflicting" and "focused_question_contract" in original["afa_review"]:
        raise ValueError("Internal observation state is not a member choice")
    if original["afa_review"]["version"] in (REVIEW_ADAPTIVE_VERSION, CARE_ADAPTIVE_VERSION):
        from .member_review_questions_v5 import edit as review_edit
        return review_edit(bridge, original, key, value)
    if original["afa_review"]["version"] in (REVIEW_VERSION, CARE_VERSION):
        from .member_review_questions import edit as review_edit
        return review_edit(bridge, original, key, value)
    if original["afa_review"]["version"] == CLARITY_ADAPTIVE_VERSION:
        from .member_afa_clarity_v5 import edit as clarity_adaptive_edit
        return clarity_adaptive_edit(bridge, original, key, value)
    if original["afa_review"]["version"] == CLARITY_VERSION:
        from .member_question_clarity import edit as clarity_edit
        return clarity_edit(bridge, original, key, value)
    if original["afa_review"]["version"] == ADAPTIVE_VERSION:
        from .member_afa_v5 import edit as adaptive_edit
        return adaptive_edit(bridge, original, key, value)
    doc = deepcopy(original)
    review = doc["afa_review"]
    history = review["history"]
    if key in ('context.discomfort','context.concern'):
        field=key.split('.')[1]
        allowed={'discomfort':['none','current','unknown','skipped'],
                 'concern':['none','dryness','friction','pilling','recent_breakout','other','unknown','skipped']}
        if value not in allowed[field]:raise ValueError('Invalid current context answer')
        doc=bridge.edit(doc,{key:'other' if value=='recent_breakout' else value})
        review=doc['afa_review']
        if field=='concern':review['recent_change_concern']=value=='recent_breakout'
        _,_,review['history']=_walk(_environment(bridge,doc),review,doc=doc,prune=True)
        return doc
    if 'memory' in review:
        from . import member_context
        env = _environment(bridge, doc)
        _, reused = member_context.seed(env, review, doc)
        if key == 'memory_safety' and review['memory']['risks']:
            if value not in ('ordinary','exception','unknown','skipped'):
                raise ValueError('Invalid safety confirmation')
            review['memory_safety'] = value
            _, _, review['history'] = _walk(env, review, doc=doc, prune=True)
            return doc
        q = next((q for q, _ in reused if q['id'] == key), None)
        if q:
            if value not in q['choices']:
                raise ValueError('Invalid remembered answer')
            review.setdefault('corrections', {})[key] = value
            _, _, review['history'] = _walk(env, review, doc=doc, prune=True)
            return doc
    for item in history:
        if item[0] == key:
            if item[1] == value:
                return doc
            item[1] = value
            _, _, review["history"] = _walk(_environment(bridge, doc), review, doc=doc, prune=True)
            break
    else:
        if review['version'] in (MEMORY_VERSION, VERSION, CLARITY_VERSION):
            selected, _, _ = _walk(_environment(bridge, doc), review, doc=doc)
            q = selected['question']
            if not q or q['id'] != key or value not in q['choices']:
                raise ValueError('Answer is outside the offered AFA path')
        history.append([key, value])
    return doc


def assess(bridge, doc, *, explanation_provider=None):
    adaptive = doc["afa_review"]["version"] in (ADAPTIVE_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_ADAPTIVE_VERSION)
    if adaptive:
        doc = deepcopy(doc)
    env = _environment(bridge, doc)
    if adaptive:
        if doc["afa_review"]["version"] in (REVIEW_ADAPTIVE_VERSION, CARE_ADAPTIVE_VERSION):
            from .member_review_questions_v5 import walk
        elif doc["afa_review"]["version"] == CLARITY_ADAPTIVE_VERSION:
            from .member_afa_clarity_v5 import walk
        else:
            from .member_afa_v5 import walk
        result, controls, _ = walk(env, doc["afa_review"], doc=doc)
    else:
        result, controls, _ = _walk(env, doc["afa_review"], doc=doc)
    q = result["question"]
    questions = [_control(q, env)] if q else []
    context=doc['context']
    for field,text,options,labels in [
        ('discomfort','지금 피부에 불편감이 있나요?', ['none','current','unknown','skipped'],
         {'none':'없어요','current':'있어요','unknown':'잘 모르겠어요','skipped':'건너뛰기'}),
        ('concern','오늘 어떤 점이 신경 쓰이나요?', ['none','dryness','friction','pilling','recent_breakout','other','unknown','skipped'],
         {'none':'특별히 없어요','dryness':'건조함','friction':'문지름','pilling':'밀림','recent_breakout':'최근 트러블','other':'그 밖의 고민','unknown':'잘 모르겠어요','skipped':'건너뛰기'})]:
        if field == "concern" and doc["afa_review"]["version"] in (SELECTION_VERSION, LABEL_VERSION, REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION):
            labels["friction"] = "세안 방법이 궁금해요"
        current='recent_breakout' if field=='concern' and doc['afa_review']['recent_change_concern'] else context[field]
        controls.append(dict(path='context.'+field,text=text,options=options,labels=labels,current=current))
    if doc['afa_review']['version'] in (REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION):
        controls.append(dict(path='context.goal', text='점검 목적',
            options=['review','comfort','combination','detail'],
            labels={'review':'현재 루틴 확인','comfort':'불편한 사용 살피기',
                    'combination':'함께 쓰는 방법 확인','detail':'선택적 상세 점검'},
            current=context['goal']))
    actions = []
    for d in result["decisions"]:
        targets = [uid for uid in (d.get("target") or "").split(",") if uid in env["names"]]
        actions.append({"action_id": d["id"], "action": d["text"], "scope_label": " / ".join(env["names"][i] for i in targets),
                        "bucket": "maintain" if d["id"].startswith("keep") or d["id"] == "maintain" else "adjust",
                        "use_ids": targets, "card_ids": [d["card"]], "source_ids": d["evidence"],
                        "observations": [], "kb_version": bridge.engine.legacy.kb['metadata']['version']})
    display = {"schema": SCHEMA, "policy": doc["afa_review"]["version"], "planner": result["policy"],
               "kb_version": bridge.engine.legacy.kb['metadata']['version'],
               "kb_sha256": bridge.engine.legacy.sha, "input_hash": digest(doc),
               "catalog_sha256": doc["catalog_sha256"], "product_versions": doc["product_versions"],
               "selection": {"mode": doc["afa_review"]["version"], "action": {"ASK":"ask","DECIDE":"present","ABSTAIN":"hold"}[result["kind"]],
                             "model_revision": None, "model_called": False, "validated": False},
               "guidance": [], "cards": [], "action_review": None, "questions": questions,
               "behavior_guidance": {"version":"poppy-behavior-guidance-v2", "actions":actions,
                                     "unresolved_concerns":result["withheld"]},
               "afa_evidence": [{"card": d["card"], "target": d.get("target"), "fields": d["fields"],
                                 "sources": d["evidence"]} for d in result["decisions"]]}
    if adaptive:
        # This stays in the existing encrypted personal-result path. No copy
        # is sent to telemetry or a research store.
        display["afa_v5"] = {key: result[key] for key in (
            "control", "stop_trigger", "judgment", "acquisition", "execution_plan", "trigger_flags",
            "policy_hash", "versions", "audit", "snapshot", "question_accounting")}
        if result["control"] == "STOP" and result["judgment"]["status"] == "PARTIAL":
            display["behavior_guidance"]["unresolved_concerns"] = list(dict.fromkeys([
                *result["withheld"], "아직 확인하지 못한 조건이 있어 이번 안내는 확인된 범위에 한정돼요."]))
    if 'memory' in doc['afa_review']:
        display['context_sources'] = doc['afa_review']['memory']['sources']
        display['reused_context'] = [c['text'] + ' · ' + c['labels'].get(c['current'], c['current'])
                                     for c in controls if c['text'].startswith('이전 확인 (')]
    from . import member_product_facts
    pair_review = doc['afa_review'].get('catalog_pair_review')
    if pair_review is not None and pair_review != member_product_facts.PAIR_REVIEW:
        raise ValueError('Unsupported catalog pair review')
    display_bridge = member_product_facts.evaluation_bridge(bridge, doc) if pair_review else bridge
    evaluated = display_bridge.evaluate(doc)
    if pair_review and "dryness_episode" not in env:
        checks = member_product_facts.pair_checks(doc, evaluated, env, display)
        notes = display['behavior_guidance']['unresolved_concerns']
        notes[:0] = [item['text'] for item in checks]
        display['afa_evidence'].extend(
            {'card':item['card'], 'target':','.join(dict.fromkeys(uid for pair in item['scopes'] for uid in pair)),
             'fields':{'catalog_product_versions':item['products'], 'registered_use_pairs':item['scopes']},
             'sources':item['sources']} for item in checks)
    display['uses'] = [{k:u.get(k) for k in ('id','product_id','session','site','temporary_name')}
                       for u in evaluated['engine_input']['uses']]
    display['review_summary'] = review_summary(doc,display)
    if (doc["afa_review"]["version"] in (LABEL_VERSION, REMOVAL_VERSION, MEMORY_VERSION, VERSION, ADAPTIVE_VERSION, CLARITY_VERSION, CLARITY_ADAPTIVE_VERSION, REVIEW_VERSION, REVIEW_ADAPTIVE_VERSION, CARE_VERSION, CARE_ADAPTIVE_VERSION) and not doc["afa_review"]["recent_change_concern"]
            and context["concern"] == "friction"):
        display["review_summary"]["concern"] = "세안 방법"
    if "recommendation_contract" in doc["afa_review"]:
        from .member_result import PLAN_SCHEMA
        # Old binaries reject this protected schema instead of passing an
        # unfamiliar private plan through their legacy v11 public projection.
        display['schema'] = PLAN_SCHEMA
        from .recommendation_plan import build
        from .recommendation_explanations import generate, assemble
        from .field_context import validate as validate_context, attach
        has_context = validate_context(doc)
        plan = build(doc, result, display, env, controls, bridge)
        if has_context and not questions:
            attach(plan, doc, env, controls, display)
            from .member_product_facts import attach_to_context
            attach_to_context(plan, doc)
        if plan['invalidated_scopes']:
            invalid = {u['unit_id'] for u in plan['invalidated_scopes']}
            display['behavior_guidance']['actions'] = [a for a in display['behavior_guidance']['actions']
                if (','.join(a['use_ids']) or 'None') + ':' + a['action_id'] not in invalid]
            display['behavior_guidance']['unresolved_concerns'] = plan['unresolved']
            display['review_summary'] = review_summary(doc, display)
        display["recommendation_plan"] = plan
        if questions:
            display["recommendation_view"] = assemble(plan)
            display["explanation_trace"] = {"calls": 0, "candidate_valid_units": 0, "displayed_generated_units": 0, "elapsed_ms": 0}
        else:
            if has_context:
                from .context_explanations import generate
            view, trace, _ = generate(plan, explanation_provider)
            display["recommendation_view"], display["explanation_trace"] = view, trace
    encoded = canonical(display).encode()
    stored_bytes(encoded)
    return {"input": doc, "questions": questions, "answer_controls": controls, "afa_display": encoded}
