"""Short, bounded GPU eligibility and CUDA check before model training."""
import json
from pathlib import Path

import modal

from .preflight import image

app = modal.App('ppopy-qwen35-gpu-probe', include_source=False)


@app.function(image=image, gpu='L40S', cpu=(1, 2), memory=(4096, 8192),
              timeout=60, startup_timeout=120, retries=0, max_containers=1,
              scaledown_window=2)
def probe():
    import torch
    assert torch.cuda.is_available()
    x = torch.ones(64, device='cuda', dtype=torch.bfloat16)
    return {'gpu': torch.cuda.get_device_name(), 'cuda': torch.version.cuda,
            'memory_bytes': torch.cuda.get_device_properties(0).total_memory,
            'bf16_sum': x.sum().item(), 'training_steps': 0}


@app.local_entrypoint()
def main():
    result = probe.remote()
    target = Path('docs/launch_evidence/ledger/P3-A05-slm-training-20261202/gpu-probe.json')
    target.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))
