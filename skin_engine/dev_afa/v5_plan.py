"""Select and compose only finite, already reviewed action bundles."""
from copy import deepcopy

GRADES = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


def dominates(left, right):
    """Unknown dimensions or incomparable horizons cannot prove dominance."""
    if not left.get("horizon") or left.get("horizon") != right.get("horizon"):
        return False
    a, b = left.get("dimensions", {}), right.get("dimensions", {})
    dims = set(a) | set(b)
    if not dims or any(a.get(d) not in GRADES or b.get(d) not in GRADES for d in dims):
        return False
    return all(GRADES[a[d]] <= GRADES[b[d]] for d in dims) and any(GRADES[a[d]] < GRADES[b[d]] for d in dims)


def _cycle(actions):
    visiting, visited = set(), set()
    def walk(key):
        if key in visiting:
            return True
        if key in visited:
            return False
        visiting.add(key)
        if any(dep in actions and walk(dep) for dep in actions[key].get("requires", [])):
            return True
        visiting.remove(key)
        visited.add(key)
        return False
    return any(walk(key) for key in actions)


def _problems(actions):
    gaps = []
    for key, action in actions.items():
        for other in action.get("conflicts", []):
            if other in actions:
                gaps.append({"kind": "CONFLICT", "actions": sorted({key, other})})
        for dep in action.get("requires", []):
            if dep not in actions:
                gaps.append({"kind": "MISSING_PREREQUISITE", "action": key, "missing": dep})
    if _cycle(actions):
        gaps.append({"kind": "PREREQUISITE_CYCLE"})
    return gaps


def build_plan(intents, bundles, action_registry, *, placements=None, preferred_dimensions=(), burden_aware=True):
    """No inferred clinical equivalence, hidden facts, or Cartesian search.

    `intents` are confirmed requirements, not every candidate action. A bundle
    declares its reviewed applicability and a complete AND action set. Unknown
    or infeasible bundles remain visible as alternatives, never auto-approved.
    """
    placements = placements or {}
    by_intent = {}
    for bundle in bundles:
        for intent in dict.fromkeys(bundle.get("satisfies_intents", ())):
            by_intent.setdefault(intent, []).append(bundle)
    selected, chosen_actions, unresolved, alternatives = [], {}, [], []
    for intent in sorted(set(intents)):
        options = by_intent.get(intent, [])
        alternatives.extend(b["id"] for b in options)
        valid = [b for b in options if b.get("applicability") == "APPLICABLE" and b.get("review_ref")
                 and b.get("all_of_actions") and all(a in action_registry for a in b["all_of_actions"])
                 and not b.get("infeasible")]
        if not valid:
            unresolved.append({"intent": intent, "kind": "NEEDS_INFO" if any(b.get("applicability") == "UNRESOLVED" for b in options)
                               else "COMPOSITION_UNRESOLVED", "candidates": [b["id"] for b in options]})
            continue
        # Remove alternatives incompatible with already selected obligations
        # before comparing their burden. A cheaper conflicting plan must not
        # hide the remaining feasible complete alternative.
        valid = [b for b in valid if not any(p["kind"] in ("CONFLICT", "PREREQUISITE_CYCLE")
                 for p in _problems({**chosen_actions, **{a: action_registry[a] for a in b["all_of_actions"]}}))]
        pool = valid
        if burden_aware:
            pool = [b for b in valid if not any(dominates(other.get("burden", {}), b.get("burden", {})) for other in valid)]
        def order(bundle):
            # Preference ordering is supplied only from reviewed policy or
            # actual user context. Missing grades do not mean lowest burden.
            vector = bundle.get("burden", {}).get("dimensions", {})
            pref = tuple(GRADES.get(vector.get(d), 3) for d in preferred_dimensions) if burden_aware else ()
            return (*pref, not bundle.get("reviewed_default", False), bundle["id"])
        accepted = None
        for candidate in sorted(pool, key=order):
            merged = {**chosen_actions, **{a: action_registry[a] for a in candidate["all_of_actions"]}}
            # Prerequisites may be provided by a later independent intent;
            # conflicts and cycles already present are immediate exclusions.
            if not any(p["kind"] in ("CONFLICT", "PREREQUISITE_CYCLE") for p in _problems(merged)):
                accepted = candidate
                chosen_actions = merged
                break
        if accepted is None:
            unresolved.append({"intent": intent, "kind": "COMPOSITION_UNRESOLVED", "candidates": [b["id"] for b in pool]})
        elif accepted["id"] not in selected:
            selected.append(accepted["id"])
    problems = _problems(chosen_actions)
    assignments, blocked, declined = [], [], []
    for key, action in sorted(chosen_actions.items()):
        entry = placements.get(key, {"placement": "NOW"})
        place = entry.get("placement")
        if place not in ("NOW", "LATER", "BLOCKED", "DECLINED"):
            problems.append({"kind": "INVALID_PLACEMENT", "action": key})
            continue
        if place == "LATER" and (action.get("must_not_delay") or not entry.get("delay_permission_ref")
                                  or not entry.get("next_step_trigger_ref")):
            problems.append({"kind": "UNSUPPORTED_DELAY", "action": key})
            continue
        if place in ("BLOCKED", "DECLINED") and not entry.get("reason_ref"):
            problems.append({"kind": "MISSING_PLACEMENT_BASIS", "action": key})
            continue
        assignments.append({"action_key": key, **entry})
        if place == "BLOCKED":
            blocked.append(key)
        if place == "DECLINED":
            declined.append(key)
    by_action = {x["action_key"]: x for x in assignments}
    for key, action in chosen_actions.items():
        if by_action.get(key, {}).get("placement") == "NOW":
            for prerequisite in action.get("requires", []):
                if by_action.get(prerequisite, {}).get("placement") != "NOW":
                    problems.append({"kind": "PREREQUISITE_NOT_AVAILABLE_NOW", "action": key, "prerequisite": prerequisite})
        for partner in action.get("simultaneous_with", []):
            if key not in by_action or partner not in by_action or by_action[key]["placement"] != by_action[partner]["placement"]:
                problems.append({"kind": "INCOMPLETE_SIMULTANEOUS_BUNDLE", "action": key, "partner": partner})
    if problems:
        status = "COMPOSITION_UNRESOLVED"
    elif unresolved:
        status = "PARTIAL" if selected else "NEEDS_INFO"
    elif blocked or declined:
        status = "PARTIAL"
    elif any(a["placement"] == "LATER" for a in assignments):
        status = "STAGED"
    else:
        status = "READY"
    # Include later steps in the profile; dedup only exact execution keys.
    burden = {k: deepcopy(v.get("burden", {"source": "UNKNOWN", "dimensions": {}})) for k, v in chosen_actions.items()}
    return {"status": status, "required_intents": sorted(set(intents)), "selected_bundle_refs": selected,
            "alternative_refs": sorted(set(alternatives) - set(selected)), "assignments": assignments,
            "blocked": blocked, "declined": declined, "unresolved": unresolved, "problems": problems,
            "burden_by_execution_unit": burden,
            "bundle_burden_profiles": {b["id"]: deepcopy(b.get("burden", {"source": "UNKNOWN", "dimensions": {}}))
                                       for b in bundles if b["id"] in selected},
            "combined_schedule_burden": {"source": "UNKNOWN", "reason": "Per-action ease does not establish combined schedule complexity"},
            "execution_observation": "NOT_COLLECTED"}
