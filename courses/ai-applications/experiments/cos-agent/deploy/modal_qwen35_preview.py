"""Explicit Base or merged Epoch 1 HTTP serving; legacy split RPC is opt-in."""

import contextlib
import json
import os
import math
from pathlib import Path
import sys
from time import perf_counter

import modal

COS_ROOT = Path(__file__).resolve().parents[1]
MODEL = "Qwen/Qwen3.5-9B"
REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"
DEFAULT_ADAPTER_REPO = "ling123/ppopy-qwen35-9b-qlora-runs"
DEFAULT_ADAPTER_SUBFOLDER = "qwen35-9b-v4-subset5000/epoch1_adapter"

hf_cache = modal.Volume.from_name("ppopy-hf-cache", create_if_missing=True)
qlora_outputs = modal.Volume.from_name("ppopy-qlora-outputs", create_if_missing=True)
compile_cache = modal.Volume.from_name('ppopy-qwen35-vllm-compile-cache', create_if_missing=True)
def parse_lora_scale(raw):
    scale = float(raw)
    if not math.isfinite(scale) or not 0 < scale <= 1:
        raise ValueError('PPOPY_QWEN35_LORA_SCALE must satisfy 0 < scale <= 1')
    return scale


LORA_SCALE = parse_lora_scale(os.environ.get('PPOPY_QWEN35_LORA_SCALE', '0.6'))
SERVING_VARIANT = os.environ.get('PPOPY_QWEN35_SERVING_VARIANT', 'epoch1')
if SERVING_VARIANT not in {'base','epoch1'}:
    raise ValueError('Use base or epoch1; dynamic GDN LoRA is not validated in vLLM 0.18')
APP_NAME = 'ppopy-qwen35-preview-' + SERVING_VARIANT
app = modal.App(APP_NAME)
MIN_CONTAINERS = int(os.environ.get('PPOPY_VLLM_MIN_CONTAINERS','0'))
if MIN_CONTAINERS not in {0,1}:
    raise ValueError('PPOPY_VLLM_MIN_CONTAINERS must be 0 or 1')
MAX_MODEL_LEN = int(os.environ.get('PPOPY_VLLM_MAX_MODEL_LEN','16384'))
if MAX_MODEL_LEN < 16384:
    raise ValueError('PPOPY_VLLM_MAX_MODEL_LEN must accommodate the full 16K demo context')
VLLM_SECRET_NAME = os.environ.get('PPOPY_VLLM_SECRET_NAME','ppopy-vllm-api')
GPU_TYPE = os.environ.get('PPOPY_VLLM_GPU','L40S')
if GPU_TYPE not in {'L40S','A100-40GB'}:
    raise ValueError('PPOPY_VLLM_GPU must be L40S or A100-40GB')
CACHE_NAMESPACE = '/compile-cache/'+GPU_TYPE.lower()+'-cu128-vllm018-torch210'

# PPO-51 serving path. The legacy RPC worker below remains available explicitly;
# OpenAI HTTP clients use this BF16 merged checkpoint, not that worker's base mode.
EPOCH1_MODEL_NAME = 'ppopy-qwen35-9b-epoch1-checkpoint-280'
EPOCH1_HF_REVISION = '98358c1f73273e1b8622625e9e81c934bc286c59'
EPOCH1_ADAPTER_SHA256 = '7fd96c97877cc5698507b9cca45af35dc961101b620d5f022719204405d366ab'
VLLM_SERVED_MODEL = ('ppopy-qwen35-9b-base' if SERVING_VARIANT == 'base'
                     else 'ppopy-qwen35-9b-epoch1-checkpoint-280')
VLLM_SCALEDOWN_SECONDS = int(os.environ.get('PPOPY_VLLM_SCALEDOWN_SECONDS', '60'))
if not 60 <= VLLM_SCALEDOWN_SECONDS <= 900:
    raise ValueError('PPOPY_VLLM_SCALEDOWN_SECONDS must be between 60 and 900')
