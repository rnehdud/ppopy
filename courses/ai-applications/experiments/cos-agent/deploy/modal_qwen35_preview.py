"""Run Qwen3.5-9B (Base + optional QLoRA Solution Adapter) on one Modal A100-40GB."""

import contextlib
import json
import os
from pathlib import Path
import sys
from time import perf_counter

import modal

COS_ROOT = Path(__file__).resolve().parents[1]
MODEL = "Qwen/Qwen3.5-9B"
REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"
DEFAULT_ADAPTER_REPO = "ling123/ppopy-qwen35-9b-qlora-runs"
DEFAULT_ADAPTER_SUBFOLDER = "qwen35-9b-v4-subset5000/epoch1_adapter"

app = modal.App("ppopy-qwen35-preview")
hf_cache = modal.Volume.from_name("ppopy-hf-cache", create_if_missing=True)
qlora_outputs = modal.Volume.from_name("ppopy-qlora-outputs", create_if_missing=True)

# PPO-51 serving path. The legacy RPC worker below remains available explicitly;
# OpenAI HTTP clients use this BF16 merged checkpoint, not that worker's base mode.
VLLM_SERVED_MODEL = 'ppopy-qwen35-9b-epoch1-checkpoint-280'
VLLM_SCALEDOWN_SECONDS = 900
vllm_image = (
    modal.Image.from_registry('nvidia/cuda:12.8.1-devel-ubuntu24.04', add_python='3.12')
    .entrypoint([])
    .pip_install('vllm==0.18.0', 'flashinfer-cubin==0.6.6', 'peft==0.22.0')
    .env({'HF_HOME':'/hf-cache','TOKENIZERS_PARALLELISM':'false'})
)


def vllm_command(model_dir: str, api_key: str) -> list[str]:
    if not api_key:
        raise ValueError('PPOPY_VLLM_API_KEY must be configured in the Modal secret')
    return ['vllm','serve',model_dir,'--served-model-name',VLLM_SERVED_MODEL,
            '--host','0.0.0.0','--port','8000','--dtype','bfloat16','--max-model-len','8192',
            '--gpu-memory-utilization','0.85','--generation-config','vllm',
            '--override-generation-config',json.dumps({'temperature':0.0}),
            '--default-chat-template-kwargs',json.dumps({'enable_thinking':False}),
            '--api-key',api_key]


def merge_epoch1_checkpoint() -> str:
    """CPU merge with content-addressed cache. Missing adapter is fatal, never Base fallback."""
    from hashlib import sha256

    # PPO-51 already produced this BF16 export. Check the complete export before
    # falling back to an explicit checkpoint merge; do not silently serve Epoch 2.
    exported = Path('/qlora-outputs/qwen35-9b-v4-subset5000/epoch1_merged_bf16')
    if exported.is_dir():
        cfg=json.loads((exported/'config.json').read_text())
        summary=json.loads((exported.parent/'training_summary.json').read_text())
        if (cfg.get('model_type') != 'qwen3_5' or cfg.get('dtype') != 'bfloat16'
                or summary.get('base_model') != MODEL or summary.get('model_revision') != REVISION):
            raise ValueError('Epoch 1 export model/dtype/base revision mismatch')
        index=json.loads((exported/'model.safetensors.index.json').read_text())
        for shard in set(index['weight_map'].values()):
            if Path(shard).name != shard or not (exported/shard).is_file():
                raise ValueError('Incomplete merged epoch1 export')
        if not (exported/'tokenizer.json').is_file() or not (exported/'chat_template.jinja').is_file():
            raise ValueError('Merged export tokenizer/chat template missing')
        return str(exported)
    import torch
    from peft import PeftModel
    from transformers import AutoModelForImageTextToText, AutoTokenizer

    adapter = Path(os.environ.get('PPOPY_QWEN35_EPOCH1_CHECKPOINT',
        '/qlora-outputs/qwen35-9b-v4-subset5000/checkpoints/checkpoint-280'))
    if adapter.name != 'checkpoint-280' or not (adapter/'adapter_model.safetensors').is_file():
        raise ValueError('Expected Epoch 1 checkpoint-280 adapter, not an arbitrary checkpoint')
    config=json.loads((adapter/'adapter_config.json').read_text())
    if config.get('base_model_name_or_path') != MODEL:
        raise ValueError('Adapter base model mismatch')
    digest=sha256()
    for path in (adapter/'adapter_config.json',adapter/'adapter_model.safetensors'):
        with path.open('rb') as handle:
            for block in iter(lambda:handle.read(1024*1024),b''):digest.update(block)
    identity={'base':MODEL,'revision':REVISION,'checkpoint':'checkpoint-280',
              'adapter_sha256':digest.hexdigest(),'dtype':'bfloat16'}
    target=Path('/hf-cache/ppopy-merged')/sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    receipt=target/'ppopy_merge_receipt.json'
    if receipt.is_file() and json.loads(receipt.read_text()) == identity:
        return str(target)
    base=AutoModelForImageTextToText.from_pretrained(MODEL,revision=REVISION,
        dtype=torch.bfloat16,device_map={'':'cpu'})
    merged=PeftModel.from_pretrained(base,str(adapter)).merge_and_unload(safe_merge=True)
    target.mkdir(parents=True,exist_ok=True)
    merged.save_pretrained(target,safe_serialization=True)
    AutoTokenizer.from_pretrained(MODEL,revision=REVISION).save_pretrained(target)
    receipt.write_text(json.dumps(identity,sort_keys=True),encoding='utf-8')
    hf_cache.commit()
    return str(target)


