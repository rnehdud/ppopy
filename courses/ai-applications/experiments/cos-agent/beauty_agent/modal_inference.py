"""Lazy Modal transport; no SDK login, GPU import or model loading on the CPU hub."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from .rag.corpus import load_corpus_entries
from .rag.handoff import PreparedRAGInput
from .slm.rule_fallback import RuleBaselineFallback
from .v3_contracts import RetrievalResult, SLMRequest, SLMResponse


class RAGUnavailable(RuntimeError):
    """A fixed safe code, never a remote exception or credential-bearing message."""


class ModalInferenceClient:
    """One authenticated deployed worker implements RAG and SolutionGenerator.

    ``worker`` is injectable for offline tests. The real Modal SDK is imported
    only on the first stop-turn call, never during module/app import.
    """

    def __init__(
        self,
        *,
        app_name: str = "ppopy-rag-slm",
        class_name: str = "InferenceWorker",
        environment_name: str | None = None,
        corpus_dir: Path | None = None,
        worker: Any = None,
    ) -> None:
        if not app_name.strip() or not class_name.strip():
            raise ValueError("Modal app and class names must be nonempty")
        self.app_name = app_name
        self.class_name = class_name
        self.environment_name = environment_name
        self._worker = worker
        corpus = corpus_dir or Path(__file__).resolve().parents[1] / "data/rag/corpus"
        self._chunks = {e.chunk.evidence_ref: e.chunk for e in load_corpus_entries(corpus)}
        self._fallback = RuleBaselineFallback()

    def _get_worker(self):
        if self._worker is None:
            import modal

            self._worker = modal.Cls.from_name(
                self.app_name, self.class_name, environment_name=self.environment_name
            )()
        return self._worker

    async def _call(self, method: str, request: SLMRequest, **kwargs):
        # Wire controls travel to the worker, not to the model prompt. The model
        # still uses the canonical build_messages() serializer on the worker.
        remote = getattr(self._get_worker(), method)
        return await asyncio.wait_for(
            remote.remote.aio(request.model_dump(mode="json"), **kwargs),
            timeout=request.timeout_seconds,
        )

    async def prepare(self, request: SLMRequest, *, top_k: int = 5) -> PreparedRAGInput:
        if not 1 <= top_k <= 5:
            raise ValueError("top_k must be between 1 and 5")
        if request.mode != "solution":
            return PreparedRAGInput(request, RetrievalResult(index_version="modal-not-called"))
        # The current control plane has no explicit Tier 2 source selector.
        # Do not turn a source question into an unrestricted Tier 1 search.
        if request.reference_question is not None:
            raise RAGUnavailable("invalid_response")
        try:
            result = RetrievalResult.model_validate(await self._call("retrieve", request, top_k=top_k))
            refs = [c.evidence_ref for c in result.chunks]
            if len(refs) > top_k or len(set(refs)) != len(refs):
                raise ValueError("invalid retrieval size")
            for chunk in result.chunks:
                if chunk.evidence_ref not in self._chunks or chunk != self._chunks[chunk.evidence_ref]:
                    raise ValueError("remote corpus differs from the control plane corpus")
            chunks = [c for c in result.chunks if c.evidence_ref not in request.distractor_refs]
            data = request.model_dump()
            data["rag_chunks"] = [c.model_dump() for c in chunks]
            catalog_refs = [r for r in request.allowed_evidence_refs if r.startswith(("catalog:", "alternative:"))]
            data["allowed_evidence_refs"] = list(dict.fromkeys(catalog_refs + [c.evidence_ref for c in chunks]))
            prepared = SLMRequest.model_validate(data)
            return PreparedRAGInput(prepared, result.model_copy(update={"chunks": chunks}))
        except (asyncio.TimeoutError, TimeoutError):
            raise RAGUnavailable("timeout") from None
        except (ValueError, TypeError, KeyError):
            raise RAGUnavailable("invalid_response") from None
        except Exception:
            raise RAGUnavailable("network_error") from None

    async def generate(self, request: SLMRequest) -> SLMResponse:
        if request.mode not in {"solution", "hold"}:
            raise ValueError("Modal Solution worker does not implement NLU or question mode")
        try:
            raw = await self._call("generate", request)
            if len(json.dumps(raw, ensure_ascii=False).encode("utf-8")) > request.max_response_bytes:
                return self._fallback.build(request, reason="response_too_large")
            response = SLMResponse.model_validate(raw)
            if response.mode != request.mode or not response.content.strip():
                raise ValueError("remote mode/content mismatch")
            return response
        except (asyncio.TimeoutError, TimeoutError):
            return self._fallback.build(request, reason="timeout")
        except (ValueError, TypeError, KeyError):
            return self._fallback.build(request, reason="invalid_response")
        except Exception:
            return self._fallback.build(request, reason="network_error")
