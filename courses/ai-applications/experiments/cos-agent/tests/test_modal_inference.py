"""CPU-only transport and control-plane acceptance tests; never invoke Modal."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.control_plane_api import build_hub_from_env, create_control_plane_app
from beauty_agent.inference_worker import BASE_MODEL, InferenceRuntime
from beauty_agent.modal_inference import ModalInferenceClient, RAGUnavailable
from beauty_agent.rag.corpus import load_corpus_entries
from beauty_agent.v3_contracts import ChoiceSelectionV3, RetrievalResult, RuntimeTurnRequestV3, SLMRequest

CORPUS = Path(__file__).resolve().parents[1] / "data/rag/corpus"
CHUNK = load_corpus_entries(CORPUS)[0].chunk


class Method:
    def __init__(self, function):
        self.function = function
        self.remote = self
        self.calls = []

    async def aio(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        result = self.function(*args, **kwargs)
        return await result if asyncio.iscoroutine(result) else result


def worker():
    def retrieve(payload, top_k):
        assert payload["mode"] == "solution" and "kb_judgments" not in payload
        return RetrievalResult(chunks=[CHUNK], index_version="fake-qwen", retriever_backend="faiss").model_dump(mode="json")

    def generate(payload):
        assert "kb_judgments" not in payload
        if payload["mode"] == "hold":
            content = "### 개별 권고 보류 안내\n확인된 정보가 부족해 개별 권고를 보류해요.\n\n### 필요한 다음 단계\n필요한 항목을 추가로 확인해 주세요."
            refs = []
        else:
            refs = [CHUNK.evidence_ref]
            content = (
                "### 핵심 안내\n세안할 때 마찰을 줄이고 수건으로 가볍게 눌러 닦아 보세요.\n\n"
                f"### 근거 및 이유\n일반 세안 안내에서는 부드러운 세안과 마찰 감소를 권해요 [{refs[0]}].\n\n"
                "### 확인이 필요한 한계\n확인되지 않은 항목은 미상(unknown)으로 남기고 단정하지 않아요."
            )
        return {"mode": payload["mode"], "content": content, "cited_evidence_refs": refs, "model": BASE_MODEL}

    return SimpleNamespace(retrieve=Method(retrieve), generate=Method(generate))


def finish(hub, request_id):
    response = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id=request_id))
    questions = 0
    while response.status == "awaiting_user":
        questions += 1
        assert questions < 30
        question = response.questions[0]
        field = question.id.split("|")[-1]
        choices = {c.id for c in question.choices if c.id != "stop"}
        selected = {"method.friction": "strong", "method.drying": "rubbing_strongly"}.get(
            field, "ordinary" if "ordinary" in choices else "unknown"
        )
        response = hub.handle_turn_sync(RuntimeTurnRequestV3(
            request_id=request_id,
            choice_selection=ChoiceSelectionV3(turn_index=question.turn_index, question_id=question.id, choice_id=selected),
        ))
    return questions, response


def test_question_fast_path_has_no_modal_calls_and_stop_uses_rag_then_slm():
    remote = worker()
    hub = ControlPlaneV3.with_modal_inference(client=ModalInferenceClient(worker=remote))
    first = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id="first"))
    assert first.status == "awaiting_user"
    assert not remote.retrieve.calls and not remote.generate.calls
    assert hub.retriever is None
    questions, final = finish(hub, "solution")
    assert questions == 12
    assert len(remote.retrieve.calls) == len(remote.generate.calls) == 1
    sent = remote.generate.calls[0][0][0]
    assert sent["rag_chunks"] == [CHUNK.model_dump(mode="json")]
    assert CHUNK.evidence_ref in sent["allowed_evidence_refs"]
    assert final.trace.rag_chunk_refs == [CHUNK.evidence_ref]
    assert final.trace.guardrail_flags == [] and not final.trace.slm_fallback_used
    assert final.requires_approval and not final.saved and not final.production_enabled


def test_hold_calls_only_slm_and_has_no_rag_payload():
    remote = worker()
    hub = ControlPlaneV3.with_modal_inference(client=ModalInferenceClient(worker=remote))
    first = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id="hold"))
    held = hub.handle_turn_sync(RuntimeTurnRequestV3(
        request_id="hold", choice_selection=ChoiceSelectionV3(
            turn_index=first.questions[0].turn_index, question_id="afa.stop", choice_id="stop"
        ),
    ))
    assert held.status == "held" and not remote.retrieve.calls
    assert len(remote.generate.calls) == 1
    assert remote.generate.calls[0][0][0]["rag_chunks"] == []


def test_remote_cannot_replace_input_facts_or_invent_corpus_content():
    remote = worker()
    altered = CHUNK.model_copy(update={"text": "허용되지 않은 원문 변경"})
    remote.retrieve = Method(lambda *a, **k: RetrievalResult(chunks=[altered], index_version="bad").model_dump(mode="json"))
    client = ModalInferenceClient(worker=remote)
    with pytest.raises(RAGUnavailable, match="invalid_response"):
        asyncio.run(client.prepare(SLMRequest(mode="solution")))


def test_distractors_removed_and_observations_products_preserved():
    client = ModalInferenceClient(worker=worker())
    request = SLMRequest(mode="solution", distractor_refs=[CHUNK.evidence_ref],
                         product_evidence=[{"product_id": "synthetic", "status": "unknown"}],
                         allowed_evidence_refs=["ref:stale", "catalog:verified@v1"])
    prepared = asyncio.run(client.prepare(request))
    assert prepared.request.product_evidence == request.product_evidence
    assert not prepared.request.rag_chunks
    assert prepared.request.allowed_evidence_refs == ["catalog:verified@v1"]


@pytest.mark.parametrize("failure", ["network", "timeout", "invalid"])
def test_rag_failure_skips_slm_and_uses_guarded_fallback(failure):
    async def fail(*a, **k):
        if failure == "timeout":
            raise TimeoutError("private service details must not be echoed")
        if failure == "invalid":
            return {"chunks": [], "index_version": "bad", "kb_judgments": []}
        raise RuntimeError("secret-token-not-for-output")
    remote = worker(); remote.retrieve = Method(fail)
    hub = ControlPlaneV3.with_modal_inference(client=ModalInferenceClient(worker=remote))
    _, final = finish(hub, "failed")
    assert not remote.generate.calls
    assert final.trace.slm_fallback_used and final.trace.rag_chunk_refs == []
    assert "secret" not in final.message
    assert "개별 변경이나 대체 제품 제안은 보류" in final.message


def test_slm_deadline_is_enforced_without_waiting_for_remote_completion():
    async def slow(*a, **k):
        await asyncio.sleep(30)
    remote = worker(); remote.generate = Method(slow)
    result = asyncio.run(ModalInferenceClient(worker=remote).generate(SLMRequest(mode="hold", timeout_seconds=0.01)))
    assert result.fallback_used and result.fallback_reason == "timeout"


def test_remote_response_still_runs_hard_guardrail():
    remote = worker()
    remote.generate = Method(lambda payload: {
        "mode": "solution", "content": "이 제품은 피부염을 치료하고 완치해요.", "cited_evidence_refs": []
    })
    _, result = finish(ControlPlaneV3.with_modal_inference(client=ModalInferenceClient(worker=remote)), "unsafe")
    assert result.trace.guardrail_flags and result.trace.slm_fallback_used
    assert "완치" not in result.message


def test_env_factory_is_lazy_and_health_does_not_claim_remote_readiness(monkeypatch):
    monkeypatch.setenv("PPOPY_INFERENCE_BACKEND", "modal")
    monkeypatch.delenv("PPOPY_SLM_BASE_URL", raising=False)
    hub = build_hub_from_env()
    assert hub.slm_client._worker is None and hub.remote_rag is None
    assert hub.retriever is not None
    health = TestClient(create_control_plane_app(hub)).get("/health").json()
    assert health["rag_configured"] and health["slm_configured"]
    assert health["inference_backend"] == "modal"
    assert health["remote_readiness_checked"] is False
    assert hub.slm_client._worker is None
    assert TestClient(create_control_plane_app()).get("/health").json()["slm_configured"] is True
    monkeypatch.setenv("PPOPY_SLM_BASE_URL", "https://should-not-be-used.invalid")
    with pytest.raises(ValueError, match="Unset"):
        build_hub_from_env()


def test_worker_hold_short_circuits_before_retriever_and_rejects_kb_input():
    def never(*a, **k):
        raise AssertionError("RAG must not run for HOLD")
    runtime = InferenceRuntime(SimpleNamespace(retrieve_for_request=never), None)
    assert runtime.retrieve({"mode": "hold"})["chunks"] == []
    with pytest.raises(ValueError):
        runtime.retrieve({"mode": "solution", "kb_judgments": []})


def test_missing_or_wrong_adapter_fails_before_gpu_imports(tmp_path):
    with pytest.raises(ValueError, match="Upload"):
        InferenceRuntime.load(tmp_path, CORPUS)
    (tmp_path / "adapter_config.json").write_text('{"base_model_name_or_path":"wrong-base"}', encoding="utf-8")
    (tmp_path / "adapter_model.safetensors").write_bytes(b"not-real-weights")
    with pytest.raises(ValueError, match="base model"):
        InferenceRuntime.load(tmp_path, CORPUS)
