"""Compare disabled, halfway, and final adapters on the same development inputs."""
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import time

import modal

from .model_cache import image, cache
from .preflight import CONFIG, checkpoints

app = modal.App('ppopy-qwen35-development', include_source=False)


@app.function(image=image, gpu='L40S', cpu=(2, 2), memory=(32768, 65536),
              timeout=4800, startup_timeout=180, retries=0, max_containers=1,
              scaledown_window=2, volumes={'/cache': cache, '/checkpoints': checkpoints})
def compare(rows, input_sha256):
    import torch
    from transformers import AutoTokenizer, Qwen3_5ForCausalLM, BitsAndBytesConfig
    from peft import PeftModel, prepare_model_for_kbit_training
    assert len(rows) == 100
    assert sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest() == input_sha256
    root = Path('/checkpoints/sft256-20261202')
    out = root / 'development.jsonl'
    assert not out.exists(), 'Preserve previous development output'
    started = time.monotonic()
    tokenizer = AutoTokenizer.from_pretrained(CONFIG['model_id'], revision=CONFIG['model_revision'], local_files_only=True)
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
                              bnb_4bit_compute_dtype=torch.bfloat16)
    base = Qwen3_5ForCausalLM.from_pretrained(CONFIG['model_id'], revision=CONFIG['model_revision'],
            dtype=torch.bfloat16, quantization_config=quant, device_map={'':0},
            local_files_only=True, attn_implementation='sdpa')
    base = prepare_model_for_kbit_training(base, use_gradient_checkpointing=False)
    model = PeftModel.from_pretrained(base, root/'step-0016', adapter_name='step16')
    model.load_adapter(root/'step-0032', adapter_name='step32')
    model.eval()
    results = []
    with out.open('x') as handle:
        for name in ('cuda-base', 'step16', 'step32'):
            if name != 'cuda-base':
                model.set_adapter(name)
            for row in rows:
                if time.monotonic() - started > 4500:
                    checkpoints.commit()
                    raise TimeoutError('Development deadline; completed generations preserved')
                ids = tokenizer.apply_chat_template(row['messages'], tokenize=True, add_generation_prompt=True,
                          enable_thinking=False, return_dict=False)
                assert len(ids) + 500 <= 8192
                batch = torch.tensor([ids], device='cuda')
                tick = time.monotonic()
                context = model.disable_adapter() if name == 'cuda-base' else nullcontext()
                with context, torch.inference_mode(), torch.autocast('cuda', dtype=torch.bfloat16):
                    generated = model.generate(input_ids=batch, attention_mask=torch.ones_like(batch),
                           max_new_tokens=500, do_sample=False, use_cache=True,
                           eos_token_id=tokenizer.eos_token_id, pad_token_id=tokenizer.eos_token_id)
                tokens = generated[0, len(ids):].tolist()
                result = dict(candidate=name, case_id=row['case_id'], input_sha256=row['input_sha256'],
                              raw=tokenizer.decode(tokens, skip_special_tokens=True), generation_tokens=len(tokens),
                              finish_reason='stop' if tokens[-1] == tokenizer.eos_token_id else 'length',
                              generation_seconds=time.monotonic()-tick)
                results.append(result)
                handle.write(json.dumps(result, ensure_ascii=False)+'\n')
                handle.flush()
                if len(results) % 10 == 0:
                    checkpoints.commit()
                    print(name, len(results), round(time.monotonic()-started, 1), flush=True)
    checkpoints.commit()
    return dict(input_sha256=input_sha256, results=results, elapsed_seconds=time.monotonic()-started)


@app.local_entrypoint()
def main():
    rows = [json.loads(line) for line in Path('build/slm-training-20261202/data/validation_current.jsonl').open()]
    # No evaluation labels, expected text, or candidate policy enters generation.
    payload = [{key: r[key] for key in ('case_id','input_sha256','messages')} for r in rows]
    checksum = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    result = compare.remote(payload, checksum)
    Path('build/slm-training-20261202/development-cuda.json').write_text(json.dumps(result, ensure_ascii=False)+'\n')
    print('completed generations', len(result['results']))
