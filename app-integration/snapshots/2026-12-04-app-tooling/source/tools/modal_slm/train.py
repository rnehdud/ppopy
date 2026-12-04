"""One bounded, completion-only QLoRA epoch on reviewed synthetic examples."""
from hashlib import sha256
import json
from pathlib import Path
import time

import modal

from .model_cache import image, cache
from .preflight import CONFIG, checkpoints

app = modal.App('ppopy-qwen35-sft256', include_source=False)


@app.function(image=image, gpu='L40S', cpu=(2, 2), memory=(32768, 65536),
              timeout=6000, startup_timeout=180, retries=0, max_containers=1,
              scaledown_window=2, volumes={'/cache': cache, '/checkpoints': checkpoints})
def train(dataset_text, dataset_sha256):
    import math
    import random
    import torch
    from transformers import AutoTokenizer, Qwen3_5ForCausalLM, BitsAndBytesConfig
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from .prepare import encode_sft_example

    assert CONFIG['training_enabled'] and CONFIG['dataset_reviewed']
    assert sha256(dataset_text.encode()).hexdigest() == dataset_sha256 == CONFIG['dataset_sha256']
    rows = [json.loads(line) for line in dataset_text.splitlines()]
    assert len(rows) == 256 and all(r['split'] == 'train' and r['target_reviewed'] for r in rows)
    destination = Path('/checkpoints/sft256-20261202')
    assert not destination.exists(), 'Preserve the previous run; do not overwrite checkpoints'
    destination.mkdir()
    started = time.monotonic()
    torch.manual_seed(42)
    random.seed(42)
    tokenizer = AutoTokenizer.from_pretrained(CONFIG['model_id'], revision=CONFIG['model_revision'], local_files_only=True)
    encoded = [encode_sft_example(r['messages'], tokenizer, CONFIG['max_sequence_length']) for r in rows]
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
                              bnb_4bit_compute_dtype=torch.bfloat16)
    model = Qwen3_5ForCausalLM.from_pretrained(CONFIG['model_id'], revision=CONFIG['model_revision'],
             dtype=torch.bfloat16, quantization_config=quant, device_map={'': 0},
             local_files_only=True, attn_implementation='sdpa')
    targets = [name for name, _ in model.named_modules()
               if name.rsplit('.', 1)[-1] in {'q_proj', 'v_proj', 'up_proj', 'down_proj'}]
    assert len(targets) == 80 and all('visual' not in name for name in targets)
    model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={'use_reentrant': False})
    model = get_peft_model(model, LoraConfig(r=CONFIG['lora_rank'], lora_alpha=CONFIG['lora_alpha'],
              target_modules=targets, lora_dropout=0.0, bias='none', task_type='CAUSAL_LM'))
    model.config.use_cache = False
    model.train()
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=CONFIG['learning_rate'])
    optimizer.zero_grad(set_to_none=True)
    order = list(range(len(rows)))
    random.shuffle(order)
    history, batch_losses, saved = [], [], []
    accumulation = CONFIG['gradient_accumulation_steps']
    assert len(order) // accumulation == CONFIG['max_steps'] == 32
    for micro, index in enumerate(order, 1):
        if time.monotonic() - started > 5400:
            raise TimeoutError('Training work deadline reached; preserve committed checkpoints')
        batch = {key: torch.tensor([value], device='cuda') for key, value in encoded[index].items()}
        with torch.autocast('cuda', dtype=torch.bfloat16):
            loss = model(**batch).loss
        assert torch.isfinite(loss), rows[index]['id']
        batch_losses.append(float(loss.detach()))
        (loss / accumulation).backward()
        if micro % accumulation:
            continue
        norm = torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        step = micro // accumulation
        entry = dict(step=step, examples_seen=micro, mean_loss=sum(batch_losses)/len(batch_losses),
                     gradient_norm=float(norm), elapsed_seconds=time.monotonic()-started,
                     peak_allocated_bytes=torch.cuda.max_memory_allocated())
        history.append(entry)
        batch_losses.clear()
        print(json.dumps(entry), flush=True)
        if step in (16, 32):
            path = destination / f'step-{step:04}'
            model.save_pretrained(path)
            tokenizer.save_pretrained(path)
            saved.append(str(path))
            (destination / 'progress.json').write_text(json.dumps(history, indent=2)+'\n')
            checkpoints.commit()
    result = dict(status='complete', model_id=CONFIG['model_id'], revision=CONFIG['model_revision'],
                  dataset_sha256=dataset_sha256, examples=len(rows), epoch=1, updates=len(history),
                  trainable_parameters=sum(p.numel() for p in params), target_modules=targets,
                  seed=42, learning_rate=CONFIG['learning_rate'], tokens=sum(len(e['input_ids']) for e in encoded),
                  assistant_tokens=sum(sum(x != -100 for x in e['labels']) for e in encoded),
                  max_sequence_tokens=max(len(e['input_ids']) for e in encoded), history=history,
                  checkpoints=saved, elapsed_seconds=time.monotonic()-started,
                  peak_allocated_bytes=torch.cuda.max_memory_allocated())
    (destination / 'result.json').write_text(json.dumps(result, indent=2)+'\n')
    checkpoints.commit()
    return result


@app.local_entrypoint()
def main():
    from .prepare import validate_training_data
    path = Path(CONFIG['dataset_path'])
    validate_training_data(path, CONFIG)
    result = train.remote(path.read_text(), CONFIG['dataset_sha256'])
    Path('docs/launch_evidence/ledger/P3-A05-slm-training-20261202/sft256.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in {'history','target_modules'}}))
