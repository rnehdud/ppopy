import pytest

from beauty_agent.control_plane_api import build_hub_from_env
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail


@pytest.mark.parametrize('backend',['offline','openai','modal','legacy_modal'])
def test_env_factories_preserve_local_both_tiers_and_guardrail(monkeypatch, backend):
    for key in ('PPOPY_SLM_BASE_URL','PPOPY_MODAL_DEPLOYED_APP','PPOPY_AFA_FIXTURE','PPOPY_LOCAL_CATALOG_PATH'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('PPOPY_INFERENCE_BACKEND', 'auto' if backend == 'legacy_modal' else backend)
    if backend == 'openai':monkeypatch.setenv('PPOPY_SLM_BASE_URL','http://mock.local/v1')
    if backend == 'legacy_modal':monkeypatch.setenv('PPOPY_MODAL_DEPLOYED_APP','test-no-cloud-call')
    hub=build_hub_from_env()
    assert hub.retriever is not None and hub.remote_rag is None
    assert any(e.chunk.layer2 is not None for e in hub.retriever.entries)
    assert isinstance(hub.guardrail, HardSafetyGuardrail)
