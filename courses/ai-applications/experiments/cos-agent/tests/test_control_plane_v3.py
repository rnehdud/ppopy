"""End-to-end tests for Ppopy v3 Control Plane Hub (PR #42 AFA v5 + RAG + SLM + Guardrail)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.v3_contracts import ChoiceSelectionV3, Layer2Selection, RuntimeTurnRequestV3

DEMO_ANSWERS = {
    "method.friction": "strong",
    "method.drying": "rubbing_strongly",
}


def test_session_history_reaches_slm_prompt_and_relative_date_guardrail():
    captured = []

    def handler(request):
        body = json.loads(request.content)
        payload = json.loads(body['messages'][1]['content'])
        captured.append(payload)
        return httpx.Response(200, json={'choices':[{'message':{'content':
            '### 핵심 안내\n3일 전 보고와 비교해요.\n\n'
            '### 근거 및 이유\n확인된 자료만 참고해요.\n\n'
            '### 확인이 필요한 한계\n미확인 값은 단정하지 않아요.'}}]})

    client = OpenAICompatSLMClient(base_url='http://mock-slm.local/v1', model='test',
                                 transport=httpx.MockTransport(handler))
    hub = ControlPlaneV3(slm_client=client)
    session = hub._get_or_create_session('history-guard')
    session.doc.update(context_as_of='2026-12-03T00:30:00+09:00', previous_reports=[{
        'recorded_at':'2026-12-01T15:30:00Z', 'field':'method.friction', 'value':'gentle',
    }])
    _, final = _drive_demo_to_stop(hub, 'history-guard')
    assert captured[0]['user_context']['previous_reports'][0]['days_ago'] == 1
    assert 'relative_date_mismatch' in final.trace.guardrail_flags
    assert final.trace.slm_fallback_used


def _drive_demo_to_stop(hub: ControlPlaneV3, request_id: str):
    resp = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id=request_id))
    question_turns = 0
    while resp.status == "awaiting_user":
        question_turns += 1
        assert resp.trace is not None
        assert resp.trace.slm_mode is None
        assert resp.trace.rag_chunk_refs == []
        assert resp.requires_approval is True
        assert resp.saved is False

        q = resp.questions[0]
        field_id = q.id.split("|")[-1]
        choice_ids = {c.id for c in q.choices if c.id != "stop"}
        chosen_id = DEMO_ANSWERS.get(
            field_id,
            "ordinary" if "ordinary" in choice_ids else "unknown",
        )
        resp = hub.handle_turn_sync(
            RuntimeTurnRequestV3(
                request_id=request_id,
                choice_selection=ChoiceSelectionV3(
                    turn_index=q.turn_index,
                    question_id=q.id,
                    choice_id=chosen_id,
                ),
            )
        )
        if resp.status == "awaiting_user":
            assert resp.trace is not None
            assert resp.trace.nlu_skipped_fast_path is True
    return question_turns, resp


def test_full_afa_v5_solution_mode_with_rag_slm_and_guardrail():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        captured_payloads.append(user_payload)
        assert "kb_judgments" not in user_payload
        allowed = user_payload.get("allowed_evidence_refs") or []
        cite = f" [{allowed[0]}]" if allowed else ""
        content = (
            "### 핵심 안내\n세안할 때 마찰을 줄이고 수건으로 가볍게 눌러 닦아 보세요.\n\n"
            f"### 근거 및 이유\n일반 세안 안내에서는 부드러운 세안과 마찰 감소를 권해요{cite}.\n\n"
            "### 확인이 필요한 한계\n확인되지 않은 항목은 미상(unknown)으로 남기고 단정하지 않아요."
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
        )

    slm_client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(handler),
    )
    hub = ControlPlaneV3(slm_client=slm_client)

    question_turns, final = _drive_demo_to_stop(hub, "req-e2e-sol")

    assert question_turns == 12
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["mode"] == "solution"
    assert final.status == "completed"
    assert final.mode == "development_preview"
    assert final.production_enabled is False
    assert final.requires_approval is True
    assert final.saved is False
    assert final.trace is not None
    assert final.trace.slm_mode == "solution"
    assert final.trace.slm_fallback_used is False
    assert final.trace.guardrail_flags == []
    assert len(final.trace.rag_chunk_refs) > 0
    assert final.evidence_refs == [final.trace.rag_chunk_refs[0]]
    assert "afa_ms" in final.trace.latency_ms
    assert "rag_ms" in final.trace.latency_ms
    assert "slm_ms" in final.trace.latency_ms
    assert "guardrail_ms" in final.trace.latency_ms


def test_early_stop_enters_hold_mode_and_skips_rag():
    captured_modes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        captured_modes.append(user_payload["mode"])
        assert user_payload["rag_chunks"] == []
        content = (
            "### 개별 권고 보류 안내\n현재 확인된 정보가 부족해 개별 권고를 보류해요.\n\n"
            "### 필요한 다음 단계\n필요한 항목을 추가로 확인하거나 전문가와 상담해 주세요."
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
        )

    slm_client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(handler),
    )
    hub = ControlPlaneV3(slm_client=slm_client)

    first = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id="req-hold"))
    assert first.status == "awaiting_user"

    held = hub.handle_turn_sync(
        RuntimeTurnRequestV3(
            request_id="req-hold",
            choice_selection=ChoiceSelectionV3(
                turn_index=first.questions[0].turn_index,
                question_id="afa.stop",
                choice_id="stop",
            ),
        )
    )
    assert captured_modes == ["hold"]
    assert held.status == "held"
    assert held.hold_reason is not None
    assert held.evidence_refs == []
    assert held.trace is not None
    assert held.trace.slm_mode == "hold"
    assert held.trace.rag_chunk_refs == []
    assert held.trace.guardrail_flags == []
    assert held.trace.slm_fallback_used is False


def test_slm_timeout_triggers_rule_baseline_fallback():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated 15s timeout")

    slm_client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(timeout_handler),
    )
    hub = ControlPlaneV3(slm_client=slm_client)

    _, final = _drive_demo_to_stop(hub, "req-timeout")
    assert final.status == "completed"
    assert final.trace is not None
    assert final.trace.slm_fallback_used is True
    assert final.trace.guardrail_flags == []
    assert "### 핵심 안내" in final.message


def test_guardrail_blocks_clinical_claim_and_falls_back():
    def unsafe_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "아토피 피부염으로 진단합니다. 이 방법으로 80% 개선됩니다."
                        }
                    }
                ]
            },
        )

    slm_client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(unsafe_handler),
    )
    hub = ControlPlaneV3(slm_client=slm_client)

    _, final = _drive_demo_to_stop(hub, "req-unsafe")
    assert final.status == "completed"
    assert final.trace is not None
    assert "clinical_or_safety_claim" in final.trace.guardrail_flags
    assert final.trace.slm_fallback_used is True
    assert "아토피 피부염으로 진단" not in final.message


def test_invalid_choice_selection_raises_without_corrupting_session():
    hub = ControlPlaneV3()
    first = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id="req-bad-choice"))
    q = first.questions[0]

    with pytest.raises(ValueError, match="Invalid choice_id"):
        asyncio.run(
            hub.handle_turn(
                RuntimeTurnRequestV3(
                    request_id="req-bad-choice",
                    choice_selection=ChoiceSelectionV3(
                        turn_index=q.turn_index,
                        question_id=q.id,
                        choice_id="nonexistent_choice",
                    ),
                )
            )
        )

    snapshot = hub.get_session_snapshot("req-bad-choice")
    assert snapshot is not None
    assert snapshot["turn_index"] == 1
    assert snapshot["last_question_id"] == q.id


@pytest.mark.parametrize(
    "fixture_name",
    [
        "virtual_user_01_cleansing_sun.json",
        "virtual_user_02_moisturizing_dry.json",
        "virtual_user_03_recent_breakout_hold.json",
        "user_01_daily_cleansing_sun.json",
        "user_02_dry_two_step_moisturizer.json",
        "user_03_waterproof_sun_cleansing_water.json",
        "user_04_recent_breakout_conflict_hold.json",
    ],
)
def test_virtual_user_fixtures_run_end_to_end(fixture_name: str):
    from pathlib import Path

    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "data"
        / "fixtures"
        / "virtual_users"
        / fixture_name
    )
    hub = ControlPlaneV3(fixture_path=fixture_path)
    turns, final = _drive_demo_to_stop(hub, f"req-{fixture_name}")
    assert turns >= 1
    assert final.status in ("completed", "held")
    assert final.requires_approval is True
    assert final.saved is False
    assert final.trace is not None
    assert final.trace.guardrail_flags == []


def test_default_retriever_loads_tier1_and_tier2_without_leaking_tier2():
    hub = ControlPlaneV3()
    assert hub.retriever is not None
    entries = hub.retriever.entries
    assert len(entries) == 243
    tier1 = [e for e in entries if e.chunk.layer2 is None]
    tier2 = [e for e in entries if e.chunk.layer2 is not None]
    assert len(tier1) == 151
    assert len(tier2) == 92

    _, final = _drive_demo_to_stop(hub, "req-tier1-isolation")
    assert final.status == "completed"
    assert final.trace is not None
    assert all(
        not ref.startswith(("ref:regulatory-", "ref:safety_method-"))
        for ref in final.trace.rag_chunk_refs
    )


def test_tier2_source_scoped_solution_and_source_miss():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        captured_payloads.append(user_payload)
        allowed = user_payload.get("allowed_evidence_refs") or []
        cite = f" [{allowed[0]}]" if allowed else ""
        content = (
            "### 핵심 안내\n선택된 문헌 범위를 기준으로 설명을 정리해요.\n\n"
            f"### 근거 및 이유\n문헌에 기재된 범위와 조건을 그대로 전달해요{cite}.\n\n"
            "### 확인이 필요한 한계\n현재 제품이나 법적 적합성은 이 자료만으로 확정할 수 없어요."
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    slm_client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(handler),
    )
    hub = ControlPlaneV3(slm_client=slm_client)
    assert hub.retriever is not None
    sample_meta = next(
        e.chunk.layer2
        for e in hub.retriever.entries
        if e.chunk.layer2 is not None and e.chunk.layer2.unit_id == "L2U-0001"
    )
    scope = [
        Layer2Selection(
            source_id=sample_meta.source_id,
            jurisdiction=sample_meta.jurisdiction,
            document_version=sample_meta.document_version,
            as_of=sample_meta.as_of,
            purpose="source_explanation_only",
        )
    ]

    # Complete AFA turns first, then submit Tier 2 source_question + source_scope
    _, _ = _drive_demo_to_stop(hub, "req-tier2-ok")
    captured_payloads.clear()
    tier2_resp = hub.handle_turn_sync(
        RuntimeTurnRequestV3(
            request_id="req-tier2-ok",
            source_question="systemic exposure dose SCCS",
            source_scope=scope,
        )
    )
    assert tier2_resp.status == "completed"
    assert tier2_resp.trace is not None
    assert tier2_resp.trace.slm_mode == "solution"
    assert any(
        ref.startswith(("ref:regulatory-", "ref:safety_method-"))
        for ref in tier2_resp.trace.rag_chunk_refs
    )
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["reference_question"] == "systemic exposure dose SCCS"
    assert all("layer2" in chunk for chunk in captured_payloads[0]["rag_chunks"])

    # Source miss: mismatched version must skip SLM and return held
    miss_scope = [
        Layer2Selection(
            source_id=sample_meta.source_id,
            jurisdiction=sample_meta.jurisdiction,
            document_version="nonexistent-version-999",
            as_of=sample_meta.as_of,
            purpose="source_explanation_only",
        )
    ]
    _, _ = _drive_demo_to_stop(hub, "req-tier2-miss")
    captured_payloads.clear()
    miss_resp = hub.handle_turn_sync(
        RuntimeTurnRequestV3(
            request_id="req-tier2-miss",
            source_question="systemic exposure dose SCCS",
            source_scope=miss_scope,
        )
    )
    assert miss_resp.status == "held"
    assert miss_resp.evidence_refs == []
    assert miss_resp.requires_approval is True
    assert miss_resp.saved is False
    assert miss_resp.trace is not None
    assert miss_resp.trace.slm_mode is None
    assert "tier2_source_miss" in miss_resp.trace.guardrail_flags
    assert captured_payloads == []


def test_runtime_turn_request_rejects_incomplete_tier2_scope():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RuntimeTurnRequestV3(
            request_id="req-invalid-tier2",
            source_question="SCCS question without scope",
        )
    with pytest.raises(ValidationError):
        RuntimeTurnRequestV3(
            request_id="req-invalid-tier2-2",
            source_scope=[
                Layer2Selection(
                    source_id="src",
                    jurisdiction="EU",
                    document_version="v1",
                    as_of="2026-01-01",
                    purpose="source_explanation_only",
                )
            ],
        )
