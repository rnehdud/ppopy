from copy import deepcopy
import json

import pytest

from test_afa_v5_integration import bridge, doc, assess
from skin_engine.kb_preview.member_afa_public import display_view, response_view


def test_public_projection_keeps_copy_and_status_without_mutating_evidence(bridge, doc):
    result, internal = assess(bridge, doc)
    internal["internal_future_field"] = {"secret": "marker"}
    internal["questions"][0]["audit"] = "nested-marker"
    before = deepcopy(internal)
    public = display_view(internal)
    assert internal == before and "audit" in internal["afa_v5"]
    assert not {"afa_v5", "afa_evidence", "context_sources", "input_hash", "internal_future_field", "product_versions"} & public.keys()
    assert "audit" not in public["questions"][0]
    assert public["questions"][0]["text"] == internal["questions"][0]["text"]
    assert public["behavior_guidance"] == internal["behavior_guidance"]
    assert public["afa_status"]["judgment"] == "PARTIAL"
    assert set(public["afa_status"]) == {"version", "control", "stop_reason", "judgment", "all_required_resolved", "all_target_resolved", "plan_status", "assignments"}
    # Protected bytes/hash are untouched by view creation.
    assert json.loads(result["afa_display"])["afa_v5"]["snapshot"] == internal["afa_v5"]["snapshot"]


@pytest.mark.parametrize("key", ["display", "result"])
def test_both_transport_envelopes_use_allowlists(bridge, doc, key):
    _, internal = assess(bridge, doc)
    envelope = {"status": "ready", key: internal, "operation_ref": "server-id", "step": 1,
                "debug": "not-public", "answer_controls": [{"path": "afa.stop", "text": "마치기", "options": ["stop"], "internal": "x"}]}
    before = deepcopy(envelope)
    public = response_view(envelope)
    assert "afa_v5" not in public[key] and "debug" not in public
    assert "internal" not in public["answer_controls"][0]
    assert envelope == before


def test_legacy_and_non_result_contracts_unchanged():
    old = {"display": {"policy": "member-whole-afa-v9", "existing": {"field": 1}}, "status": "ready"}
    assert response_view(old) == old
    assert response_view({"records": [], "next_cursor": None}) == {"records": [], "next_cursor": None}
    with pytest.raises(ValueError, match="Unsupported adaptive"):
        display_view({"policy": "unrecognized", "afa_v5": {}})


def test_projection_never_traverses_private_audit(bridge, doc):
    class NoCopy:
        def __deepcopy__(self, memo):
            raise AssertionError("Private audit should not be copied for transport")
    _, internal = assess(bridge, doc)
    internal["afa_v5"]["audit"] = NoCopy()
    out = response_view({"display": internal, "status": "ready"})
    assert "afa_status" in out["display"] and "afa_v5" not in out["display"]


def test_candidate4_plan_projection_is_readable_and_excludes_internal_dependencies():
    from test_afa_v5_state_plans import document, MOISTURIZERS
    from skin_engine.member_sheet_catalog import connect
    from skin_engine.kb_preview.app_bridge import AppBridge
    from skin_engine.kb_preview import member_afa
    import json
    bridge=connect(AppBridge())
    doc=document(bridge,MOISTURIZERS)
    for _ in range(4):
        result=member_afa.assess(bridge,doc);doc=result['input']
        q=result['questions'][0]
        if q['path'].startswith('plan_single:'):break
        doc=member_afa.edit(bridge,doc,q['path'],'ordinary')
    doc=member_afa.edit(bridge,doc,q['path'],'unknown')
    internal=json.loads(member_afa.assess(bridge,doc)['afa_display'])
    internal['afa_v5']['execution_plan']['presentation'][0]['private_lineage']={'secret':'never_public'}
    public=display_view(internal)
    assert public['afa_status']['plan_status']=='READY'
    assert public['afa_status']['all_required_resolved'] and not public['afa_status']['all_target_resolved']
    assert len(public['afa_plan']['items'])==2 and public['afa_plan']['execution_observed'] is False
    assert public['afa_plan']['unresolved']
    assert 'never_public' not in json.dumps(public)


@pytest.mark.parametrize('safety', [None,'unknown','individual','worsening'])
def test_candidate4_public_safety_gate_has_a_plan_state_before_composition(safety):
    from test_afa_v5_state_plans import document, RETINOL
    from skin_engine.member_sheet_catalog import connect
    from skin_engine.kb_preview.app_bridge import AppBridge
    from skin_engine.kb_preview import member_afa
    import json
    b=connect(AppBridge());doc=document(b,[RETINOL],discomfort='current')
    first=member_afa.assess(b,doc)
    if safety is not None:
        doc=member_afa.edit(b,first['input'],'safety',safety)
        first=member_afa.assess(b,doc)
    public=display_view(json.loads(first['afa_display']))
    assert public['afa_status']['plan_status']=='NEEDS_INFO'
    assert not public['afa_status']['all_required_resolved']
    assert public['afa_plan']['items']==[]
    if safety=='worsening':assert public['afa_status']['stop_reason']=='GLOBAL_SAFETY_STOP'
