"""Regression checks on the actual published local corpus and its held-out families."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]/'data/afa/routine_sessions_v1'


def rows(name):
    return [json.loads(line) for line in (ROOT/(name+'.jsonl')).read_text().splitlines()]


def test_integrity_and_splits():
    manifest=json.loads((ROOT/'manifest.json').read_text())
    assert all(sha256((ROOT/name).read_bytes()).hexdigest()==value for name,value in manifest['sha256'].items())
    cases={r['case_id']:r for r in rows('sources')}
    groups=defaultdict(set)
    seen=set()
    for split,count in [('train',750),('dev',100),('test',150)]:
        samples=rows(split)
        assert len(samples)==count
        for sample in samples:
            src=cases[sample['case_id']]
            assert src['split']==split and sample['input_sha256'] not in seen
            seen.add(sample['input_sha256'])
            groups[src['routine_shape']].add(split)
            exact_messages=sample['messages']
            encoded=json.dumps(exact_messages,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
            assert sha256(encoded).hexdigest()==sample['input_sha256']
            request=sample['request']
            prompt=json.loads(exact_messages[1]['content'])
            assert {k:v for k,v in prompt.items() if k!='valid_fact_keys'}==request
            if 'valid_fact_keys' in prompt:
                assert request['mode']=='hold' and set(prompt['valid_fact_keys'])==set(request['confirmed_observations'])|set(request['context']['scoped_answers'])
            assert 'expected_items' not in request and 'recommendation_plan' not in request
            assert 'weather_context' not in request
            assert request['context']['configuration_is_actual_execution'] is False
            for q in src['questions']:
                fact=request['context']['scoped_answers'][q['id']]
                assert fact['raw_value']==q['answer'] and fact['answer_label']==q['choices'][q['answer']]
    assert len(seen)==len(cases)==1000
    assert all(len(splits)==1 for splits in groups.values())
    assert set(Counter(s['family'] for s in cases.values()).values())=={5}


def test_behavioral_pairs_and_safety():
    base={r['case_id']:r['actions'] for r in rows('baseline')}
    for s in rows('sources'):
        t=s['topic']
        v=s['variant']
        actions=base[s['case_id']]
        ids={a['id'] for a in actions}
        if t in ('retinoid','exfoliant'):
            if v==4:
                assert not actions
            else:
                primary=('keep_comfortable_product','review_active_dryness_started','review_active_dryness_increased','pause_uncomfortable_cosmetic')[v]
                assert any(a['id']==primary and a['uses']==['r1~evening'] for a in actions)
                assert 'avoid_confirmed_layering' not in ids
        if t=='layering':
            if v==0:
                assert len(actions)==1 and actions[0]['id']=='avoid_confirmed_layering' and len(actions[0]['uses'])==2
            else:
                assert 'avoid_confirmed_layering' not in ids
        if t=='cleanser' and v==3:
            assert {'reduce_rubbing','pat_dry'} <= ids
        if t=='recent_change' and v==4:
            assert not actions


def test_sft_uses_only_train_and_supplied_refs():
    source={r['case_id']:r for r in rows('train')}
    # Compare exact fact payload and structured target, not just the size of each set.
    import hashlib
    def key(obj):
        return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    expected={}
    for ref in rows('reference_responses'):
        if ref['case_id'] in source:
            expected[key(json.loads(source[ref['case_id']]['messages'][1]['content']))]=ref['structured_target']
    seen=set()
    for sample in rows('sft_train'):
        system,user,assistant=sample['messages']
        assert [m['role'] for m in (system,user,assistant)]==['system','user','assistant']
        prompt=json.loads(user['content'])
        h=key(prompt)
        assert h not in seen
        seen.add(h)
        target=json.loads(assistant['content'])
        assert target==expected[h]
        allowed={r['evidence_ref'] for r in prompt['rag_chunks']}
        assert all(set(i['evidence_refs'])<=allowed for i in target['items'])
        if prompt['mode']=='hold':
            assert len(target['items'])==1 and not target['items'][0]['evidence_refs']
    assert seen==set(expected)