vllm_image = (
    modal.Image.from_registry('nvidia/cuda:12.8.1-devel-ubuntu24.04', add_python='3.12')
    .entrypoint([])
    .pip_install('vllm==0.18.0', 'flashinfer-cubin==0.6.6', 'peft==0.22.0',
                 'torch==2.10.0', 'transformers==4.57.6')
    .env({'HF_HOME':'/hf-cache','TOKENIZERS_PARALLELISM':'false',
          'PPOPY_QWEN35_SERVING_VARIANT':SERVING_VARIANT,
          'PPOPY_QWEN35_LORA_SCALE':str(LORA_SCALE),
          'PPOPY_VLLM_GPU':GPU_TYPE,
          'PPOPY_VLLM_MAX_MODEL_LEN':str(MAX_MODEL_LEN),
          'TRITON_CACHE_DIR':CACHE_NAMESPACE+'/triton',
          'VLLM_CACHE_ROOT':CACHE_NAMESPACE+'/vllm',
          'TORCHINDUCTOR_CACHE_DIR':CACHE_NAMESPACE+'/inductor'})
)


def vllm_command(model_dir: str, api_key: str) -> list[str]:
    if not api_key:
        raise ValueError('PPOPY_VLLM_API_KEY must be configured in the Modal secret')
    command = ['vllm','serve',model_dir,'--served-model-name',VLLM_SERVED_MODEL,
            '--host','0.0.0.0','--port','8000','--dtype','bfloat16','--max-model-len',str(MAX_MODEL_LEN),
            '--gpu-memory-utilization','0.85','--generation-config','vllm',
            '--override-generation-config',json.dumps({'temperature':0.0}),
            '--default-chat-template-kwargs',json.dumps({'enable_thinking':False}),
            '--api-key',api_key]
    return command


def merge_epoch1_checkpoint() -> str:
    """CPU merge with content-addressed cache. Missing adapter is fatal, never Base fallback."""
    from hashlib import sha256

    prepared=Path('/hf-cache/ppopy-epoch1-bf16' if LORA_SCALE == 1.0 else
                  f'/hf-cache/ppopy-epoch1-bf16-scale-{LORA_SCALE}')
    receipt=prepared/'ppopy_merge_receipt.json'
    if receipt.is_file():
        identity=json.loads(receipt.read_text())
        # Legacy receipts without a scale describe only the original 1.0 export.
        identity.setdefault('lora_scale', 1.0)
        if identity != {'base':MODEL,'revision':REVISION,'checkpoint':'checkpoint-280',
                        'lora_scale':LORA_SCALE,
                        'adapter_sha256':EPOCH1_ADAPTER_SHA256,'dtype':'bfloat16'}:
            raise ValueError('Prepared Epoch 1 export identity mismatch')
        config=json.loads((prepared/'config.json').read_text())
        if (config.get('model_type') != 'qwen3_5' or
                config.get('dtype',config.get('torch_dtype')) != 'bfloat16'):
            raise ValueError('Prepared Epoch 1 export dtype/model mismatch')
        index_path=prepared/'model.safetensors.index.json'
        shards=(set(json.loads(index_path.read_text())['weight_map'].values())
                if index_path.is_file() else {'model.safetensors'})
        if any(Path(name).name != name or not (prepared/name).is_file() for name in shards):
            raise ValueError('Prepared Epoch 1 export incomplete')
        if not (prepared/'tokenizer.json').is_file() or not (prepared/'chat_template.jinja').is_file():
            raise ValueError('Prepared Epoch 1 tokenizer/chat template missing')
        return str(prepared)

    # PPO-51 already produced this BF16 export. Check the complete export before
    # falling back to an explicit checkpoint merge; do not silently serve Epoch 2.
    exported = (Path('/qlora-outputs/qwen35-9b-v4-subset5000/epoch1_merged_bf16')
                if LORA_SCALE == 1.0 else None)
    if LORA_SCALE == 1.0 and exported.is_dir():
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
              'adapter_sha256':digest.hexdigest(),'dtype':'bfloat16','lora_scale':LORA_SCALE}
    target=Path('/hf-cache/ppopy-merged')/sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    receipt=target/'ppopy_merge_receipt.json'
    if receipt.is_file() and json.loads(receipt.read_text()) == identity:
        return str(target)
    base=AutoModelForImageTextToText.from_pretrained(MODEL,revision=REVISION,
        dtype=torch.bfloat16,device_map={'':'cpu'})
    peft_model=PeftModel.from_pretrained(base,str(adapter))
    for module in peft_model.modules():
        for name in (module.scaling if isinstance(getattr(module, 'scaling', None), dict) else {}):
            module.scaling[name] *= LORA_SCALE
    merged=peft_model.merge_and_unload(safe_merge=True)
    target.mkdir(parents=True,exist_ok=True)
    merged.save_pretrained(target,safe_serialization=True)
    AutoTokenizer.from_pretrained(MODEL,revision=REVISION).save_pretrained(target)
    receipt.write_text(json.dumps(identity,sort_keys=True),encoding='utf-8')
    hf_cache.commit()
    return str(target)


