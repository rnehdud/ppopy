"""Local complete-engine/snapshot bridge. No quota worker or runtime activation.

Only explicit synthetic inputs are supported. Existing owner-review engine
provenance is reused; the manifest is not execution attestation. The complete
intake is still required and is not stored. No extra questions are enabled.
"""
from copy import deepcopy
import hashlib

from skin_engine.config_loader import load
from skin_engine.consumer_api import ConsumerAPIError, _validate_care_request
from skin_engine.miray_closed_loop import _json
from skin_engine.miray_closed_loop_postgres import ReviewPostgresClosedLoopStore
from skin_engine.product_entry import validate_observation
from tools.consumer_engine_review import analyze_reviewed_synthetic, verify_review


def review_snapshot_decision(*, store, participant, sensitive_consent, snapshot_ref,
                            event_ref, request, catalog, manifest, expected_manifest_digest,
                            previous_decision_ref=None):
    """Read a fixed authorized snapshot, calculate locally, then reauthorize append.

    This is not an operational metered entry point. A persisted event is never
    recalculated; uncertain commit callers must read it explicitly. Concurrent
    worker reservation/result linkage remains a separate integration task.
    """
    if type(store) is not ReviewPostgresClosedLoopStore:
        raise PermissionError("isolated synthetic PostgreSQL composition required")
    if not isinstance(request,dict) or request.get("deployment_context") != "synthetic_test":
        raise PermissionError("synthetic full engine intake required")
    request=deepcopy(request);catalog=deepcopy(catalog);manifest=deepcopy(manifest)
    _validate_care_request(request)
    verify_review(manifest,catalog,expected_digest=expected_manifest_digest)
    auth={"participant":participant,"sensitive_consent":sensitive_consent}
    if store.read_event_if_present(**auth,event_ref=event_ref) is not None:
        raise ValueError("decision already recorded; read without recalculating")
    snapshot=store.read_event(**auth,event_ref=snapshot_ref)
    if snapshot["kind"] != "snapshot": raise ValueError("fixed state snapshot required")
    prior_defer_reason=None
    if previous_decision_ref is not None:
        prior=store.episode(**auth,decision_ref=previous_decision_ref)
        if prior["next_state"] is None or prior["next_state"]["ref"] != snapshot_ref:
            raise ValueError("next decision requires the prior fresh follow-up snapshot")
        prior_defer_reason=_previous_decision_deferral(prior)
    prepared=_calculate_snapshot_decision(snapshot=snapshot,event_ref=event_ref,request=request,
        catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest,
        previous_decision_ref=previous_decision_ref,prior_defer_reason=prior_defer_reason)
    receipt=store.append(**auth,event_ref=event_ref,kind="decision",payload=prepared.pop("payload"))
    return {**prepared,"decision":receipt}


def _previous_decision_deferral(episode):
    """Known action/portfolio contradiction is not proof of a new use pattern."""
    confounds=(episode['outcome'] or {}).get('confounders',[])
    for name in load('miray_closed_loop')['next_decision_deferral_confounds']:
        if name in confounds:return 'previous_episode:'+name
    return None


def _calculate_snapshot_decision(*, snapshot, event_ref, request, catalog, manifest,
                                 expected_manifest_digest, previous_decision_ref=None,
                                 prior_defer_reason=None):
    """Internal full-engine calculation, separated from any persistence."""
    if not isinstance(request,dict) or request.get("deployment_context") != "synthetic_test":
        raise PermissionError("synthetic full engine intake required")
    request=deepcopy(request);catalog=deepcopy(catalog);manifest=deepcopy(manifest)
    _validate_care_request(request)
    verify_review(manifest,catalog,expected_digest=expected_manifest_digest)
    if snapshot["kind"] != "snapshot": raise ValueError("fixed state snapshot required")
    snapshot_ref=snapshot["ref"]
    products=snapshot["payload"]["portfolio"]["products"]
    ids=[p["id"] for p in products]
    if request.get("confirmed_current_product_ids") != ids:
        raise ValueError("engine product identities must match fixed snapshot order")
    state=snapshot["payload"]["observation"]
    policy=load("miray_closed_loop")
    reason=prior_defer_reason;engine_response=None
    discomfort={"reported":"yes","none_reported":"no"}.get(state["discomfort_presence"],state["discomfort_presence"])
    frequencies=[{"product_id":p["id"],"days_per_week":int(p["frequency"])
        if p["frequency"] in {str(n) for n in range(8)} else p["frequency"]} for p in products]
    observation=request.get("routine_observation")
    if observation is not None:
        validate_observation(observation,ids)
        if observation["products"]!=frequencies or observation["discomfort"]!=discomfort:
            raise ValueError("engine observation differs from current fixed state")
    # These remain separate observations. Unanswered/unknown/refused values
    # never become 'no' or cause another mandatory question.
    for field in ("discomfort_presence","concern_presence"):
        if reason is None and state[field] in {"not_asked","unknown","user_refused"}:
            reason=field+":"+state[field];break
    if reason is None:
        if observation is None:
            observation={"version":load("product_entry_flow")["version"],"products":frequencies,
                "discomfort":discomfort,"details":{"timing":"not_asked","ongoing":"not_asked"} if discomfort=="yes" else None}
        validate_observation(observation,ids)
        if observation["products"]!=frequencies or observation["discomfort"]!=discomfort:
            raise ValueError("engine observation differs from current fixed state")
        request["routine_observation"]=deepcopy(observation)
        try:
            evidence=analyze_reviewed_synthetic(request,catalog,manifest,expected_digest=expected_manifest_digest)
            engine_response=evidence["response"]
        except ConsumerAPIError as error:
            if error.code != "decision_abstained": raise
            reason=error.code
    actions=[]
    if engine_response is not None:
        section=next(s for s in engine_response["result"]["sections"] if s["type"]=="current_products")
        items=section["items"]
        if (any(not isinstance(item,dict) for item in items)
                or [item.get("product_id") for item in items]!=ids):
            raise ValueError("complete engine assessments must match fixed snapshot")
        for item in items:
            action=policy["legacy_engine_action_mapping"].get(item.get("decision"))
            if action is None: raise ValueError("unreviewed engine action cannot enter loop")
            actions.append((item["product_id"],action))
    else:
        actions=[(product_id,"DEFER") for product_id in ids]
    if not actions: actions=[(None,"DEFER")]
    recommendations=[{"id":"sha256:"+hashlib.sha256(_json([event_ref,target,action])).hexdigest(),
        "namespace":"routine","action_type":action,"target_id":target,
        "target_frequency_days_per_7":None,"status":"proposed"} for target,action in actions]
    versions={"engine":"sha256:"+expected_manifest_digest if engine_response is not None else "not_executed",
        "catalog":"sha256:"+manifest["catalog_sha256"],"policy":"sha256:"+hashlib.sha256(_json(policy)).hexdigest()}
    # Recheck frozen disk/catalog after calculation and immediately before append.
    verify_review(manifest,catalog,expected_digest=expected_manifest_digest)
    return {"status":"deferred" if reason else "review_calculated", "reason":reason,
        "payload":{"snapshot_ref":snapshot_ref,"versions":versions,"recommendations":recommendations,
            "followup_due_at":None,"previous_decision_ref":previous_decision_ref},
        "engine_response":engine_response,"execution_attested":False,
        "evaluation_scope":"synthetic_local_review_only"}