@app.function(image=vllm_image,gpu='L40S',cpu=8,memory=65536,timeout=1200,
              startup_timeout=1200,scaledown_window=VLLM_SCALEDOWN_SECONDS,
              min_containers=0,max_containers=1,
              secrets=[modal.Secret.from_name('ppopy-vllm-api')],
              volumes={'/hf-cache':hf_cache,'/qlora-outputs':qlora_outputs})
@modal.web_server(8000,startup_timeout=1100)
def serve_vllm():
    import subprocess
    # Key validation precedes expensive loading and is never printed.
    api_key=os.environ.get('PPOPY_VLLM_API_KEY','').strip()
    if not api_key:raise ValueError('Missing PPOPY_VLLM_API_KEY')
    model_dir=merge_epoch1_checkpoint()
    subprocess.Popen(vllm_command(model_dir,api_key))

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("torch==2.9.1", index_url="https://download.pytorch.org/whl/cu128")
    .pip_install(
        "transformers==5.17.0",
        "peft==0.22.0",
        "accelerate==1.16.0",
        "bitsandbytes==0.50.2",
        "flash-linear-attention==0.6.0",
        "triton==3.7.1",
        "pydantic==2.12.5",
    )
    .env({"PYTHONPATH": "/app", "TOKENIZERS_PARALLELISM": "false", "HF_HOME": "/hf-cache"})
    .add_local_dir(COS_ROOT / "beauty_agent", "/app/beauty_agent", ignore=["**/__pycache__/**", "**/*.pyc"])
)


def _resolve_adapter_source() -> tuple[str | None, str | None]:
    local_dir = os.environ.get("PPOPY_QWEN35_ADAPTER_DIR", "").strip()
    if local_dir and Path(local_dir).exists():
        return local_dir, None
    volume_dir = Path("/qlora-outputs/qwen35-9b-v4-subset5000/epoch1_adapter")
    if volume_dir.exists():
        return str(volume_dir), None
    repo = os.environ.get("PPOPY_QWEN35_ADAPTER_REPO", DEFAULT_ADAPTER_REPO).strip()
    subfolder = os.environ.get("PPOPY_QWEN35_ADAPTER_SUBFOLDER", DEFAULT_ADAPTER_SUBFOLDER).strip()
    if repo:
        return repo, subfolder or None
    return None, None


def _build_prompt_messages(payload: dict, *, daily_mode: bool):
    from beauty_agent.slm.prompt_builder import build_messages
    from beauty_agent.v3_contracts import SLMRequest

    if "user_context" in payload:
        try:
            from beauty_agent.slm.context_contract import ContextSLMRequest
            from beauty_agent.slm.user_context_messages import build_user_context_messages

            request = ContextSLMRequest.model_validate(payload)
            messages = build_user_context_messages(request)
        except ImportError:
            # Fallback if ContextSLMRequest is not yet merged in this branch; strip preview-only keys only when absent.
            request = SLMRequest.model_validate({k: v for k, v in payload.items() if k not in {"user_context", "kb_card_context", "context_contract_version"}})
            messages = build_messages(request)
    else:
        request = SLMRequest.model_validate(payload)
        messages = build_messages(request)

    if request.mode not in {"hold", "solution"}:
        raise ValueError("Only routine solution and hold requests are supported")

    if daily_mode and request.mode == "solution":
        messages[0]["content"] += (
            " 오늘의 날씨(기온·습도·UV), 추정 활동 힌트, 확인된 기존 루틴과 참고 문헌(rag_chunks)을"
            " 바탕으로 3~4문장의 자연스러운 한국어 아침 참고 안내를 작성하세요."
            " 입력 JSON의 메타 문구를 그대로 복사하지 마세요."
            " routine.prior_solution_guidance가 있으면 그 기준 루틴 안내의 핵심 방향을 유지하고"
            " 제품 교체·루틴 변경 없이 오늘의 날씨·일정 힌트와 결합해 실행 참고 안내로 재가공하세요."
        )
    return request, messages


