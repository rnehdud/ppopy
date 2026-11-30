"""Deploy from the executing teammate's laptop; importing this file never deploys."""

from pathlib import Path

import modal

COS_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "ppopy-rag-slm"
app = modal.App(APP_NAME)
model_volume = modal.Volume.from_name("ppopy-inference-models", create_if_missing=True)
cache_volume = modal.Volume.from_name("ppopy-inference-cache", create_if_missing=True)

# Do not reuse the repository's Windows/CPU torch source in the CUDA image.
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("torch==2.9.1", index_url="https://download.pytorch.org/whl/cu128")
    .pip_install(
        "transformers==4.57.6", "peft==0.17.1", "accelerate==1.11.0",
        "bitsandbytes==0.48.2", "faiss-cpu==1.16.0", "numpy==2.5.5",
        "huggingface-hub==0.36.2", "safetensors==0.8.0", "tokenizers==0.22.2",
        "pydantic==2.14.4", "httpx==0.28.1",
    )
    .env({"HF_HOME": "/cache/huggingface", "TOKENIZERS_PARALLELISM": "false", "PYTHONPATH": "/app"})
    # Explicit code/corpus allowlist: no outputs, credentials, private catalog,
    # datasets, checkpoints or machine-specific absolute paths are uploaded.
    .add_local_dir(COS_ROOT / "beauty_agent", "/app/beauty_agent", ignore=["**/__pycache__/**", "**/*.pyc"])
    .add_local_dir(COS_ROOT / "data/rag/corpus", "/app/data/rag/corpus")
    .add_local_file(COS_ROOT / "data/rag/SOURCES.md", "/app/data/rag/SOURCES.md")
)


@app.cls(
    image=image, gpu="T4", cpu=2, memory=16384,
    volumes={"/models": model_volume, "/cache": cache_volume},
    min_containers=0, max_containers=1, scaledown_window=300, timeout=120, startup_timeout=900,
)
class InferenceWorker:
    @modal.enter()
    def load(self):
        from beauty_agent.inference_worker import InferenceRuntime

        self.runtime = InferenceRuntime.load(Path("/models/solution-adapter"), Path("/app/data/rag/corpus"))
        cache_volume.commit()

    @modal.method()
    def retrieve(self, payload: dict, top_k: int = 5) -> dict:
        return self.runtime.retrieve(payload, top_k=top_k)

    @modal.method()
    def generate(self, payload: dict) -> dict:
        return self.runtime.generate(payload)

    @modal.method()
    def health(self) -> dict:
        return self.runtime.health()
