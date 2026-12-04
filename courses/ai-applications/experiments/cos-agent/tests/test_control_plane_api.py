"""HTTP API tests for Ppopy v3 Thin Control Plane FastAPI wrapper."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
import httpx

from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.control_plane_api import create_control_plane_app
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient


def _build_mock_hub() -> ControlPlaneV3:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["messages"][1]["content"])
        allowed = user_payload.get("allowed_evidence_refs") or []
        cite = f" [{allowed[0]}]" if allowed else ""
        content = (
            "### 핵심 안내\n세안할 때 마찰을 줄이고 수건으로 가볍게 눌러 닦아 보세요.\n\n"
            f"### 근거 및 이유\n일반 세안 안내에서는 부드러운 세안을 권해요{cite}.\n\n"
            "### 확인이 필요한 한계\n확인되지 않은 항목은 미상(unknown)으로 남겨요."
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(handler),
    )
    return ControlPlaneV3(slm_client=client)


def test_health_endpoint_enforces_preview_invariants():
    app = create_control_plane_app(_build_mock_hub())
    client = TestClient(app)

    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["mode"] == "development_preview"
    assert body["production_enabled"] is False
    assert body["persistence"] == "none"
    assert body["slm_configured"] is True
    assert body["rag_configured"] is True
    assert body["rag_tier2_configured"] is True


def test_demo_solution_turn_single_http_call_returns_cited_solution():
    app = create_control_plane_app(_build_mock_hub())
    client = TestClient(app)

    res = client.post("/v3/demo/solution-turn", json={"request_id": "http-sol-1"})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "completed"
    assert body["mode"] == "development_preview"
    assert body["production_enabled"] is False
    assert body["requires_approval"] is True
    assert body["saved"] is False
    assert body["trace"]["slm_mode"] == "solution"
    assert body["trace"]["slm_fallback_used"] is False
    assert body["trace"]["guardrail_flags"] == []
    assert len(body["trace"]["rag_chunk_refs"]) > 0
    assert body["evidence_refs"] == [body["trace"]["rag_chunk_refs"][0]]


def test_v3_turns_fast_path_and_safe_error_handling():
    app = create_control_plane_app(_build_mock_hub())
    client = TestClient(app)

    first = client.post("/v3/turns", json={"request_id": "http-turn-1"})
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["status"] == "awaiting_user"
    q = first_body["questions"][0]

    # Invalid choice -> 400 without echoing secret/raw text
    bad_choice = client.post(
        "/v3/turns",
        json={
            "request_id": "http-turn-1",
            "choice_selection": {
                "turn_index": q["turn_index"],
                "question_id": q["id"],
                "choice_id": "secret_invalid_choice",
            },
        },
    )
    assert bad_choice.status_code == 400
    assert "secret_invalid_choice" not in bad_choice.text

    # Invalid schema -> 422 without echoing raw input
    bad_schema = client.post(
        "/v3/turns",
        json={
            "request_id": "http-turn-1",
            "message": "sensitive_raw_text_should_not_echo",
            "choice_selection": {
                "turn_index": q["turn_index"],
                "question_id": q["id"],
                "choice_id": q["choices"][0]["id"],
            },
        },
    )
    assert bad_schema.status_code == 422
    assert "sensitive_raw_text_should_not_echo" not in bad_schema.text
