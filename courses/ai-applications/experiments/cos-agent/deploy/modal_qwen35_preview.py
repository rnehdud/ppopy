"""Run a bounded Qwen3.5 Base inference preview on one Modal A100 40GB."""

import json
from pathlib import Path
import sys
from time import perf_counter

import modal

COS_ROOT = Path(__file__).resolve().parents[1]
MODEL = "Qwen/Qwen3.5-9B"
REVISION = "main"
app = modal.App("ppopy-qwen35-preview")
hf_cache = modal.Volume.from_name("ppopy-hf-cache", create_if_missing=True)
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("torch==2.9.1", index_url="https://download.pytorch.org/whl/cu128")
    .pip_install("transformers==5.4.0", "accelerate==1.12.0", "pydantic==2.12.5")
    .env({"PYTHONPATH": "/app", "TOKENIZERS_PARALLELISM": "false", "HF_HOME": "/hf-cache"})
    .add_local_dir(COS_ROOT / "beauty_agent", "/app/beauty_agent", ignore=["**/__pycache__/**", "**/*.pyc"])
)


@app.cls(image=image, gpu="A100-40GB", cpu=4, memory=32768, timeout=120, startup_timeout=900,
         scaledown_window=600, min_containers=0, max_containers=1, volumes={"/hf-cache": hf_cache})
class InferenceWorker:
    @modal.enter()
    def load(self):
        import torch
        from transformers import AutoModelForImageTextToText, AutoTokenizer

        started = perf_counter()
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
        self.model = AutoModelForImageTextToText.from_pretrained(
            MODEL, revision=REVISION, dtype=torch.bfloat16, device_map={"": 0},
            attn_implementation="sdpa",
        ).eval()
        hf_cache.commit()
        self.metadata = {
            "model": MODEL, "revision": REVISION, "gpu": torch.cuda.get_device_name(0),
            "gpu_memory_bytes": torch.cuda.get_device_properties(0).total_memory,
            "load_seconds": round(perf_counter() - started, 3),
        }

    def _infer(self, payload):
        import torch

        from beauty_agent.slm._citations import extract_citations
        from beauty_agent.slm.prompt_builder import build_messages
        from beauty_agent.slm.rule_fallback import RuleBaselineFallback
        from beauty_agent.v3_contracts import SLMRequest, SLMResponse

        request = SLMRequest.model_validate(payload)
        if request.mode not in {"hold", "solution"}:
            raise ValueError("Only routine solution and hold requests are supported")
        messages = build_messages(request)
        if request.mode == "solution":
            messages[0]["content"] += (
                " 오늘의 날씨(기온·습도·UV), 추정 활동 힌트, 확인된 기존 루틴과 참고 문헌(rag_chunks)을"
                " 바탕으로 3~4문장의 자연스러운 한국어 아침 참고 안내를 작성하세요."
                " 입력 JSON의 메타 문구를 그대로 복사하지 마세요."
                " routine.prior_solution_guidance가 있으면 그 기준 루틴 안내의 핵심 방향을 유지하고"
                " 제품 교체·루틴 변경 없이 오늘의 날씨·일정 힌트와 결합해 실행 참고 안내로 재가공하세요."
            )
        tokenizer = self.tokenizer
        inputs = tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True,
            enable_thinking=False, return_dict=True, return_tensors="pt",
        ).to("cuda:0")
        prompt_tokens = inputs["input_ids"].shape[1]
        if prompt_tokens + 384 > 8192:
            raise ValueError("Synthetic request exceeds the preview context budget")
        max_new_tokens = 384
        time_limit = min(13.5, request.timeout_seconds * 0.9)
        started = perf_counter()
        with torch.inference_mode():
            output = self.model.generate(
                **inputs, do_sample=False, max_new_tokens=max_new_tokens,
                max_time=time_limit,
                eos_token_id=tokenizer.eos_token_id, pad_token_id=tokenizer.eos_token_id,
            )
        tail = output[0, prompt_tokens:]
        generation_seconds = round(perf_counter() - started, 3)
        content = tokenizer.decode(tail, skip_special_tokens=True).strip()
        finished = bool(len(tail)) and int(tail[-1]) == tokenizer.eos_token_id
        if finished and content and len(content.encode("utf-8")) <= request.max_response_bytes:
            response = SLMResponse(
                mode=request.mode, model=MODEL, content=content,
                cited_evidence_refs=extract_citations(content),
            )
        else:
            reason = "timeout" if not finished and generation_seconds >= time_limit else "invalid_response"
            response = RuleBaselineFallback().build(request, reason=reason)
        return request, response, {
            "prompt_tokens": prompt_tokens, "generated_tokens": len(tail), "reached_eos": finished,
            "generation_seconds": generation_seconds,
        }

    @modal.method()
    def generate(self, payload: dict) -> dict:
        _, response, _ = self._infer(payload)
        return response.model_dump(mode="json")

    @modal.method()
    def replay(self, payloads: list[dict]) -> dict:
        from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail

        if not 1 <= len(payloads) <= 8:
            raise ValueError("Provide 1–8 synthetic requests")
        guardrail = HardSafetyGuardrail()
        results = []
        for payload in payloads:
            request, response, metrics = self._infer(payload)
            guarded = guardrail.validate(request, response)
            results.append({**metrics, "guardrail_flags": guarded.flags,
                            "response": guarded.safe_response.model_dump(mode="json")})
        return {
            **self.metadata, "mode": "development_preview", "production_enabled": False,
            "requires_approval": True, "saved": False, "results": results,
        }

    @modal.method()
    def health(self) -> dict:
        return self.metadata


@app.local_entrypoint()
def main(requests: str = "", report: str = "", serve_port: int = 0):
    worker = InferenceWorker()
    if serve_port:
        if requests or report:
            raise ValueError("Choose either the local web preview or a synthetic replay")
        import uvicorn

        sys.path.insert(0, str(COS_ROOT.parents[3]))
        from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
        from tools.control_plane_preview import create_app, load_local_env
        from beauty_agent.control_plane import ControlPlaneV3
        from beauty_agent.modal_inference import ModalInferenceClient

        load_local_env()
        print(json.dumps(worker.health.remote()))
        hub = ControlPlaneV3(slm_client=ModalInferenceClient(worker=worker))
        uvicorn.run(create_app(hub, catalog=Catalog(DEFAULT_CATALOG_ROOT)),
                    host="127.0.0.1", port=serve_port, access_log=False)
        return
    payloads = json.loads(Path(requests).read_text(encoding="utf-8")) if requests else [{
        "mode": "hold",
        "confirmed_observations": {
            "context.goal": {"variable_id": "context.goal", "state": "known", "value": "review",
                             "source": "synthetic_fixture", "confirmed_by_user": True},
        },
    }]
    result = worker.replay.remote(payloads)
    formatted = json.dumps(result, ensure_ascii=True, indent=2)
    if report:
        Path(report).write_text(formatted + "\n", encoding="utf-8")
    print(formatted)
