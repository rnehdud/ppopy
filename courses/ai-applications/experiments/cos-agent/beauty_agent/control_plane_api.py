"""Thin FastAPI HTTP wrapper over ControlPlaneV3 for CLI, iOS, and team integration."""

from __future__ import annotations

import os
from pathlib import Path
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .control_plane import ControlPlaneV3
from .v3_contracts import ChoiceSelectionV3, RuntimeTurnRequestV3, RuntimeTurnResponseV3

DEFAULT_DEMO_ANSWERS: dict[str, str] = {
    "method.friction": "strong",
    "method.drying": "rubbing_strongly",
}


class DemoSolutionTurnRequest(BaseModel):
    """Single-call smoke request to jump straight to the RAG + SLM Solution turn."""

    model_config = ConfigDict(extra="forbid")

    request_id: str | None = Field(default=None, min_length=1, max_length=120)
    answers: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_DEMO_ANSWERS))


def build_hub_from_env() -> ControlPlaneV3:
    """Construct ControlPlaneV3 from environment variables for zero-code team wiring."""
    fixture_raw = os.environ.get("PPOPY_AFA_FIXTURE", "").strip()
    fixture_path = Path(fixture_raw) if fixture_raw else None
    catalog_raw = os.environ.get("PPOPY_LOCAL_CATALOG_PATH", "").strip()
    local_catalog_path = Path(catalog_raw) if catalog_raw else None
    base_url = os.environ.get("PPOPY_SLM_BASE_URL", "").strip()
    model = os.environ.get("PPOPY_SLM_MODEL", "qwen3-4b-instruct").strip() or "qwen3-4b-instruct"
    api_key = os.environ.get("PPOPY_SLM_API_KEY", "").strip() or None
    backend = os.environ.get("PPOPY_INFERENCE_BACKEND", "auto").strip().lower()
    deployed_app = os.environ.get('PPOPY_MODAL_DEPLOYED_APP', '').strip()
    if backend == 'auto' and deployed_app and not base_url:
        backend = 'modal'
    if backend not in {"auto", "offline", "openai", "modal"}:
        raise ValueError("PPOPY_INFERENCE_BACKEND must be auto/offline/openai/modal")
    if backend == "modal":
        if base_url:
            raise ValueError("Unset PPOPY_SLM_BASE_URL when using the Modal backend")
        from .modal_inference import ModalInferenceClient
        # Remote generation only: both local tiers and the hard guardrail remain active.
        remote = ModalInferenceClient(
            app_name=deployed_app or os.environ.get("PPOPY_MODAL_APP", "ppopy-rag-slm").strip(),
            environment_name=os.environ.get("PPOPY_MODAL_ENVIRONMENT", "").strip() or None,
        )
        hub = ControlPlaneV3(
            slm_client=remote,
            fixture_path=fixture_path,
            local_catalog_path=local_catalog_path,
        )
        hub.inference_backend = 'modal'
        return hub
    if backend == "openai" and not base_url:
        raise ValueError("OpenAI backend requires PPOPY_SLM_BASE_URL")
    if backend == "offline" and base_url:
        # Explicit offline is a kill switch; preserve the URL for a one-line toggle.
        base_url = ''

    if base_url:
        return ControlPlaneV3.with_openai_compat_slm(
            base_url=base_url,
            model=model,
            api_key=api_key,
            daily_base_url=os.environ.get('PPOPY_DAILY_SLM_BASE_URL','').strip() or None,
            daily_model=os.environ.get('PPOPY_DAILY_SLM_MODEL','ppopy-qwen35-9b-base').strip(),
            daily_api_key=os.environ.get('PPOPY_DAILY_SLM_API_KEY','').strip() or None,
            max_tokens=int(os.environ.get('PPOPY_SLM_MAX_TOKENS','512')),
            fixture_path=fixture_path,
            local_catalog_path=local_catalog_path,
        )
    return ControlPlaneV3(fixture_path=fixture_path, local_catalog_path=local_catalog_path)


def create_control_plane_app(hub: ControlPlaneV3 | None = None) -> FastAPI:
    """Create a FastAPI app wrapping ControlPlaneV3 with safe error handling."""
    runtime_hub = hub if hub is not None else build_hub_from_env()
    slm_configured = type(runtime_hub.slm_client).__name__ != "_FallbackOnlyGenerator"

    app = FastAPI(
        title="Ppopy v3 Control Plane API",
        version="3.0.0-preview",
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # Never echo raw user input in validation errors.
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "invalid_input",
                    "message": "합성 입력과 Ppopy v3 API 스키마를 확인해 주세요.",
                }
            },
        )

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "mode": "development_preview",
            "production_enabled": False,
            "persistence": "none",
            "slm_configured": slm_configured,
            "slm_model": getattr(runtime_hub.slm_client,'_model',None),
            "daily_slm_model": getattr(runtime_hub.daily_slm_client,'_model',None),
            "slm_max_tokens": getattr(runtime_hub.slm_client,'_max_tokens',None),
            "rag_configured": runtime_hub.retriever is not None or runtime_hub.remote_rag is not None,
            "rag_tier2_configured": (
                runtime_hub.retriever is not None
                and any(entry.chunk.layer2 is not None for entry in runtime_hub.retriever.entries)
            ),
            "inference_backend": getattr(runtime_hub, 'inference_backend',
                'modal' if runtime_hub.remote_rag is not None else
                'openai' if type(runtime_hub.slm_client).__name__ == 'OpenAICompatSLMClient' else
                'offline' if not slm_configured else 'local_or_openai'),
            "remote_readiness_checked": False,
            "local_catalog_loaded": runtime_hub.local_catalog is not None,
        }

    @app.post("/v3/turns", response_model=RuntimeTurnResponseV3)
    async def handle_v3_turn(payload: RuntimeTurnRequestV3):
        try:
            return await runtime_hub.handle_turn(payload)
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "code": "invalid_turn_state",
                        "message": "유효하지 않은 선택지 또는 세션 요청입니다.",
                    }
                },
            )

    @app.post("/v3/demo/solution-turn", response_model=RuntimeTurnResponseV3)
    async def demo_solution_turn(payload: DemoSolutionTurnRequest | None = None):
        """Play synthetic AFA v5 turns in memory and return the final RAG + SLM Solution turn."""
        req = payload if payload is not None else DemoSolutionTurnRequest()
        request_id = req.request_id or f"demo-sol-{uuid.uuid4().hex[:8]}"
        answers = req.answers or DEFAULT_DEMO_ANSWERS

        resp = await runtime_hub.handle_turn(RuntimeTurnRequestV3(request_id=request_id))
        while resp.status == "awaiting_user":
            question = resp.questions[0]
            field_id = question.id.split("|")[-1]
            choice_ids = {c.id for c in question.choices if c.id != "stop"}
            chosen_id = answers.get(
                question.id,
                answers.get(field_id, "ordinary" if "ordinary" in choice_ids else "unknown"),
            )
            if chosen_id not in choice_ids:
                chosen_id = "ordinary" if "ordinary" in choice_ids else "unknown"
            resp = await runtime_hub.handle_turn(
                RuntimeTurnRequestV3(
                    request_id=request_id,
                    choice_selection=ChoiceSelectionV3(
                        turn_index=question.turn_index,
                        question_id=question.id,
                        choice_id=chosen_id,
                    ),
                )
            )
        return resp

    return app


app = create_control_plane_app()
