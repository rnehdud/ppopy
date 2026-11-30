"""Versioned projection of existing decisions. No acquisition or clinical rules.

An atomic reviewed instruction remains an atomic core template, including its
exceptions. We never infer optionality or relations by parsing Korean copy.
All hashes and facts in this module belong in the protected result, not logs.
"""
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ..config_loader import load
from .app_bridge import digest
from .member_afa_v5 import UnavailablePinnedContract


def policy():
    return load("recommendation_explanation")


@lru_cache(maxsize=1)
def implementation():
    return digest([sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                   for name in ("recommendation_plan.py", "recommendation_explanations.py", "recommendation_slots.py")])


def binding():
    p = policy()
    # Display eligibility can be withdrawn without rewriting a historic result.
    return {"schema": p["version"], "mapping": p["mapping_version"],
            "implementation": implementation(),
            "mapping_sha256": digest(load("recommendation_plan_mapping")),
            "explanation_content_sha256": digest(load("recommendation_explanation_content")),
            "templates": digest([p["default_explanation_id"], p["default_explanation"]])}


def enable_new_review(review):
    if policy()["new_reviews_enabled"]:
        review["recommendation_contract"] = binding()


def validate_binding(review):
    if review.get("recommendation_contract") != binding():
        raise UnavailablePinnedContract("Original recommendation contract required")


def _facts(doc, env, controls):
    facts = {}
    for _, base in env["groups"]:
        uid = base["target"]
        for name, value in base["facts"].items():
            facts[uid + "|" + name] = {**deepcopy(value), "scope": uid, "field": name}
    review = doc["afa_review"]
    explicit = {k for k, _ in review["history"]} | set(review.get("corrections", {})) | {"context.discomfort", "context.concern"}
    if "memory" in review:
        from .member_context import seed
        for key, value in seed(env, review, doc)[0].items():
            facts[key] = {**deepcopy(value), "scope": key.split("|")[0] if "|" in key else None,
                          "field": key.split("|", 1)[-1]}
    # Final controls include accepted corrections and explicitly reused facts.
    # Only factual controls are eligible; stop/placement are never skin facts.
    for c in controls:
        key = c["path"]
        if key.startswith(("afa.", "plan.constraint:")) or "current" not in c:
            continue
        if key not in explicit:
            continue  # reused observation keeps its original date/provenance
        v = c["current"]
        facts[key] = {"value": v, "state": v if v in ("unknown", "skipped", "declined", "conflicting") else "known",
                      "source": "user_report", "scope": key.split("|")[0] if "|" in key else None,
                      "field": key.split("|", 1)[-1], "observed_at": doc["afa_review"]["day"],
                      "reference": key, "validity": "this_confirmed_review"}
    return facts


