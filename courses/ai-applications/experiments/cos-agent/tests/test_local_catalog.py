"""Tests for optional LocalCatalogOverlay hydration and Guardrail invariants."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import httpx

from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.control_plane_api import create_control_plane_app
from beauty_agent.local_catalog import LocalCatalogOverlay
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.v3_contracts import ChoiceSelectionV3, RuntimeTurnRequestV3

DEMO_ANSWERS = {
    "method.friction": "strong",
    "method.drying": "rubbing_strongly",
}


def _drive_to_stop(hub: ControlPlaneV3, request_id: str):
    resp = hub.handle_turn_sync(RuntimeTurnRequestV3(request_id=request_id))
    while resp.status == "awaiting_user":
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
    return resp


def test_csv_overlay_verified_and_unverified_guardrail(tmp_path: Path):
    csv_path = tmp_path / "catalog.csv"
    csv_path.write_text(
        "\ufeffproduct_id,version,name,role,verification_status,label_guidance\n"
        "DEMO-C,2026.11,합성 검증 클렌저,cleanser,verified,미온수로 부드럽게 세안하세요.\n"
        "DEMO-M,2026.11,합성 미검증 보습제,moisturizer,pending,\n"
        "DEMO-S,unknown,합성 버전미상 선크림,sunscreen,verified,\n",
        encoding="utf-8",
    )

    overlay = LocalCatalogOverlay.from_file(csv_path)
    assert len(overlay) == 3
    assert overlay.get("DEMO-C")["status"] == "verified"
    assert overlay.get("DEMO-M")["status"] == "unverified"
    # Even if verification_status=verified, unknown version must stay unverified
    assert overlay.get("DEMO-S")["status"] == "unverified"

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        payload = json.loads(body["messages"][1]["content"])
        captured.append(payload)
        content = (
            "### 핵심 안내\n확인된 클렌저 정보를 참고해 부드럽게 세안해 주세요 [catalog:DEMO-C@2026.11].\n\n"
            "### 근거 및 이유\n검증된 카탈로그 기록을 반영했어요 [catalog:DEMO-C@2026.11].\n\n"
            "### 확인이 필요한 한계\n미검증 제품 정보는 미상(unknown)으로 남겼어요."
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    slm_client = OpenAICompatSLMClient(
        base_url="http://mock-slm.local/v1",
        model="qwen3-4b-instruct",
        transport=httpx.MockTransport(handler),
    )
    hub = ControlPlaneV3(slm_client=slm_client, local_catalog_path=csv_path)
    final = _drive_to_stop(hub, "req-cat-ok")

    assert len(captured) == 1
    assert "catalog:DEMO-C@2026.11" in captured[0]["allowed_evidence_refs"]
    assert "catalog:DEMO-M@2026.11" not in captured[0]["allowed_evidence_refs"]
    assert "catalog:DEMO-S@unknown" not in captured[0]["allowed_evidence_refs"]
    assert final.status == "completed"
    assert final.trace is not None
    assert final.trace.guardrail_flags == []
    assert "catalog:DEMO-C@2026.11" in final.evidence_refs


def test_unverified_product_claim_and_version_mismatch_blocked(tmp_path: Path):
    json_path = tmp_path / "catalog.json"
    json_path.write_text(
        json.dumps(
            {
                "products": [
                    {
                        "product_id": "DEMO-C",
                        "version": "2026.11",
                        "name": "합성 미검증 클렌저",
                        "role": "cleanser",
                        "verification_status": "unreviewed",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    def unsafe_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "이 제품에는 세라마이드가 함유되어 있어요 [catalog:DEMO-C@1999.01]."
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
    hub = ControlPlaneV3(slm_client=slm_client, local_catalog_path=json_path)
    final = _drive_to_stop(hub, "req-cat-block")

    assert final.trace is not None
    assert final.trace.slm_fallback_used is True
    assert "product_version_mismatch" in final.trace.guardrail_flags
    assert "unverified_product_claim" in final.trace.guardrail_flags


def test_env_var_wires_local_catalog_into_api_health_without_leaking_path(tmp_path: Path, monkeypatch):
    jsonl_path = tmp_path / "secret_local_path.jsonl"
    jsonl_path.write_text(
        json.dumps({"product_id": "DEMO-C", "version": "1.0", "verified": True}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PPOPY_LOCAL_CATALOG_PATH", str(jsonl_path))

    app = create_control_plane_app()
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["local_catalog_loaded"] is True
    assert "secret_local_path" not in res.text


def test_korean_spreadsheet_headers_and_conflict_markers(tmp_path: Path):
    csv_path = tmp_path / "korean_catalog.csv"
    csv_path.write_text(
        "\ufeff제품 ID,브랜드,단품명,원본 상품명,분류,전성분 상태,제품버전표기,버전확인상태\n"
        "SYN-K1,합성브랜드,합성 순한 클렌저,합성 순한 클렌저 기획,cleanser,verified,2026.11,\n"
        "SYN-K2,합성브랜드,,합성 충돌 보습제,moisturizer,verified,2026.11,출처충돌\n"
        "SYN-K3,합성브랜드,합성 선크림,합성 선크림,sunscreen,verified,,\n",
        encoding="utf-8",
    )

    overlay = LocalCatalogOverlay.from_file(csv_path)
    assert len(overlay) == 3

    k1 = overlay.get("SYN-K1")
    assert k1 is not None
    assert k1["status"] == "verified"
    assert k1["brand"] == "합성브랜드"
    assert k1["role"] == "cleanser"
    assert k1["evidence_ref"] == "catalog:SYN-K1@2026.11"

    # Conflict marker in 버전확인상태 forces unverified
    k2 = overlay.get("SYN-K2")
    assert k2 is not None
    assert k2["status"] == "unverified"
    assert k2["name"] == "합성 충돌 보습제"

    # Empty 제품버전표기 -> version="unknown" -> unverified
    k3 = overlay.get("SYN-K3")
    assert k3 is not None
    assert k3["version"] == "unknown"
    assert k3["status"] == "unverified"
