"""Pure, versioned v5 acquisition policy over existing evaluator snapshots.

No model, network, persistence, or clinical rules. The adapter owns evidence and
applicability; this module owns ranking, acquisition limits and omission policy.
"""
from dataclasses import asdict, dataclass, field
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
import math

from ..config_loader import load

RESOLVED = frozenset({"APPLICABLE", "INAPPLICABLE"})
UNRESOLVED = frozenset({"UNRESOLVED", "DEFERRED", "UNSUPPORTED", "CONFLICT"})
MATERIALITIES = frozenset({"MATERIAL", "LIMITED", "NONE", "UNKNOWN"})


class PolicyError(ValueError):
    pass


def _number(value, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise PolicyError("Finite numeric policy value required")
    if value < 0 or (positive and value == 0):
        raise PolicyError("Invalid policy value range")
    return Fraction(str(value))


def _fraction(value):
    if not isinstance(value, dict) or set(value) != {"numerator", "denominator"}:
        raise PolicyError("Explicit rational policy value required")
    return _number(value["numerator"]) / _number(value["denominator"], positive=True)


def policy_config():
    # config_loader caches a mutable dictionary across warm requests. Never
    # lend that object to session snapshots or offline comparison callers.
    policy = deepcopy(load("afa_v5"))
    validate_policy(policy)
    return policy


def validate_policy(policy):
    rho = _fraction(policy["rho"])
    if rho > Fraction(1, 4):
        raise PolicyError("v5 rank correction exceeds its versioned bound")
    _number(policy["epsilon"])
    _fraction(policy["tau"])
    for spec in policy["question_costs"].values():
        if type(spec["cost"]) is not int or spec["cost"] not in (1, 2, 3) or not spec["reason"]:
            raise PolicyError("Question cost and reason required")
    for limit in policy["operating_limits"].values():
        if limit is not None and (type(limit) is not int or limit < 0):
            raise PolicyError("Nonnegative integer operating limit required")
    if policy["default_rank"] not in ("P0", "P1") or policy["default_gate"] not in ("G0", "G1"):
        raise PolicyError("Unknown policy mode")
    if type(policy["member_default_enabled"]) is not bool:
        raise PolicyError("Explicit activation state required")
    return policy


def fingerprint(policy):
    return sha256(json.dumps(policy, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    choices: dict
    cost: int
    scope: str | None = None
    cards: tuple = ()
    eligible: bool = True
    exclusion: str | None = None
    source: str = "existing_question_registry"

    def public(self):
        return {"id": self.id, "text": self.text, "choices": dict(self.choices),
                "scope": self.scope, "cards": list(self.cards), "cost": self.cost}


@dataclass(frozen=True)
class Target:
    id: str
    questions: tuple = ()
    status: str = "UNRESOLVED"
    kind: str = "NECESSITY"
    obligation: str = "REQUIRED"
    tier: int = 1
    weight: int = 2
    scope: str | None = None
    blockers: tuple = ()
    # Explicit evidence of independence is required, never inferred from IDs.
    omission_scope_verified: bool = False
    valid_complete_plan: bool = False
    paths: tuple = ()
    paths_exhaustive: bool = False
    reason: str | None = None
    evidence: tuple = ()


@dataclass(frozen=True)
class Comparison:
    id: str
    target: str
    questions: tuple
    materiality: str
    lifecycle: str = "ACTIVE"
    path_status: str = "SUPPORTED_ANSWERABLE"
    basis: str = ""
    outcomes: tuple = ()
    version: str = ""


@dataclass(frozen=True)
class Budget:
    remaining_questions: int | None = None
    remaining_burden: int | None = None
    time_exhausted: bool = False

    def __post_init__(self):
        for value in (self.remaining_questions, self.remaining_burden):
            if value is not None and (type(value) is not int or value < 0):
                raise PolicyError("Invalid remaining budget")
        if type(self.time_exhausted) is not bool:
            raise PolicyError("Invalid time budget state")

    def permits(self, question):
        return ((self.remaining_questions is None or self.remaining_questions > 0)
                and (self.remaining_burden is None or question.cost <= self.remaining_burden)
                and not self.time_exhausted)

    @property
    def reason(self):
        return "TIME_BUDGET_REACHED" if self.time_exhausted else "QUESTION_BUDGET_REACHED"

    @property
    def exhausted(self):
        return self.time_exhausted or self.remaining_questions == 0 or self.remaining_burden == 0


@dataclass
class Snapshot:
    questions: dict[str, Question]
    targets: dict[str, Target]
    comparisons: tuple[Comparison, ...] = ()
    actions: list = field(default_factory=list)
    plan: dict = field(default_factory=dict)
    withheld: list = field(default_factory=list)
    scope_verified: bool = True
    global_safety_rule: str | None = None
    versions: dict = field(default_factory=dict)


def validate_snapshot(snapshot):
    for key, q in snapshot.questions.items():
        if key != q.id or type(q.cost) is not int or q.cost not in (1, 2, 3):
            raise PolicyError("Invalid question identity or cost")
    for key, target in snapshot.targets.items():
        if key != target.id or type(target.weight) is not int or target.weight not in (1, 2, 3):
            raise PolicyError("Invalid target identity or importance")
        if type(target.tier) is not int or target.tier not in (0, 1, 2):
            raise PolicyError("Invalid priority tier")
        if target.obligation not in ("REQUIRED", "OPTIONAL") or (target.obligation == "OPTIONAL") != (target.tier == 2):
            raise PolicyError("Tier and obligation must agree")
        if target.status not in RESOLVED | UNRESOLVED:
            raise PolicyError("Unknown decision status")
        if len(set(target.questions)) != len(target.questions):
            raise PolicyError("Duplicate question dependency")
    for comparison in snapshot.comparisons:
        if comparison.target not in snapshot.targets or comparison.materiality not in MATERIALITIES:
            raise PolicyError("Unmapped comparison")
        if comparison.materiality == "MATERIAL" and (not comparison.basis or len(comparison.outcomes) < 2):
            raise PolicyError("Material comparison needs reviewed distinct outcomes")


def _live(snapshot):
    return {k: t for k, t in snapshot.targets.items() if t.status not in RESOLVED}


def _mapping_known(target, snapshot):
    return bool(target.questions) and all(q in snapshot.questions for q in target.questions)


def _material(snapshot, target, qid=None):
    comparisons = [c for c in snapshot.comparisons if c.target == target.id and c.lifecycle == "ACTIVE"
                   and (qid is None or qid in c.questions)]
    # Mapping absence is declared by the adapter as an explicit NONE/UNKNOWN
    # record. It is never inferred to mean no burden-related role.
    if not comparisons or any(c.materiality == "UNKNOWN" for c in comparisons):
        return "UNKNOWN"
    if any(c.materiality == "MATERIAL" and c.path_status == "SUPPORTED_ANSWERABLE" for c in comparisons):
        return "MATERIAL"
    return "NONE"


def rank_questions(snapshot, candidates, policy, mode="P1", *, excluded=()):
    """Exact rational comparison; one contribution per canonical target."""
    validate_policy(policy)
    if mode not in ("P0", "P1"):
        raise PolicyError("Unknown rank mode")
    targets = {k: t for k, t in _live(snapshot).items() if k not in excluded and t.status == "UNRESOLVED"}
    related = {q.id: [t for t in targets.values() if q.id in t.questions] for q in candidates}
    active = min((t.tier for rows in related.values() for t in rows), default=None)
    records = []
    for question in candidates:
        rows = [t for t in related[question.id] if t.tier == active]
        if not rows:
            continue
        base = Fraction(0)
        material = Fraction(0)
        errors = []
        for target in rows:
            if not _mapping_known(target, snapshot):
                errors.append("dependency_mapping:" + target.id)
                continue
            cost = sum(snapshot.questions[q].cost for q in target.questions)
            term = Fraction(target.weight, cost)
            base += term
            status = _material(snapshot, target, question.id)
            if status == "MATERIAL":
                material += term
            elif status == "UNKNOWN":
                errors.append("burden_mapping:" + target.id)
        dependency_error = any(e.startswith("dependency_mapping:") for e in errors)
        score = base if errors or mode == "P0" else base + _fraction(policy["rho"]) * material
        records.append({"question": question, "base": base, "material": material,
                        "score": score, "errors": errors, "dependency_error": dependency_error})
    # If an active target has an incomplete denominator, do not silently rank
    # it as zero against complete scores. Fall back for this tier comparison.
    fallback = any(r["dependency_error"] for r in records)
    records.sort(key=(lambda r: (r["question"].cost, r["question"].id)) if fallback else
                 (lambda r: (-r["score"], -r["base"], r["question"].cost, r["question"].id)))
    audit = [{"question": r["question"].id, "base": str(r["base"]), "material": str(r["material"]),
              "score": str(r["score"]), "fallback": bool(r["errors"] or fallback), "errors": r["errors"]}
             for r in records]
    return (records[0]["question"] if records else None), audit


def proven_budget_blocks(snapshot, budget):
    """Only exhaustive terminal paths can prove that an optional goal cannot fit.

    Paths must include early exclusion outcomes. An OR-union cost is never such
    a proof. Unknown paths simply retain next-question budget checks.
    """
    blocked = set()
    for target in _live(snapshot).values():
        if target.obligation != "OPTIONAL" or not target.paths_exhaustive or not target.paths:
            continue
        if any(any(q not in snapshot.questions for q in path) for path in target.paths):
            continue
        def fits(path):
            ids = set(path)
            return ((budget.remaining_questions is None or len(ids) <= budget.remaining_questions)
                    and (budget.remaining_burden is None or sum(snapshot.questions[q].cost for q in ids) <= budget.remaining_burden))
        if not any(fits(path) for path in target.paths):
            blocked.add(target.id)
    return blocked


def omission_gate(snapshot, candidates, policy, *, prior=(), mode="G1", closed=(), new_allowed=True):
    if mode not in ("G0", "G1"):
        raise PolicyError("Unknown omission mode")
    live = _live(snapshot)
    protected, unknown, eligible = set(), set(), set()
    candidate_ids = {q.id for q in candidates}
    for target in live.values():
        if target.obligation != "OPTIONAL" or target.id in closed or target.status != "UNRESOLVED":
            continue
        material = _material(snapshot, target)
        if material == "MATERIAL":
            protected.add(target.id)
        elif material == "UNKNOWN":
            unknown.add(target.id)
        required_ok = all(b in snapshot.targets and snapshot.targets[b].status in RESOLVED for b in target.blockers)
        valid_plan = target.kind != "PLAN_CHOICE" or target.valid_complete_plan
        if (target.omission_scope_verified and required_ok and valid_plan and _mapping_known(target, snapshot)
                and candidate_ids.intersection(target.questions) and (mode == "G0" or target.id not in protected | unknown)):
            eligible.add(target.id)
    # Existing omissions are revalidated against current sources, costs, scope,
    # obligations and materiality, never blindly carried to the new revision.
    prior_valid = set(prior) & eligible
    proposals = eligible if new_allowed else prior_valid
    mass = sum(live[j].weight for j in proposals)
    values = {q.id: Fraction(sum(live[j].weight for j in proposals if q.id in live[j].questions), q.cost)
              for q in candidates if any(q.id in live[j].questions for j in proposals)}
    passed = bool(proposals and values) and mass <= _number(policy["epsilon"]) and max(values.values()) <= _fraction(policy["tau"])
    # Rechecking the whole current batch also revokes old omissions if their
    # shared-question opportunities changed. No threshold splitting by scope.
    omissions = proposals if passed else set()
    return {"omitted": sorted(omissions), "protected": sorted(protected), "unknown": sorted(unknown),
            "restored": sorted(set(prior) - omissions), "mass": mass,
            "question_values": {q: str(v) for q, v in values.items()}, "passed": bool(passed), "mode": mode}


def advance(snapshot, *, policy=None, budget=None, prior_omissions=(), stopped=False, rank=None, gate=None):
    """Evaluate the latest snapshot before applying any next-question limit."""
    policy = validate_policy(policy or policy_config())
    validate_snapshot(snapshot)
    budget = budget or Budget()
    rank, gate = rank or policy["default_rank"], gate or policy["default_gate"]
    live = _live(snapshot)
    missing_prior = set(prior_omissions) - snapshot.targets.keys()
    necessity = [t for t in live.values() if t.kind != "PLAN_CHOICE"]
    mapping_gaps = ["dependency_mapping:" + t.id for t in live.values()
                    if t.status == "UNRESOLVED" and not _mapping_known(t, snapshot)]
    mapping_gaps += ["burden_mapping:" + t.id for t in live.values()
                     if t.status == "UNRESOLVED" and _material(snapshot, t) == "UNKNOWN"]
    plan_gaps = ["plan:" + str(item.get("intent", index)) for index, item in enumerate(snapshot.plan.get("unresolved", []))]
    plan_gaps += ["composition:" + str(index) for index, _ in enumerate(snapshot.plan.get("problems", []))]
    plan_gaps += ["execution:" + key for key in (*snapshot.plan.get("blocked", []), *snapshot.plan.get("declined", []))]
    if snapshot.plan.get("status") in ("NEEDS_INFO", "COMPOSITION_UNRESOLVED") and not plan_gaps and not live:
        plan_gaps.append("plan:unmapped_obligation")
    judgment = {"status": "PARTIAL" if necessity or not snapshot.scope_verified or missing_prior else "COMPLETE",
                "deferred_decisions": [t.id for t in necessity if t.status in ("DEFERRED", "CONFLICT")],
                "support_gaps": [t.id for t in live.values() if t.status == "UNSUPPORTED"] + sorted(missing_prior) + mapping_gaps + plan_gaps}
    acquisition = {"all_required_resolved": snapshot.scope_verified and not missing_prior and not plan_gaps and not any(t.obligation == "REQUIRED" for t in live.values()),
                   "all_target_resolved": snapshot.scope_verified and not live and not missing_prior and not plan_gaps,
                   "unresolved_plan_obligations": [t.id for t in live.values() if t.kind == "PLAN_CHOICE"] + plan_gaps,
                   "unresolved_targets": sorted(live), "optional_omissions": [], "local_closure_reasons": {}}
    closed = proven_budget_blocks(snapshot, budget)
    acquisition["local_closure_reasons"].update({t: "BUDGET_CONSTRAINT" for t in closed})
    candidates = [q for q in snapshot.questions.values() if q.eligible and any(q.id in t.questions and t.id not in closed and t.status == "UNRESOLVED" for t in live.values())]
    omissions = omission_gate(snapshot, candidates, policy, prior=prior_omissions, mode=gate, closed=closed,
                             new_allowed=not (stopped or snapshot.global_safety_rule or budget.exhausted
                                              or acquisition["all_target_resolved"]))
    acquisition["optional_omissions"] = omissions["omitted"]
    flags = []
    if budget.exhausted:
        flags.append("operating_budget_exhausted")
    result = {"control": "STOP", "stop_trigger": None, "question": None,
              "judgment": judgment, "acquisition": acquisition, "execution_plan": snapshot.plan,
              "decisions": snapshot.actions, "withheld": list(snapshot.withheld),
              "trigger_flags": flags, "policy": policy["version"], "policy_hash": fingerprint(policy),
              "versions": snapshot.versions, "audit": {"rank": rank, "gate": omissions, "scores": []}}
    if stopped:
        reason = "USER_REQUEST"
    elif snapshot.global_safety_rule:
        reason = "GLOBAL_SAFETY_STOP"
        flags.append(snapshot.global_safety_rule)
    elif acquisition["all_target_resolved"]:
        reason = "ALL_TARGET_DECISIONS_RESOLVED"
    elif budget.exhausted:
        reason = budget.reason
    else:
        excluded = set(omissions["omitted"]) | closed
        available = [t for t in live.values() if t.id not in excluded and t.status == "UNRESOLVED"]
        kept = [q for q in candidates if any(q.id in t.questions for t in available)]
        if not kept:
            reason = ("OPTIONAL_LOW_VALUE" if candidates and omissions["omitted"] else
                      budget.reason if closed else "NO_ELIGIBLE_ACQUISITION")
        else:
            tier = min(t.tier for t in available if any(q.id in t.questions for q in kept))
            active = [q for q in kept if any(t.tier == tier and q.id in t.questions for t in available)]
            affordable = [q for q in active if budget.permits(q)]
            if not affordable:
                reason = budget.reason
            else:
                question, audit = rank_questions(snapshot, affordable, policy, rank, excluded=excluded)
                result["audit"]["scores"] = audit
                reason = None if question else "SERVICE_FAILURE"
                if question:
                    result.update(control="CONTINUE", question=question.public())
    result["stop_trigger"] = reason
    result["kind"] = "ASK" if result["question"] else "DECIDE" if snapshot.actions else "ABSTAIN"
    result["reason"] = reason or "next"
    return result


def snapshot_record(snapshot):
    """Protected service evidence, never a general-purpose log payload."""
    return {"targets": [asdict(t) for t in snapshot.targets.values()],
            "comparisons": [asdict(c) for c in snapshot.comparisons], "versions": snapshot.versions}