def resolve_http_model() -> str:
    if SERVING_VARIANT == 'epoch1':
        return merge_epoch1_checkpoint()
    from huggingface_hub import snapshot_download
    snapshot = Path(snapshot_download(MODEL, revision=REVISION, allow_patterns=[
        '*.json','*.safetensors','*.jinja','*.model','tokenizer.*','vocab.*','merges.txt']))
    if snapshot.name != REVISION or (snapshot/'adapter_config.json').exists():
        raise ValueError('Expected pinned original Qwen snapshot without an adapter')
    hf_cache.commit()
    return str(snapshot)


def resolve_epoch1_lora() -> str:
    from hashlib import sha256
    from huggingface_hub import snapshot_download
    snapshot=Path(snapshot_download(DEFAULT_ADAPTER_REPO,revision=EPOCH1_HF_REVISION,
        allow_patterns=[DEFAULT_ADAPTER_SUBFOLDER+'/adapter_config.json',
                        DEFAULT_ADAPTER_SUBFOLDER+'/adapter_model.safetensors']))
    adapter=snapshot/DEFAULT_ADAPTER_SUBFOLDER
    config=json.loads((adapter/'adapter_config.json').read_text())
    if (config.get('base_model_name_or_path') != MODEL or config.get('r') != 16
            or config.get('lora_alpha') != 32 or config.get('peft_type') != 'LORA'):
        raise ValueError('Unexpected Epoch 1 LoRA configuration')
    digest=sha256()
    with (adapter/'adapter_model.safetensors').open('rb') as handle:
        for block in iter(lambda:handle.read(1024*1024),b''):digest.update(block)
    if digest.hexdigest() != EPOCH1_ADAPTER_SHA256:
        raise ValueError('Epoch 1 checkpoint-280 weight checksum mismatch')
    hf_cache.commit()
    print(json.dumps({'epoch1_adapter_sha256':digest.hexdigest(),
                      'adapter_revision':EPOCH1_HF_REVISION}),flush=True)
    return str(adapter)


def persist_compile_cache(process):
    """Commit after readiness and later JITs, not prematurely when Popen returns."""
    import time
    from urllib.request import urlopen
    while process.poll() is None:
        try:
            with urlopen('http://127.0.0.1:8000/health',timeout=2) as response:
                ready = response.status == 200
        except Exception:
            ready = False
        if ready:
            try:
                compile_cache.commit()
                print('Persistent Triton/vLLM compile cache committed',flush=True)
            except Exception as error:
                print('Compile cache commit failed:',type(error).__name__,flush=True)
            time.sleep(60)
        else:
            time.sleep(2)


