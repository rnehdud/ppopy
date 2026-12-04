"""Cache pinned public judge weights on CPU without starting a GPU."""
import json
from pathlib import Path
import time
import modal
from .preflight import image as base_image, cache

HERE=Path(__file__).resolve().parent
CONFIG=json.loads((HERE/'judge_config.json').read_text())
image=base_image.add_local_file(HERE/'judge_config.json','/root/tools/modal_slm/judge_config.json',copy=True)
app=modal.App('ppopy-slm-judge-cache',include_source=False)

@app.function(image=image,cpu=(1,2),memory=(8192,16384),timeout=900,startup_timeout=180,
              max_containers=1,retries=0,scaledown_window=2,volumes={'/cache':cache})
def prepare():
    from huggingface_hub import snapshot_download
    start=time.monotonic()
    folder=Path(snapshot_download(CONFIG['model_id'],revision=CONFIG['model_revision'],
                     allow_patterns=['*.json','*.safetensors','*.jinja','*.txt'],ignore_patterns=['original/*']))
    cache.commit()
    return dict(model=CONFIG['model_id'],revision=CONFIG['model_revision'],
                seconds=time.monotonic()-start,bytes=sum(f.stat().st_size for f in folder.iterdir() if f.is_file()))

@app.local_entrypoint()
def main(output_path:str='docs/launch_evidence/ledger/P3-A05-modal-judge-20261203/cache.json'):
    result=prepare.remote()
    p=Path(output_path);p.parent.mkdir(parents=True,exist_ok=True)
    assert not p.exists(),'Preserve previous cache evidence'
    p.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
