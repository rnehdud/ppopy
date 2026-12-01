"""Completion-only QLoRA on the existing reviewed synthetic train split.

Reuses the earlier MLX training approach: frozen base, explicit inference prefix,
masked prompt, finite-gradient checks and separately reloadable checkpoints.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import signal
import time

from tools.qwen35_experiment import ROOT, POLICY, DATASET, sha, write


def selection_families(rows):
    valid = [r for r in rows if r['split'] == 'val_internal']
    chosen = [sorted({r['scenario_family_id'] for r in valid if r['mode'] == 'hold'})[0]]
    domains = {r['scenario_family_id']: set(r['domains']) - {'cross_domain'}
               for r in valid if r['mode'] == 'solution'}
    covered = set()
    for _ in range(2):
        family = min((f for f in domains if f not in chosen),
                     key=lambda f: (-len(domains[f] - covered), f))
        chosen.append(family)
        covered.update(domains[family])
    return chosen


def prepare():
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer
    if sha(DATASET) != POLICY['dataset_sha256']:
        raise ValueError('Reviewed dataset checksum changed')
    dest = ROOT / 'outputs/qwen35/training-data'
    dest.mkdir(parents=True, exist_ok=False)
    path = snapshot_download(POLICY['model'], revision=POLICY['revision'], local_files_only=True)
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    rows = [json.loads(line) for line in DATASET.read_text().splitlines()]
    output, audit = [], []
    for row in rows:
        messages = row['messages']
        prefix = tokenizer.apply_chat_template(messages[:-1], tokenize=True, add_generation_prompt=True,
            enable_thinking=False, return_dict=False)
        target = tokenizer.encode(messages[-1]['content'], add_special_tokens=False) + [tokenizer.eos_token_id]
        if len(prefix) + len(target) > 4096:
            raise ValueError('No silent training truncation')
        assert tokenizer.decode(target[:-1]) == messages[-1]['content']
        output.append({'id': row['id'], 'family': row['scenario_family_id'], 'mode': row['mode'],
                       'split': row['split'], 'tokens': prefix + target, 'offset': len(prefix)})
        audit.append({'id': row['id'], 'tokens': len(prefix) + len(target),
                      'target_tokens': len(target), 'prompt_loss_tokens': 0})
    train = [r for r in output if r['split'] == 'train']
    valid = [r for r in output if r['split'] != 'train']
    assert not {r['family'] for r in train} & {r['family'] for r in valid}
    # Freeze family-disjoint selection / evaluation subsets before looking at outputs.
    selected = selection_families(rows)
    write(dest / 'tokens.json', train)
    write(dest / 'split.json', {'selection_families': selected,
        'selection_ids': [r['id'] for r in valid if r['family'] in selected],
        'evaluation_ids': [r['id'] for r in valid if r['family'] not in selected],
        'limitation': 'Internal synthetic validation, not independent clinical or human evaluation'})
    write(dest / 'audit.json', {'dataset_sha256': sha(DATASET), 'train_count': len(train),
        'validation_count': len(valid), 'family_overlap': 0, 'truncated': 0, 'thinking': False,
        'max_tokens': max(r['tokens'] for r in audit), 'rows': audit,
        'template_sha256': hashlib.sha256(tokenizer.chat_template.encode()).hexdigest(),
        'eos_token_id': tokenizer.eos_token_id, 'prefix_tail': tokenizer.decode(prefix[-16:])})
    print('Prepared', len(train), 'train and', len(valid), 'validation; max length', max(r['tokens'] for r in audit))


def train(args):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten, tree_unflatten
    from mlx_lm import load
    from mlx_lm.tuner.utils import linear_to_lora_layers
    from mlx_lm.tuner.trainer import grad_checkpoint
    from huggingface_hub import snapshot_download
    if (not 1 <= args.steps <= 810 or Path(args.name).name != args.name
            or not math.isfinite(args.lr) or not 0 < args.lr <= 1e-3
            or not 1 <= args.checkpoint_every <= 810 or not 6 <= args.max_memory_gb <= 20
            or not math.isfinite(args.grad_clip) or args.grad_clip < 0):
        raise ValueError('Bounded at one existing training epoch')
    dest = ROOT / 'outputs/qwen35' / args.name
    dest.mkdir(parents=True, exist_ok=False)
    tokens_path = ROOT / 'outputs/qwen35/training-data/tokens.json'
    rows = json.loads(tokens_path.read_text())
    if sha(DATASET) != POLICY['dataset_sha256'] or any(r['split'] != 'train' for r in rows):
        raise ValueError('Only the original training split is allowed')
    random.Random(POLICY['seed']).shuffle(rows)
    path = snapshot_download(POLICY['model'], revision=POLICY['revision'], local_files_only=True)
    model, _ = load(path)
    model.freeze()
    cfg = {'rank': 8, 'scale': 16.0, 'dropout': 0.0,
           'keys': ['self_attn.q_proj', 'self_attn.v_proj', 'mlp.up_proj', 'mlp.down_proj']}
    mx.random.seed(POLICY['seed'])
    linear_to_lora_layers(model, args.layers, cfg)
    grad_checkpoint(model.model.layers[0])
    weights = dict(tree_flatten(model.trainable_parameters()))
    assert weights and all(k.endswith(('lora_a', 'lora_b')) for k in weights)
    checkpoint_input = args.resume or args.initial
    if checkpoint_input:
        initial = mx.load(str(checkpoint_input / 'adapters.safetensors'))
        if set(initial) != set(weights) or any(initial[k].shape != weights[k].shape for k in weights):
            raise ValueError('Warm-start adapter structure differs from this run')
        model.load_weights(list(initial.items()), strict=False)
    model.train()
    optimizer = optim.Adam(learning_rate=args.lr)
    criteria = {'base_revision': POLICY['revision'], 'data_sha256': sha(tokens_path),
        'num_layers': args.layers, 'lr': args.lr, 'gradient_clip_norm': args.grad_clip,
        'seed': POLICY['seed'], 'lora_parameters': cfg, 'script_sha256': sha(Path(__file__))}
    start_step = 0
    if args.resume:
        saved = json.loads((args.resume / 'training_state.json').read_text())
        if saved['criteria'] != criteria:
            raise ValueError('Resume code/data/model/optimizer settings differ')
        start_step = saved['completed_steps']
        if not 0 < start_step < args.steps:
            raise ValueError('Resume step must precede requested total steps')
        optimizer.state = tree_unflatten(list(mx.load(str(args.resume / 'optimizer.safetensors')).items()))

    def loss(m, x, offset):
        # Prompt targets have zero loss. Project only completion hidden states
        # to the 248k vocabulary instead of materializing discarded prompt logits.
        # The causal transformer still sees the complete, untruncated prefix.
        lm = m.language_model
        hidden = lm.model(x[:, :-1])[:, offset - 1:]
        logits = (lm.model.embed_tokens.as_linear(hidden) if lm.args.tie_word_embeddings
                  else lm.lm_head(hidden))
        return nn.losses.cross_entropy(logits, x[:, offset:]).astype(mx.float32).mean()

    grad = nn.value_and_grad(model, loss)
    write(dest / 'manifest.json', {'base': POLICY, 'steps': args.steps, 'lr': args.lr, 'batch': 1,
        'seed': POLICY['seed'], 'num_layers': args.layers, 'lora_parameters': cfg, 'base_frozen': True,
        'trainable_parameters': sum(w.size for w in weights.values()), 'data_sha256': sha(tokens_path),
        'initial': str(args.initial) if args.initial else None, 'script_sha256': sha(Path(__file__)),
        'initial_sha256': sha(args.initial / 'adapters.safetensors') if args.initial else None,
        'initial_is_weights_only_warm_start_not_exact_resume': bool(args.initial),
        'resume': str(args.resume) if args.resume else None, 'start_step': start_step,
        'checkpoint_every': args.checkpoint_every, 'max_memory_gb': args.max_memory_gb,
        'gradient_clip_norm': args.grad_clip,
        'prompt_loss_tokens': 0, 'gradient_checkpointing': True,
        'output_projection': 'completion_hidden_states_only; full causal prefix retained',
        'split': 'train', 'human_review': 'existing submitted metadata only'})
    started = time.monotonic()
    stop_requested = []
    def stop_after_step(signum, _frame):
        stop_requested.append(signum)
    signal.signal(signal.SIGTERM, stop_after_step)
    signal.signal(signal.SIGINT, stop_after_step)
    mx.reset_peak_memory()
    saves = ({args.steps, args.steps // 2} | set(range(args.checkpoint_every, args.steps + 1, args.checkpoint_every))) - {0}
    for step, row in enumerate(rows[start_step:args.steps], start_step + 1):
        if time.monotonic() - started > 7200:
            raise TimeoutError('Training run exceeded two hours')
        value, gradients = grad(model, mx.array([row['tokens']]), row['offset'])
        mx.eval(value, gradients)
        norm = mx.sqrt(sum(mx.sum(g.astype(mx.float32) ** 2) for _, g in tree_flatten(gradients)))
        mx.eval(norm)
        if not bool(mx.isfinite(value).item()) or not bool(mx.isfinite(norm).item()):
            raise ValueError('Non-finite loss/gradient')
        if args.grad_clip:
            gradients, _ = optim.clip_grad_norm(gradients, args.grad_clip)
        optimizer.update(model, gradients)
        mx.eval(model.parameters(), optimizer.state)
        record = {'step': step, 'id': row['id'], 'loss': float(value.item()), 'gradient_norm': float(norm.item()),
                  'seconds': time.monotonic() - started, 'peak_memory_bytes': mx.get_peak_memory()}
        with (dest / 'loss.jsonl').open('a') as f:
            f.write(json.dumps(record) + '\n')
        if step % 5 == 0 or step in saves:
            print(json.dumps(record), flush=True)
        memory_stop = mx.get_peak_memory() > args.max_memory_gb * 1e9
        if step in saves or memory_stop or stop_requested:
            cp = dest / str(step)
            cp.mkdir()
            mx.save_safetensors(str(cp / 'adapters.safetensors'), dict(tree_flatten(model.trainable_parameters())))
            mx.save_safetensors(str(cp / 'optimizer.safetensors'), dict(tree_flatten(optimizer.state)))
            write(cp / 'adapter_config.json', {'fine_tune_type': 'lora', 'num_layers': args.layers, 'lora_parameters': cfg})
            write(cp / 'training_state.json', {'criteria': criteria, 'completed_steps': step,
                'dropout': 0, 'sample_order': 'fixed seeded shuffle; resume from next row'})
        if memory_stop or stop_requested:
            write(dest / 'interruption.json', {'reason': 'memory_budget_exceeded' if memory_stop else 'stop_requested', 'completed_steps': step,
                'checkpoint': str(cp), 'peak_memory_bytes': mx.get_peak_memory(),
                'limit_bytes': args.max_memory_gb * 1e9})
            print('Stopped; model and optimizer checkpoint preserved', flush=True)
            return
        mx.clear_cache()
    write(dest / 'summary.json', {'steps': args.steps - start_step, 'completed_steps': args.steps, 'seconds': time.monotonic() - started,
        'peak_memory_bytes': mx.get_peak_memory(), 'reload': 'pending', 'quality': 'not inferred from loss'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare', 'train'])
    parser.add_argument('--name', default='T0-smoke')
    parser.add_argument('--steps', type=int, default=2)
    parser.add_argument('--lr', type=float, default=1e-4)
    parser.add_argument('--layers', type=int, choices=[1, 4, 8], default=1)
    checkpoint = parser.add_mutually_exclusive_group()
    checkpoint.add_argument('--initial', type=Path)
    checkpoint.add_argument('--resume', type=Path)
    parser.add_argument('--checkpoint-every', type=int, default=96)
    parser.add_argument('--max-memory-gb', type=float, default=18)
    parser.add_argument('--grad-clip', type=float, default=0)
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare()
    else:
        train(args)
