"""Cache the pinned original model on CPU for the bounded QLoRA experiment."""
import json
from pathlib import Path
import time

import modal

from .preflight import image as base_image, CONFIG

app = modal.App('ppopy-qwen35-model-cache', include_source=False)
image = base_image.pip_install('flash-linear-attention==0.6.0')
cache = modal.Volume.from_name(CONFIG['model_cache_volume'])


@app.function(image=image, cpu=(1, 2), memory=(8192, 16384),
              timeout=900, startup_timeout=180, retries=0, max_containers=1,
              scaledown_window=2, volumes={'/cache': cache})
def prepare():
    import importlib.metadata
    from huggingface_hub import snapshot_download
    started = time.monotonic()
    path = Path(snapshot_download(CONFIG['model_id'], revision=CONFIG['model_revision'],
                                 allow_patterns=['*.json', '*.safetensors', '*.jinja', '*.txt']))
    result = {'model_id': CONFIG['model_id'], 'revision': CONFIG['model_revision'],
              'path': str(path), 'files': {p.name: p.stat().st_size for p in path.iterdir()},
              'packages': {p: importlib.metadata.version(p) for p in
                           ['torch', 'transformers', 'peft', 'flash-linear-attention', 'fla-core', 'einops']},
              'seconds': time.monotonic() - started, 'gpu': False, 'training_steps': 0}
    cache.commit()
    return result


@app.local_entrypoint()
def main():
    result = prepare.remote()
    target = Path('docs/launch_evidence/ledger/P3-A05-slm-training-20261202/model-cache.json')
    target.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))