def build(doc, result, display, env, controls, bridge):
    validate_binding(doc["afa_review"])
    p = policy()
    facts = _facts(doc, env, controls)
    rules = {(j.card, r["id"]): r for j, _ in env["groups"] for r in j.rules}
    finite = load("recommendation_plan_mapping")["finite"]
    targets = deepcopy(result.get("snapshot", {}).get("targets", []))
    execution = result.get("execution_plan", {})
    assignments = {x["action_key"]: x for x in execution.get("assignments", [])}
    uses = {u["id"]: u for u in display["uses"]}
    units = []
    invalidated = []
    seen = set()
    for action in result["decisions"]:
        key = str(action.get("target")) + ":" + action["id"]
        if key in seen:
            continue
        seen.add(key)
        rule = rules.get((action["card"], action["id"]))
        mapped = rule is not None or action["id"] in finite
        scopes = (action.get("target") or "").split(",")
        unavailable = set(action.get("evidence", [])) & set(p["withdrawn_evidence_refs"])
        conflicts = [x for x in p["reviewed_basis_conflicts"] if x.get("card") == action["card"]
                     and x.get("action_id") == action["id"] and x.get("review_ref")]
        if unavailable or conflicts:
            invalidated.append({"unit_id": key, "scope": scopes, "card": action["card"],
                "decision_status": "UNSUPPORTED", "reason": "reviewed_decision_basis_changed",
                "withdrawn_refs": sorted(unavailable), "conflicts": deepcopy(conflicts)})
            continue
        required_fields = set(rule["when"] if rule else ())
        # IDs/metadata in finite flow fields are NOT themselves user answers.
        fields = action.get("fields", {})
        refs = {v for v in fields.values() if isinstance(v, str)}
        selected = {k: v for k, v in facts.items() if (
            (v.get("scope") in scopes and v.get("field") in required_fields)
            or k in fields or (v.get("reference") in refs and v.get("field") in fields))}
        if action["id"] in ("state_basic_functions", "pause_state_additional_care"):
            selected.update({k:v for k,v in facts.items() if k in ("state.face", "safety", "safety.discomfort", "safety.instructions")
                             or k == "state_use:" + str(action.get("target"))})
        if action["id"] in ("keep_owned_moisturizer_pair", "simplify_owned_moisturizer_pair"):
            selected.update({k:v for k,v in facts.items() if k in ("plan_single:"+"+".join(scopes), "plan_feasible:"+"+".join(scopes))})
        condition = {"kind": "reviewed_rule" if rule else "reviewed_finite_flow",
                     "rule_ref": action["card"] + ":" + action["id"],
                     "when": deepcopy(rule["when"]) if rule else {},
                     "binding": deepcopy(fields),
                     "exceptions_location": "atomic_core_template"}
        stage = assignments.get(key, {"placement": "NOW"})
        local_problems = [x for x in execution.get("problems", []) if key == x.get("action") or key in x.get("actions", [])]
        if local_problems:
            stage = {"placement": "BLOCKED", "reason_ref": "reviewed_plan_composition", "problems": local_problems}
        evidence = []
        for ref in dict.fromkeys(action.get("evidence", [])):
            source = bridge.engine.legacy.sources.get(ref)
            evidence.append({"id": ref, "kind": "literature" if source else "product_label_or_policy_unclassified",
                "version": digest(source) if source else None,
                "scope": list(filter(None, scopes)),
                "title": source.get("title") if source else None,
                "url": source.get("url") if source else None,
                "limitations": source.get("limitations") if source else "Unclassified evidence cannot support generated claims"})
        # The evaluator itself is service policy, not independent clinical proof.
        evidence.append({"id": "policy:" + condition["rule_ref"], "kind": "service_policy",
                         "version": digest([action["text"], condition]), "scope": list(filter(None, scopes)),
                         "title": "확인한 사용 조건에 따른 안내", "url": None,
                         "limitations": p["evidence_limitations"]})
        policy_ref = evidence[-1]["id"]
        label_claim = action["id"] in ("selected_label", "selected_fragrance_label")
        if label_claim and fields.get("product") in bridge.engine.catalog:
            product = bridge.engine.catalog[fields["product"]]
            evidence.append({"id": "catalog:" + fields["product"] + "@" + str(fields.get("version")),
                "kind": "product_label", "version": fields.get("version"), "scope": list(filter(None, scopes)),
                "title": "해당 버전의 제품 표시", "url": (product.get("source") or {}).get("url"),
                "limitations": "표시된 용도·사용법의 근거이며 실제 사용 여부나 개인별 효과의 증거가 아닙니다."})
        decision_id = action.get("intent")
        if action["id"] in ("keep_owned_moisturizer_pair", "simplify_owned_moisturizer_pair"):
            decision_id = "owned-moisturizer-plan:" + "+".join(sorted(scopes))
        elif action["id"] == "pause_state_additional_care":
            decision_id = "state-pause:" + str(action.get("target"))
        elif action["id"] == "state_basic_functions":
            decision_id = "state-face"
        elif action["id"] in ("keep_sun_removal", "adjust_sun_removal", "review_sun_removal"):
            decision_id = "sunscreen-removal-review"
        related = [t for t in targets if t["id"] == decision_id]
        units.append({"unit_id": key, "recommendation_id": key, "action_id": action["id"],
            "decision_ids": [t["id"] for t in related] or [action.get("intent", key)],
            "decision_status": "APPLIES", "decision_obligation": related[0]["obligation"] if related else "NOT_MAPPED",
            "action_optionality": "AS_STATED_IN_CORE", "must_display": True,
            "execution_stage": stage["placement"], "execution_binding": deepcopy(stage),
            "target": [deepcopy(uses[s]) for s in scopes if s in uses],
            "scope_label": " / ".join(env["names"][s] for s in scopes if s in env["names"]),
            "conditions": condition, "exceptions": {"location": "core", "rule_ref": condition["rule_ref"]},
            "core_template_id": condition["rule_ref"], "core_text": action["text"],
            "mapping_status": "CONNECTED" if mapped else "PENDING_MAPPING",
            "facts": selected, "evidence": evidence,
            "default_explanation_id": p["default_explanation_id"], "default_explanation": p["default_explanation"],
            "permitted_claims": [{"id": "confirmed_instruction", "text": action["text"],
                                  "evidence_ids": [evidence[-1]["id"] if label_claim else policy_ref],
                                  "strength": "label_information_only" if label_claim else "service_policy_only"}] if mapped else [],
            "relations": [{"kind": "COMPLEMENT", "action_key": x, "review_ref": action["card"]}
                          for x in action.get("execution_keys", [])]})
    # Execution-only shared actions have already been composed by the reviewed
    # plan builder. Retain them once; do not manufacture a new decision.
    for item in execution.get("presentation", []):
        if item["action_key"] not in seen:
            units.append({"unit_id": item["action_key"], "recommendation_id": item["action_key"],
                "action_id": item["action_key"], "decision_ids": [], "decision_status": "APPLIES",
                "decision_obligation": "NOT_MAPPED", "action_optionality": "AS_STATED_IN_CORE", "must_display": True,
                "execution_stage": item["placement"], "execution_binding": deepcopy(item), "target": [], "scope_label": "",
                "conditions": {"kind": "reviewed_execution_plan"}, "exceptions": {"location": "core"},
                "core_template_id": "existing-execution-presentation", "core_text": item["text"],
                "mapping_status": "PENDING_MAPPING", "facts": {}, "evidence": [], "permitted_claims": [],
                "default_explanation_id": p["default_explanation_id"], "default_explanation": p["default_explanation"], "relations": []})
    # The same reviewed material supports both the deterministic explanation
    # baseline and a generated candidate. Do not make the baseline artificially
    # weaker by withholding the newly connected explanation content.
    from .recommendation_slots import content_for
    content_version = load("recommendation_explanation_content")["version"]
    for unit in units:
        block = content_for(unit)
        if block and block["extra_explanation"] == "USEFUL":
            unit["default_explanation"] = block["reference_template"]
            unit["default_explanation_id"] = content_version + ":" + unit["core_template_id"]
            unit["permitted_claims"].extend({"id": "reviewed_explanation:" + str(i), "text": claim,
                "evidence_ids": list(block["evidence_versions"]), "strength": "reviewed_explanation_only"}
                for i, claim in enumerate(block["claims"]))
    basis = {"input": digest(doc), "kb": display["kb_sha256"], "sources": digest(bridge.engine.legacy.sources), "catalog": display["catalog_sha256"],
             "products": doc["product_versions"], "evaluation": result.get("versions", {}), "adapter": binding(),
             "reviewed_basis": digest([p["basis_revision"],p["withdrawn_evidence_refs"],p["reviewed_basis_conflicts"]])}
    relations = []
    for u in units:
        if u["action_id"] in ("keep_owned_moisturizer_pair", "simplify_owned_moisturizer_pair"):
            keys = ["owned_moisturize:" + t["id"] for t in u["target"]]
            selected_keys = [k for k in keys if k in assignments]
            # Relations come from this exact finite mapping, not wording or
            # perceived clinical equivalence between products.
            relation = {"kind": "COMPLEMENT" if u["action_id"] == "keep_owned_moisturizer_pair" else "ALTERNATIVE",
                "members": selected_keys, "alternatives": keys, "review_ref": "afa_v5_state_plans.pair"}
            relations.append(relation)
            u["relations"].extend({"kind": relation["kind"], "action_key": k, "review_ref": relation["review_ref"]}
                                  for k in selected_keys)
    body = {"schema": p["version"], "basis": basis, "units": units, "decisions": targets, "relations": relations,
        "termination": result.get("stop_trigger", result.get("reason")),
        "judgment": result.get("judgment", {"status": "PARTIAL" if result["withheld"] else "LEGACY_SCOPE"}),
        "execution": deepcopy(execution), "unresolved": deepcopy(display["behavior_guidance"]["unresolved_concerns"])}
    body["invalidated_scopes"] = invalidated
    if invalidated:
        body["judgment"] = {**body["judgment"], "status": "PARTIAL"}
        for invalid in invalidated:
            body["unresolved"].append(" / ".join(env["names"].get(s, "해당 사용 조건") for s in invalid["scope"]) +
                "의 안내 근거를 다시 확인해야 해요. 이 부분의 사용 변경 안내는 보류해요.")
            for target in targets:
                if target.get("scope") in invalid["scope"] and invalid["card"] in target.get("evidence", []):
                    target.update(status="UNSUPPORTED", reason="reviewed_decision_basis_changed")
    body["plan_id"] = "plan:" + digest(body)
    body["plan_revision"] = digest(basis)
    return body


def render_core(plan):
    return {"plan_id": plan["plan_id"], "plan_revision": plan["plan_revision"], "schema": plan["schema"],
        "termination": plan["termination"], "judgment": deepcopy(plan["judgment"]), "unresolved": list(plan["unresolved"]),
        "items": [{k: deepcopy(u[k]) for k in ("unit_id", "recommendation_id", "action_id", "core_text", "scope_label",
            "target", "conditions", "exceptions", "must_display", "decision_status", "execution_stage", "execution_binding", "relations")}
            for u in plan["units"]]}
