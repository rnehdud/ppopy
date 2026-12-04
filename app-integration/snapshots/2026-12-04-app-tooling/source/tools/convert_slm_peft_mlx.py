"""Map verified PEFT linear LoRA deltas onto the existing pinned MLX base.

Keeping the MLX base fixed avoids a second quantization of all 9B parameters.
This conversion does not claim NF4 and MLX base weights are numerically equal.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import mlx.core as mx
import numpy as np
from mlx_lm import load
from mlx_lm.tuner.utils import linear_to_lora_layers
from mlx.utils import tree_flatten


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('peft', 'model', 'out'):
        parser.add_argument('--'+name, required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=False, parents=True)
    config = json.loads((args.peft/'adapter_config.json').read_text())
    assert config['r'] == 8 and config['lora_alpha'] == 16 and not config.get('use_rslora')
    assert not config.get('use_dora') and config.get('bias') == 'none'
    original = mx.load(str(args.peft/'adapter_model.safetensors'))
    converted = {}
    for key, value in original.items():
        assert key.startswith('base_model.model.model.layers.'), key
        target = key.replace('base_model.model.', 'language_model.', 1)
        if target.endswith('.lora_A.weight'):
            target = target.removesuffix('.lora_A.weight') + '.lora_a'
        elif target.endswith('.lora_B.weight'):
            target = target.removesuffix('.lora_B.weight') + '.lora_b'
        else:
            raise ValueError('Unexpected PEFT parameter: '+key)
        assert target not in converted
        converted[target] = mx.contiguous(value.T)
    assert len(converted) == 160
    model, tokenizer = load(str(args.model))
    model.eval()
    inputs = mx.array([[1, 2, 3, 4]])
    before = model(inputs)
    mx.eval(before)
    lora = dict(rank=8, scale=2.0, dropout=0.0,
                keys=['self_attn.q_proj','self_attn.v_proj','mlp.up_proj','mlp.down_proj'])
    linear_to_lora_layers(model, 32, lora)
    zeros = model(inputs)
    mx.eval(zeros)
    zero_difference = float(mx.max(mx.abs(before - zeros)))
    assert zero_difference == 0.0, zero_difference
    params = {k:v for k,v in tree_flatten(model.parameters()) if k.endswith(('.lora_a','.lora_b'))}
    assert set(params) == set(converted)
    for key, value in converted.items():
        assert params[key].shape == value.shape, (key, params[key].shape, value.shape)
    rng = np.random.default_rng(42)
    differences = []
    for key, value in original.items():
        if not key.endswith('.lora_A.weight'):
            continue
        b = original[key.replace('.lora_A.weight','.lora_B.weight')]
        a_np, b_np = np.array(value), np.array(b)
        x = rng.standard_normal((2, a_np.shape[1]), dtype=np.float32)
        expected = 2.0 * (b_np @ (a_np @ x.T)).T
        new_key = key.replace('base_model.model.', 'language_model.', 1).replace('.lora_A.weight','.lora_a')
        actual = 2.0 * ((mx.array(x) @ converted[new_key]) @ converted[new_key.replace('.lora_a','.lora_b')])
        np.testing.assert_allclose(np.array(actual), expected, atol=3e-5, rtol=3e-4)
        differences.append(float(np.max(np.abs(np.array(actual)-expected))))
    model.load_weights(list(converted.items()), strict=False)
    after = model(inputs)
    mx.eval(after)
    trained_difference = float(mx.max(mx.abs(before - after)))
    assert trained_difference > 0
    mx.save_safetensors(str(args.out/'adapters.safetensors'), converted)
    (args.out/'adapter_config.json').write_text(json.dumps(dict(fine_tune_type='lora', num_layers=32,
                                                              lora_parameters=lora), indent=2)+'\n')
    result = dict(source_sha256=sha256((args.peft/'adapter_model.safetensors').read_bytes()).hexdigest(),
                  tensors=len(converted), layers=32, modules=80, rank=8, scale=2.0,
                  base_weights_unchanged=True, full_model_zero_adapter_max_abs_diff=zero_difference,
                  linear_delta_max_abs_diff=max(differences), trained_logits_max_abs_diff=trained_difference,
                  mlx_base=str(args.model), method='transpose_and_exact_module_mapping')
    (args.out/'conversion.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
