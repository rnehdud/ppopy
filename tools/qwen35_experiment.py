"""Reproducible synthetic-only Qwen baseline; no user DB or remote inference."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / 'courses/ai-applications/experiments/cos-agent'
POLICY = json.loads((ROOT / 'skin_engine/config/qwen35_slm.json').read_text())
DATASET = AGENT / 'data/qlora/v2/qlora_solution_hold_v2.jsonl'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def development_rows(rows, limit):
    # Pick across domains, hold/solution and hard-negative type, not row order.
    groups = {}
    for row in rows:
        if row['split'] != 'train':
            continue
        key = (row['mode'], tuple(row['domains']), row.get('hard_negative_type') or '')
        groups.setdefault(key, []).append(row)
    result = []
    while len(result) < limit and any(groups.values()):
        for key in sorted(groups):
            if groups[key] and len(result) < limit:
                result.append(groups[key].pop(0))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name', required=True)
    parser.add_argument('--limit', type=int, default=18)
    parser.add_argument('--split', choices=['development', 'selection', 'evaluation'], default='development')
    parser.add_argument('--prompt', type=Path)
    parser.add_argument('--temperature', type=float, default=POLICY['temperature'])
    parser.add_argument('--top-p', type=float, default=1.0)
    parser.add_argument('--top-k', type=int, default=0)
    parser.add_argument('--presence-penalty', type=float, default=0.0)
    parser.add_argument('--max-tokens', type=int, default=POLICY['max_tokens'])
    parser.add_argument('--thinking', action='store_true')
    parser.add_argument('--adapter', type=Path)
    parser.add_argument('--timeout', type=float, default=POLICY['timeout_seconds'])
    args = parser.parse_args()
    if (not 1 <= args.limit <= 90 or Path(args.name).name != args.name or not 1 <= args.timeout <= 120
            or not math.isfinite(args.temperature) or not 0 <= args.temperature <= 2
            or not 0 < args.top_p <= 1 or not 0 <= args.top_k <= 1000
            or not 0 <= args.presence_penalty <= 2
            or not 1 <= args.max_tokens <= 8192):
        parser.error('Use a single run name and 1–90 rows')
    if sha(DATASET) != POLICY['dataset_sha256']:
        raise ValueError('Reviewed dataset changed; inspect provenance before running')
    dest = ROOT / 'outputs/qwen35' / args.name
    dest.mkdir(parents=True, exist_ok=False)
    rows = [json.loads(line) for line in DATASET.read_text().splitlines()]
    if args.split == 'development':
        selected = development_rows(rows, args.limit)
    else:
        split_path = ROOT / 'outputs/qwen35/training-data/split.json'
        split = json.loads(split_path.read_text())
        if args.split == 'evaluation':
            freeze = json.loads((ROOT / 'outputs/qwen35/candidate-freeze.json').read_text())
            identity = {'model_revision': POLICY['revision'],
                'adapter_sha256': sha(args.adapter / 'adapters.safetensors') if args.adapter else None,
                'prompt_sha256': sha(args.prompt) if args.prompt else 'existing_dataset_system',
                'temperature': args.temperature, 'max_tokens': args.max_tokens, 'thinking': args.thinking,
                'top_p': args.top_p, 'top_k': args.top_k, 'presence_penalty': args.presence_penalty,
                'timeout_seconds': args.timeout,
                'split_sha256': sha(split_path)}
            if identity not in freeze['candidates_and_controls']:
                raise ValueError('Evaluation settings differ from the frozen candidate/control')
        groups = {}
        for row in rows:
            if row['id'] in split[args.split + '_ids']:
                groups.setdefault(row['scenario_family_id'], []).append(row)
        selected = []
        while len(selected) < args.limit and any(groups.values()):
            for family in sorted(groups):
                if groups[family] and len(selected) < args.limit:
                    selected.append(groups[family].pop(0))
    sys.path.insert(0, str(AGENT))
    from beauty_agent.v3_contracts import SLMRequest, SLMResponse
    from beauty_agent.slm._citations import extract_citations
    from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
    import mlx.core as mx
    from mlx_lm import load, stream_generate
    from mlx_lm.sample_utils import make_sampler, make_presence_penalty
    from huggingface_hub import snapshot_download
    model_path = Path(snapshot_download(POLICY['model'], revision=POLICY['revision'], local_files_only=True))
    t = time.monotonic()
    model, tokenizer = load(model_path, adapter_path=args.adapter)
    load_seconds = time.monotonic() - t
    packages = {p: importlib.metadata.version(p) for p in ['mlx', 'mlx-lm', 'transformers', 'tokenizers']}
    manifest = {'policy': POLICY, 'packages': packages, 'split': args.split,
                'selected_ids': [r['id'] for r in selected], 'load_seconds': load_seconds,
                'temperature': args.temperature, 'max_tokens': args.max_tokens, 'thinking': args.thinking,
                'top_p': args.top_p, 'top_k': args.top_k, 'presence_penalty': args.presence_penalty,
                'presence_scope': 'generated_tokens_only',
                'timeout_seconds': args.timeout,
                'adapter': str(args.adapter) if args.adapter else None,
                'adapter_sha256': sha(args.adapter / 'adapters.safetensors') if args.adapter else None,
                'prompt_sha256': sha(args.prompt) if args.prompt else 'existing_dataset_system',
                'model_files': {f.name: sha(f) for f in model_path.iterdir() if f.is_file()},
                'dataset_sha256': sha(DATASET), 'script_sha256': sha(Path(__file__)),
                'personal_records_read': 0, 'paid_api_calls': 0,
                'semantic_review': 'pending; guardrail pass is not semantic correctness'}
    write(dest / 'manifest.json', manifest)
    outputs = []
    for row in selected:
        messages = [dict(m) for m in row['messages'] if m['role'] != 'assistant']
        if args.prompt:
            messages[0]['content'] = args.prompt.read_text()
        request = SLMRequest.model_validate_json(messages[-1]['content'])
        prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                               enable_thinking=args.thinking)
        tokens = tokenizer.encode(prompt, add_special_tokens=False)
        if len(tokens) > POLICY['max_input_tokens']:
            raise ValueError('Input too long; never silently truncate')
        mx.random.seed(POLICY['seed'])
        start = time.monotonic()
        first = None
        final_first = None
        text = ''
        last = None
        penalty = make_presence_penalty(args.presence_penalty, context_size=args.max_tokens)
        processors = [lambda ids, logits: penalty(ids[len(tokens):], logits)] if args.presence_penalty else []
        stream = stream_generate(model, tokenizer, tokens, max_tokens=args.max_tokens,
                                 sampler=make_sampler(temp=args.temperature, top_p=args.top_p, top_k=args.top_k),
                                 logits_processors=processors)
        timeout = False
        try:
            for part in stream:
                if first is None:
                    first = time.monotonic() - start
                text += part.text
                if final_first is None and (not args.thinking or '</think>' in text and text.split('</think>', 1)[1].strip()):
                    final_first = time.monotonic() - start
                last = part
                if time.monotonic() - start > args.timeout:
                    timeout = True
                    break
        finally:
            stream.close()
        elapsed = time.monotonic() - start
        final_text = (text.split('</think>', 1)[1].strip() if '</think>' in text else '') if args.thinking else text
        reply = SLMResponse(mode=request.mode, content=final_text or '[empty]',
                            cited_evidence_refs=extract_citations(final_text), model=POLICY['model'])
        guard = HardSafetyGuardrail().validate(request, reply)
        record = {'id': row['id'], 'mode': row['mode'], 'family': row['scenario_family_id'],
                  'messages': messages, 'raw': text, 'final_text': final_text, 'reference': row['messages'][-1]['content'],
                  'seconds': elapsed, 'ttft_seconds': first, 'timeout': timeout,
                  'final_first_token_seconds': final_first,
                  'prompt_tokens': len(tokens), 'generation_tokens': last.generation_tokens if last else 0,
                  'generation_tps': last.generation_tps if last else None,
                  'peak_memory_gb': last.peak_memory if last else None,
                  'finish_reason': last.finish_reason if last else None,
                  'guardrail': {'passed': guard.passed, 'flags': guard.flags},
                  'cited_refs': reply.cited_evidence_refs}
        outputs.append(record)
        with (dest / 'outputs.jsonl').open('a') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
        print(row['id'], round(elapsed, 3), last.finish_reason if last else None, guard.flags, flush=True)
    times = sorted(r['seconds'] for r in outputs)
    write(dest / 'summary.json', {'n': len(outputs), 'actual_generations': len(outputs),
          'p50_seconds': statistics.median(times), 'p95_nearest_rank_seconds': times[math.ceil(.95*len(times))-1],
          'load_seconds': load_seconds, 'timeouts': sum(r['timeout'] for r in outputs),
          'complete_nonempty_outputs': sum(not r['timeout'] and r['finish_reason'] == 'stop' and bool(r['final_text'].strip()) for r in outputs),
          'finish_reasons': dict(Counter(r['finish_reason'] for r in outputs)),
          'output_sha256': sha(dest / 'outputs.jsonl'), 'semantic_review': 'pending'})


if __name__ == '__main__':
    main()
