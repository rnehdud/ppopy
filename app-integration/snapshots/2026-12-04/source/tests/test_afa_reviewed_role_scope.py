from copy import deepcopy
from skin_engine.config_loader import load
from skin_engine.dev_afa import v5_state_plans as state
from skin_engine.kb_preview.app_bridge import digest


def test_global_additions_do_not_promote_or_disable_original_reviewed_scope():
    assert digest(state.role_registry())==state.config()['role_registry_sha256']
    added=set(load('routine_schedule_role_labels')['roles'])-set(state.config()['reviewed_role_ids'])
    assert added
    for pid in added:
        assert state.reviewed_role({'id':pid})=='UNSUPPORTED'


def test_changed_or_missing_original_role_still_fails_closed(monkeypatch):
    changed=deepcopy(load('routine_schedule_role_labels'))
    original=state.config();pid=original['reviewed_role_ids'][0]
    changed['roles'][pid]['version']='changed'
    monkeypatch.setattr(state,'catalog_roles',lambda:changed)
    assert digest(state.role_registry())!=original['role_registry_sha256']
    assert state.reviewed_role({'id':pid,'version':'changed'})=='UNSUPPORTED'
    del changed['roles'][pid]
    assert digest(state.role_registry())!=original['role_registry_sha256']
