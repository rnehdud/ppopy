"""Load the original model, test a QLoRA update, and verify adapter persistence."""
import json
from pathlib import Path
import time

import modal

from .model_cache import image, cache
from .preflight import CONFIG

app = modal.App('ppopy-qwen35-model-smoke', include_source=False)
checkpoints = modal.Volume.from_name(CONFIG['checkpoint_volume'])


@app.function(image=image, gpu='L40S', cpu=(2, 2), memory=(32768, 65536),
              timeout=600, startup_timeout=180, retries=0, max_containers=1,
              scaledown_window=2, volumes={'/cache': cache, '/checkpoints': checkpoints})
def verify(messages):
    import gc
    import torch
    from transformers import AutoTokenizer, Qwen3_5ForCausalLM, BitsAndBytesConfig
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training, PeftModel
    from .prepare import encode_sft_example

    started = time.monotonic()
    torch.manual_seed(42)
    tokenizer = AutoTokenizer.from_pretrained(CONFIG['model_id'], revision=CONFIG['model_revision'], local_files_only=True)
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                              bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16)
    def base():
        return Qwen3_5ForCausalLM.from_pretrained(CONFIG['model_id'], revision=CONFIG['model_revision'],
                      quantization_config=quant, dtype=torch.bfloat16, device_map={'': 0},
                      local_files_only=True, attn_implementation='sdpa')
    model = base()
    targets = [name for name, _ in model.named_modules()
               if name.rsplit('.', 1)[-1] in {'q_proj', 'v_proj', 'up_proj', 'down_proj'}]
    assert targets and all('visual' not in name for name in targets)
    model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={'use_reentrant': False})
    model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, target_modules=targets,
                                           lora_dropout=0.0, bias='none', task_type='CAUSAL_LM'))
    model.config.use_cache = False
    encoded = encode_sft_example(messages, tokenizer, CONFIG['max_sequence_length'])
    batch = {key: torch.tensor([value], device='cuda') for key, value in encoded.items()}
    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=1e-4)
    losses = []
    for _ in range(2):
        model.train()
        optimizer.zero_grad()
        with torch.autocast('cuda', dtype=torch.bfloat16):
            loss = model(**batch).loss
        assert torch.isfinite(loss)
        loss.backward()
        assert all(torch.isfinite(p.grad).all() for p in trainable if p.grad is not None)
        optimizer.step()
        losses.append(loss.item())
    model.eval()
    with torch.no_grad(), torch.autocast('cuda', dtype=torch.bfloat16):
        before = model(**batch).loss.item()
    path = '/checkpoints/smoke-20261202'
    model.save_pretrained(path)
    tokenizer.save_pretrained(path)
    checkpoints.commit()
    peak = torch.cuda.max_memory_allocated()
    trainable_count = sum(p.numel() for p in trainable)
    del model, optimizer, trainable
    gc.collect()
    torch.cuda.empty_cache()
    restored = PeftModel.from_pretrained(prepare_model_for_kbit_training(base(), use_gradient_checkpointing=False), path)
    restored.eval()
    with torch.no_grad(), torch.autocast('cuda', dtype=torch.bfloat16):
        after = restored(**batch).loss.item()
    result = dict(training_steps=2, smoke_only=True, tokens=len(encoded['input_ids']),
                  target_modules=targets, trainable_parameters=trainable_count, losses=losses,
                  loss_before_reload=before, loss_after_reload=after, reload_difference=abs(before-after),
                  peak_allocated_bytes=peak, elapsed_seconds=time.monotonic()-started,
                  model_class='Qwen3_5ForCausalLM', adapter_path=path)
    assert abs(before-after) < 1e-3, result
    Path(path+'/smoke.json').write_text(json.dumps(result, indent=2)+'\n')
    checkpoints.commit()
    return result


@app.local_entrypoint()
def main():
    row = json.loads(Path('build/slm-training-20261202/data/train_candidates.jsonl').open().readline())
    messages = row['messages'] + [{'role': 'assistant', 'content': row['reference']['content']}]
    result = verify.remote(messages)
    Path('docs/launch_evidence/ledger/P3-A05-slm-training-20261202/model-smoke.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='target_modules'}))