@app.function(image=vllm_image,gpu=GPU_TYPE,cpu=8,memory=65536,timeout=1200,
              startup_timeout=1200,scaledown_window=VLLM_SCALEDOWN_SECONDS,
              min_containers=MIN_CONTAINERS,max_containers=1,
              secrets=[modal.Secret.from_name(VLLM_SECRET_NAME)],
              volumes={'/hf-cache':hf_cache,'/qlora-outputs':qlora_outputs,
                       '/compile-cache':compile_cache})
@modal.web_server(8000,startup_timeout=1100)
def serve_vllm():
    import subprocess
    import threading
    # Key validation precedes expensive loading and is never printed.
    api_key=os.environ.get('PPOPY_VLLM_API_KEY','').strip()
    if not api_key:raise ValueError('Missing PPOPY_VLLM_API_KEY')
    model_dir=resolve_http_model()
    print(json.dumps({'model':MODEL,'revision':REVISION,'variant':SERVING_VARIANT,
                      'served_model':VLLM_SERVED_MODEL,
                      'adapter_configured':SERVING_VARIANT=='epoch1','gpu':GPU_TYPE,
                      'lora_scale':LORA_SCALE}),flush=True)
    print(subprocess.check_output(['nvidia-smi','--query-gpu=name,memory.total',
          '--format=csv,noheader'],text=True).strip(),flush=True)
    process=subprocess.Popen(vllm_command(model_dir,api_key))
    threading.Thread(target=persist_compile_cache,args=(process,),daemon=True).start()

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


@app.function(image=image,cpu=8,memory=65536,timeout=1800,
              volumes={'/hf-cache':hf_cache})
def prepare_epoch1_export():
    """CPU weight merge only; no training/inference and no extra GPU."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForImageTextToText,AutoTokenizer
    from huggingface_hub import snapshot_download
    import shutil
    target=Path('/hf-cache/ppopy-epoch1-bf16' if LORA_SCALE == 1.0 else
                f'/hf-cache/ppopy-epoch1-bf16-scale-{LORA_SCALE}')
    processor=Path(snapshot_download(MODEL,revision=REVISION,allow_patterns=[
        '*processor*.json']))
    def copy_processor_assets():
        target.mkdir(parents=True,exist_ok=True)
        for source in processor.glob('*processor*.json'):
            shutil.copyfile(source,target/source.name)
        if not (target/'preprocessor_config.json').is_file():
            raise ValueError('Pinned Qwen image processor configuration missing')
    identity={'base':MODEL,'revision':REVISION,'checkpoint':'checkpoint-280',
              'adapter_sha256':EPOCH1_ADAPTER_SHA256,'dtype':'bfloat16','lora_scale':LORA_SCALE}
    receipt=target/'ppopy_merge_receipt.json'
    if receipt.is_file() and json.loads(receipt.read_text()) == identity:
        copy_processor_assets()
        hf_cache.commit()
        print('Verified Epoch 1 BF16 export already cached',flush=True)
        return identity
    adapter=resolve_epoch1_lora()
    torch.set_num_threads(8)
    print('Loading pinned base for CPU BF16 merge (no GPU)',flush=True)
    base=AutoModelForImageTextToText.from_pretrained(MODEL,revision=REVISION,
        dtype=torch.bfloat16,device_map={'':'cpu'},attn_implementation='sdpa')
    peft_model=PeftModel.from_pretrained(base,adapter)
    for module in peft_model.modules():
        for name in (module.scaling if isinstance(getattr(module, 'scaling', None), dict) else {}):
            module.scaling[name] *= LORA_SCALE
    merged=peft_model.merge_and_unload(safe_merge=True)
    target.mkdir(parents=True,exist_ok=True)
    merged.save_pretrained(target,safe_serialization=True)
    AutoTokenizer.from_pretrained(MODEL,revision=REVISION).save_pretrained(target)
    copy_processor_assets()
    receipt.write_text(json.dumps(identity,sort_keys=True),encoding='utf-8')
    hf_cache.commit()
    print('Epoch 1 checksum-verified BF16 export committed',flush=True)
    return identity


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

    # PR #51 owns this contract. Never silently drop history or accept legacy KB fields.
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
