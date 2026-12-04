"""CPU-only Modal setup verification. No GPU function, training or endpoint."""
import json
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / 'config.json').read_text())
app = modal.App('ppopy-qwen35-preflight', include_source=False)
image = (
    modal.Image.debian_slim(python_version='3.11')
    .pip_install_from_requirements(str(HERE / 'requirements-gpu.lock'))
    .env({'HF_HOME': '/cache/huggingface', 'HF_HUB_DISABLE_TELEMETRY': '1',
          'TOKENIZERS_PARALLELISM': 'false', 'DO_NOT_TRACK': '1'})
    .add_local_python_source('tools.modal_slm', copy=True)
    .add_local_file(HERE / 'config.json', '/root/tools/modal_slm/config.json', copy=True)
    .add_local_file(HERE / 'requirements-gpu.lock', '/root/tools/modal_slm/requirements-gpu.lock', copy=True)
)
cache = modal.Volume.from_name(CONFIG['model_cache_volume'], create_if_missing=True)
checkpoints = modal.Volume.from_name(CONFIG['checkpoint_volume'], create_if_missing=True)


@app.function(image=image, cpu=1, memory=4096, timeout=300, retries=0,
              max_containers=1, volumes={'/cache': cache, '/checkpoints': checkpoints})
def check():
    import importlib.metadata
    import torch
    from transformers import AutoConfig, AutoTokenizer, Qwen3_5ForCausalLM
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from huggingface_hub import snapshot_download
    assert CONFIG['training_enabled'] is False
    # Public metadata only: no model weights, no user records or dataset upload.
    path = snapshot_download(CONFIG['model_id'], revision=CONFIG['model_revision'],
           allow_patterns=['config.json', 'generation_config.json', 'tokenizer*',
                           'chat_template*', 'special_tokens_map.json'])
    model_config = AutoConfig.from_pretrained(path, trust_remote_code=False)
    tokenizer = AutoTokenizer.from_pretrained(path, trust_remote_code=False)
    assert model_config.model_type == 'qwen3_5'
    assert model_config.text_config.hidden_size == 4096
    assert not torch.cuda.is_available(), 'CPU preflight unexpectedly received GPU'
    result = {'packages': {p: importlib.metadata.version(p) for p in
                          ['torch', 'transformers', 'peft', 'accelerate', 'bitsandbytes']},
              'model_id': CONFIG['model_id'], 'revision': CONFIG['model_revision'],
              'model_type': model_config.model_type, 'vocabulary': tokenizer.vocab_size,
              'cuda_available': False, 'cuda_build': torch.version.cuda,
              'weights_loaded': False, 'training_steps': 0,
              'checkpoints_writable': Path('/checkpoints').is_dir(),
              'gpu_compatibility_tested': False, 'fast_kernels_tested': False}
    # A tiny metadata marker verifies persistence, not a trained checkpoint.
    Path('/checkpoints/preflight.json').write_text(json.dumps(result, indent=2) + '\n')
    checkpoints.commit()
    cache.commit()
    return result


@app.local_entrypoint()
def main():
    result = check.remote()
    out = Path('build/slm-modal-setup-20261202/remote-preflight.json')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
