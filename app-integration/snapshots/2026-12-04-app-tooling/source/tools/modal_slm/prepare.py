"""Local preflight; never uploads data or starts compute."""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def encode_sft_example(messages, tokenizer, max_length):
    """Reuse the existing MLX completion-only, thinking-off training convention."""
    if [m['role'] for m in messages] != ['system', 'user', 'assistant']:
        raise ValueError('Expected system, user and assistant')
    prefix = tokenizer.apply_chat_template(messages[:-1], tokenize=True,
              add_generation_prompt=True, enable_thinking=False, return_dict=False)
    target = tokenizer.encode(messages[-1]['content'], add_special_tokens=False)
    if not target or tokenizer.eos_token_id is None:
        raise ValueError('Nonempty target and EOS token required')
    target = target + [tokenizer.eos_token_id]
    if len(prefix) + len(target) > max_length:
        raise ValueError('Example exceeds length limit; no silent truncation')
    return {'input_ids': prefix + target, 'attention_mask': [1] * (len(prefix) + len(target)),
            'labels': [-100] * len(prefix) + target}


def validate_training_data(path, config):
    """Reject unknown targets, stale prompts, duplicate IDs and family leakage."""
    if not config['dataset_reviewed'] or config['dataset_sha256'] is None:
        raise ValueError('Reviewed targets and a pinned dataset checksum are required')
    path = Path(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != config['dataset_sha256']:
        raise ValueError('Dataset checksum mismatch')
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not rows:
        raise ValueError('Empty dataset')
    ids, families = set(), {}
    for row in rows:
        if row['id'] in ids:
            raise ValueError('Duplicate example ID')
        ids.add(row['id'])
        split, family = row['split'], row['family_id']
        if split not in {'train', 'validation', 'test'} or not family:
            raise ValueError('Explicit split and family ID required')
        if family in families and families[family] != split:
            raise ValueError('Family leakage')
        families[family] = split
        messages = row['messages']
        if [m['role'] for m in messages] != ['system', 'user', 'assistant']:
            raise ValueError('Exact serving input and assistant target required')
        if sha(messages[0]['content']) != config['system_sha256']:
            raise ValueError('Stale system prompt')
        if not messages[2]['content'].strip() or row.get('target_reviewed') is not True:
            raise ValueError('Unreviewed or empty target')
        context = json.loads(messages[1]['content'])
        if not {'inventory', 'registered_routine', 'answers', 'evidence'} <= context.keys():
            raise ValueError('Serving brief contract missing')
    return rows


def audit(metadata_dir, output):
    from transformers import AutoTokenizer
    config = json.loads((HERE / 'config.json').read_text())
    tokenizer = AutoTokenizer.from_pretrained(metadata_dir, local_files_only=True, trust_remote_code=False)
    source = ROOT / 'docs/launch_evidence/ledger/P3-A05-slm-schedule-50-20261202/input.jsonl'
    records = []
    for row in map(json.loads, source.open()):
        assert sha(row['messages'][0]['content']) == config['system_sha256']
        tokens = tokenizer.apply_chat_template(row['messages'], tokenize=True,
                    add_generation_prompt=True, enable_thinking=False, return_dict=False)
        records.append({'id': row['case_id'], 'prompt_tokens': len(tokens)})
    result = {'model_id': config['model_id'], 'model_revision': config['model_revision'],
              'system_sha256': config['system_sha256'], 'examples': len(records),
              'max_prompt_tokens': max(r['prompt_tokens'] for r in records),
              'over_limit_prompts': sum(r['prompt_tokens'] >= config['max_sequence_length'] for r in records),
              'training_targets_approved': False, 'training_started': False,
              'note': 'These 50 are repeatedly used development cases, not train targets or an independent final test.',
              'rows': records}
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k:v for k,v in result.items() if k != 'rows'}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata-dir', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    audit(args.metadata_dir, args.output)
