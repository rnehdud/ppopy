"""Compare all released v3.1 requests, model messages and training examples with v3."""
from hashlib import sha256
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'data/afa'


def rows(version, name):
    with (DATA / version / (name + '.jsonl')).open() as stream:
        yield from map(json.loads, stream)


def digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def test_prompt_only_changes_and_sft_membership():
    old, new = 'routine_sessions_v3', 'routine_sessions_v3_1'
    for f in ('sources','baseline','lineage','catalog','criteria','reference_responses'):
        assert list(rows(old, f)) == list(rows(new, f))
    refs = {r['case_id']: r['structured_target'] for r in rows(new, 'reference_responses')}
    training = {}
    aliases = {'water': 'micellar_water', 'water_rinse': 'plain_water_rinse'}
    counts = dict.fromkeys(aliases, 0)
    for split in ('train', 'dev', 'test'):
        for last, current in zip(rows(old, split), rows(new, split), strict=True):
            assert last['request'] == current['request'] and last['case_id'] == current['case_id']
            body = json.loads(last['messages'][1]['content'])
            for facts, field in ((body['confirmed_observations'], 'value'), (body['context']['scoped_answers'], 'raw_value')):
                for fact in facts.values():
                    value = fact[field]
                    if fact['variable_id'].startswith('removal_method:') and fact['state'] == 'known' and value in aliases:
                        if field == 'raw_value':
                            counts[value] += 1
                        fact[field] = aliases[value]
            assert json.loads(current['messages'][1]['content']) == body
            assert digest(current['messages']) == current['input_sha256']
            if split == 'train' and current['case_id'] in refs:
                training[current['input_sha256']] = refs[current['case_id']]
    assert counts == {'water': 20, 'water_rinse': 10}
    for r in rows(new, 'sft_train'):
        *messages, answer = r['messages']
        assert training.pop(digest(messages)) == json.loads(answer['content'])
    assert not training
