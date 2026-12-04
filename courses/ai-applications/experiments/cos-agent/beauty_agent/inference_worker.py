"""GPU worker implementation. Heavy imports happen only inside load()."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .rag.corpus import load_corpus_entries
from .slm._citations import extract_citations
from .slm.prompt_builder import build_messages
from .slm.rule_fallback import RuleBaselineFallback
from .v3_contracts import RetrievalResult, SLMRequest, SLMResponse

BASE_MODEL = "Qwen/Qwen3-4B-Instruct-2507"
BASE_REVISION = "cdbee75f17c01a7cc42f958dc650907174af0554"
EMBED_REVISION = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
RERANK_REVISION = "e61197ed45024b0ed8a2d74b80b4d909f1255473"


class InferenceRuntime:
    def __init__(self, retriever: Any, generator: Any) -> None:
        self.retriever = retriever
        self.generator = generator

    def retrieve(self, payload: dict, *, top_k: int = 5) -> dict:
        request = SLMRequest.model_validate(payload)
        if request.mode != "solution":
            return RetrievalResult(index_version="modal-not-called").model_dump(mode="json")
        if request.reference_question is not None:
            raise ValueError("Tier 2 questions require a source-scoped adapter, not this routine endpoint")
        return self.retriever.retrieve_for_request(request, top_k=top_k).model_dump(mode="json")

    def generate(self, payload: dict) -> dict:
        request = SLMRequest.model_validate(payload)
        if request.mode not in {"solution", "hold"}:
            raise ValueError("Only solution and hold modes are supported")
        return self.generator.generate(request).model_dump(mode="json")

    @classmethod
    def load(cls, adapter_dir: Path, corpus_dir: Path) -> InferenceRuntime:
        # Fail before downloading/loading models if the colleague has not
        # supplied the selected QLoRA adapter. Never silently serve the Base.
        config_path = adapter_dir / "adapter_config.json"
        weights_path = adapter_dir / "adapter_model.safetensors"
        if not config_path.is_file() or not weights_path.is_file():
            raise ValueError("Upload the selected adapter_config.json and adapter_model.safetensors to the Modal volume")
        adapter_config = json.loads(config_path.read_text(encoding="utf-8"))
        if adapter_config.get("base_model_name_or_path") != BASE_MODEL:
            raise ValueError("Adapter base model does not match the pinned Qwen3-4B-Instruct-2507")
        if adapter_config.get("revision") not in {None, BASE_REVISION}:
            raise ValueError("Adapter revision differs from the pinned base revision")

        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        from .rag.qwen import QwenEmbedder, QwenReranker
        from .rag.retriever import TwoStageReferenceRetriever

        if not torch.cuda.is_available():
            raise RuntimeError("This worker requires Modal T4 CUDA; CPU fallback is not enabled")
        entries = load_corpus_entries(corpus_dir)
        retriever = TwoStageReferenceRetriever(
            entries,
            QwenEmbedder(device="cuda", dtype="float16", revision=EMBED_REVISION),
            QwenReranker(device="cuda", dtype="float16", revision=RERANK_REVISION),
            threshold=0.95,
            stage1_k=15,
            use_faiss=True,
        )
        tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL, revision=BASE_REVISION, trust_remote_code=False)
        base = AutoModelForCausalLM.from_pretrained(
            BASE_MODEL,
            revision=BASE_REVISION,
            torch_dtype=torch.float16,
            device_map={"": 0},
            attn_implementation="sdpa",
            trust_remote_code=False,
            quantization_config=BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.float16,
            ),
        )
        model = PeftModel.from_pretrained(base, str(adapter_dir), is_trainable=False).eval()
        digest = hashlib.sha256()
        for path in [config_path, weights_path]:
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        generator = TransformersSolutionGenerator(model, tokenizer, digest.hexdigest())
        return cls(retriever, generator)

    def health(self) -> dict:
        import torch

        return {
            "mode": "development_preview",
            "production_enabled": False,
            "gpu": torch.cuda.get_device_name(0),
            "corpus_chunks": len(self.retriever.entries),
            "index_version": self.retriever.index_version,
            "rag_backend": "qwen-embedding+reranker/faiss-cpu",
            "model": BASE_MODEL,
            "base_revision": BASE_REVISION,
            "adapter_sha256": self.generator.adapter_revision,
            "quantization": "nf4",
            "requires_approval": True,
            "saved": False,
        }


class TransformersSolutionGenerator:
    def __init__(self, model: Any, tokenizer: Any, adapter_revision: str) -> None:
        self.model = model
        self.tokenizer = tokenizer
        self.adapter_revision = adapter_revision

    def generate(self, request: SLMRequest) -> SLMResponse:
        import torch

        inputs = self.tokenizer.apply_chat_template(
            build_messages(request), tokenize=True, add_generation_prompt=True,
            return_dict=True, return_tensors="pt",
        ).to("cuda:0")
        prompt_length = inputs["input_ids"].shape[1]
        max_new_tokens = 384
        if prompt_length + max_new_tokens > 4096:
            raise ValueError("Prompt exceeds the serving budget; silent input truncation is disabled")
        with torch.inference_mode():
            output = self.model.generate(
                **inputs, do_sample=False, max_new_tokens=max_new_tokens,
                max_time=min(12.0, request.timeout_seconds * 0.8),
                eos_token_id=self.tokenizer.eos_token_id,
                pad_token_id=self.tokenizer.eos_token_id, use_cache=True,
            )
        tail = output[0, prompt_length:]
        # A time/token stop is not a completed teacher-style answer.
        if not len(tail) or int(tail[-1]) != self.tokenizer.eos_token_id:
            return RuleBaselineFallback().build(request, reason="timeout")
        content = self.tokenizer.decode(tail, skip_special_tokens=True).strip()
        if not content or len(content.encode("utf-8")) > request.max_response_bytes:
            return RuleBaselineFallback().build(request, reason="invalid_response")
        return SLMResponse(
            mode=request.mode, content=content, cited_evidence_refs=extract_citations(content),
            model=BASE_MODEL, adapter_revision=self.adapter_revision,
        )
