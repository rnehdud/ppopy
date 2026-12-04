import hashlib
import json
from copy import deepcopy

import pytest

from tools.modal_slm.prepare import encode_sft_example, sha, validate_training_data


def sample():
    return {'id': 'one', 'family_id': 'family-a', 'split': 'train', 'target_reviewed': True,
            'messages': [{'role': 'system', 'content': 'fixed prompt'},
                         {'role': 'user', 'content': json.dumps({'inventory': [],
                          'registered_routine': {}, 'answers': {}, 'evidence': {}})},
                         {'role': 'assistant', 'content': 'Reviewed target'}]}


def config_for(path):
    return {'dataset_reviewed': True, 'dataset_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'system_sha256': sha('fixed prompt')}


def write_rows(tmp_path, rows):
    p = tmp_path / 'dataset.jsonl'
    p.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    return p


def test_missing_review_rejects_even_valid_data(tmp_path):
    p = write_rows(tmp_path, [sample()]); config = config_for(p)
    config['dataset_reviewed'] = False
    with pytest.raises(ValueError, match='Reviewed targets'):
        validate_training_data(p, config)


def test_data_changed_after_review_rejected(tmp_path):
    p = write_rows(tmp_path, [sample()]); config = config_for(p)
    p.write_text(p.read_text() + '\n')
    with pytest.raises(ValueError, match='checksum'):
        validate_training_data(p, config)


def test_family_split_leakage_rejected(tmp_path):
    a = sample(); b = deepcopy(a); b.update(id='two', split='test')
    p = write_rows(tmp_path, [a, b])
    with pytest.raises(ValueError, match='Family leakage'):
        validate_training_data(p, config_for(p))


def test_stale_prompt_and_unreviewed_target_rejected(tmp_path):
    for field in ['prompt', 'review']:
        row = sample()
        if field == 'prompt': row['messages'][0]['content'] = 'other prompt'
        else: row['target_reviewed'] = False
        p = write_rows(tmp_path, [row])
        with pytest.raises(ValueError): validate_training_data(p, config_for(p))


def test_valid_separate_families(tmp_path):
    a = sample(); b = deepcopy(a); b.update(id='two', split='validation', family_id='family-b')
    p = write_rows(tmp_path, [a, b])
    assert len(validate_training_data(p, config_for(p))) == 2


class Tokenizer:
    eos_token_id = 99

    def apply_chat_template(self, messages, **kwargs):
        assert kwargs['enable_thinking'] is False
        assert [x['role'] for x in messages] == ['system', 'user']
        return [1, 2, 3]

    def encode(self, text, **kwargs):
        return [4, 5]


def test_prompt_excluded_from_loss_and_target_includes_eos():
    encoded = encode_sft_example(sample()['messages'], Tokenizer(), 6)
    assert encoded['labels'] == [-100, -100, -100, 4, 5, 99]
    assert len(encoded['attention_mask']) == len(encoded['input_ids']) == 6


def test_no_silent_truncation():
    with pytest.raises(ValueError, match='no silent truncation'):
        encode_sft_example(sample()['messages'], Tokenizer(), 5)