@app.cls(
    image=image,
    gpu="A100-40GB",
    cpu=4,
    memory=32768,
    timeout=120,
    startup_timeout=900,
    scaledown_window=600,
    min_containers=0,
    max_containers=1,
    volumes={"/hf-cache": hf_cache, "/qlora-outputs": qlora_outputs},
)
class InferenceWorker:
    @modal.enter()
    def load(self):
        import peft
        import torch
        import transformers
        from peft import PeftModel
        from transformers import AutoModelForImageTextToText, AutoTokenizer

        started = perf_counter()
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
        base_model = AutoModelForImageTextToText.from_pretrained(
            MODEL, revision=REVISION, dtype=torch.bfloat16, device_map={"": 0},
            attn_implementation="sdpa",
        ).eval()

        self.adapter_loaded = False
        self.adapter_source = None
        adapter_repo, adapter_subfolder = _resolve_adapter_source()
        if adapter_repo is not None:
            try:
                kwargs = {"adapter_name": "solution"}
                if adapter_subfolder:
                    kwargs["subfolder"] = adapter_subfolder
                token = os.environ.get("HF_TOKEN", "").strip() or None
                if token:
                    kwargs["token"] = token
                self.model = PeftModel.from_pretrained(base_model, adapter_repo, **kwargs).eval()
                self.adapter_loaded = True
                self.adapter_source = f"{adapter_repo}/{adapter_subfolder}" if adapter_subfolder else adapter_repo
            except Exception as exc:
                self.model = base_model
                self.adapter_source = f"base_fallback:{type(exc).__name__}"
        else:
            self.model = base_model

        hf_cache.commit()
        self.metadata = {
            "model": MODEL,
            "revision": REVISION,
            "adapter_loaded": self.adapter_loaded,
            "adapter_source": self.adapter_source,
            "transformers_version": transformers.__version__,
            "peft_version": peft.__version__,
            "gpu": torch.cuda.get_device_name(0),
            "gpu_memory_bytes": torch.cuda.get_device_properties(0).total_memory,
            "load_seconds": round(perf_counter() - started, 3),
        }

    def _infer(self, payload: dict, *, use_adapter: bool, daily_mode: bool):
        import torch

        from beauty_agent.slm._citations import extract_citations
        from beauty_agent.slm.rule_fallback import RuleBaselineFallback
        from beauty_agent.v3_contracts import SLMResponse

        request, messages = _build_prompt_messages(payload, daily_mode=daily_mode)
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

        adapter_ctx = (
            self.model.disable_adapter()
            if (self.adapter_loaded and not use_adapter)
            else contextlib.nullcontext()
        )
        started = perf_counter()
        with adapter_ctx, torch.inference_mode():
            output = self.model.generate(
                **inputs, do_sample=False, max_new_tokens=max_new_tokens,
                max_time=time_limit,
                eos_token_id=tokenizer.eos_token_id, pad_token_id=tokenizer.eos_token_id,
            )
        tail = output[0, prompt_tokens:]
        generation_seconds = round(perf_counter() - started, 3)
        content = tokenizer.decode(tail, skip_special_tokens=True).strip()
        finished = bool(len(tail)) and int(tail[-1]) == tokenizer.eos_token_id
        model_label = f"{MODEL}+qlora" if (self.adapter_loaded and use_adapter) else MODEL
        if finished and content and len(content.encode("utf-8")) <= request.max_response_bytes:
            response = SLMResponse(
                mode=request.mode, model=model_label, content=content,
                cited_evidence_refs=extract_citations(content),
            )
        else:
            reason = "timeout" if not finished and generation_seconds >= time_limit else "invalid_response"
            response = RuleBaselineFallback().build(request, reason=reason)
        return request, response, {
            "prompt_tokens": prompt_tokens, "generated_tokens": len(tail), "reached_eos": finished,
            "generation_seconds": generation_seconds, "adapter_used": bool(self.adapter_loaded and use_adapter),
        }

    @modal.method()
    def generate(self, payload: dict) -> dict:
        is_daily = any(
            k.startswith("weather.") or k.startswith("schedule.") or k == "context.daily_purpose"
            for k in (payload.get("confirmed_observations") or {})
        )
        _, response, _ = self._infer(payload, use_adapter=not is_daily, daily_mode=is_daily)
        return response.model_dump(mode="json")

    @modal.method()
    def generate_solution(self, payload: dict) -> dict:
        _, response, _ = self._infer(payload, use_adapter=True, daily_mode=False)
        return response.model_dump(mode="json")

    @modal.method()
    def generate_daily(self, payload: dict) -> dict:
        _, response, _ = self._infer(payload, use_adapter=False, daily_mode=True)
        return response.model_dump(mode="json")

    @modal.method()
    def replay(self, payloads: list[dict], use_adapter: bool = False) -> dict:
        from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail

        if not 1 <= len(payloads) <= 8:
            raise ValueError("Provide 1–8 synthetic requests")
        guardrail = HardSafetyGuardrail()
        results = []
        for payload in payloads:
            request, response, metrics = self._infer(payload, use_adapter=use_adapter, daily_mode=not use_adapter)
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


class _SplitWorkerProxy:
    """Route Stage 1 to generate_solution (QLoRA) and Stage 2 to generate_daily (Base)."""

    def __init__(self, worker, method_name: str):
        self._worker = worker
        self.generate = getattr(worker, method_name)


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
        hub = ControlPlaneV3(
            slm_client=ModalInferenceClient(worker=_SplitWorkerProxy(worker, "generate_solution")),
            daily_slm_client=ModalInferenceClient(worker=_SplitWorkerProxy(worker, "generate_daily")),
        )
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
