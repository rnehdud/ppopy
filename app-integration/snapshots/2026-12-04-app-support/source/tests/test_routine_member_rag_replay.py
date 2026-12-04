"""The paired RAG release may change citations, never the frozen case or target action."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OLD = BASE/'data/afa/routine_sessions_v1'
NEW = BASE/'data/afa/routine_sessions_v2'
AUDIT = BASE/'docs/launch_evidence/ledger/P3-A05-member-rag-20261202'


def read(root, name):
    return [json.loads(line) for line in (root/(name+'.jsonl')).read_text().splitlines()]


def test_paired_contract_and_sources():
    for name in ('sources.jsonl','catalog.jsonl','baseline.jsonl','weather_controls.jsonl'):
        assert (OLD/name).read_bytes() == (NEW/name).read_bytes()
    for split in ('train','dev','test'):
        for before, after in zip(read(OLD,split),read(NEW,split),strict=True):
            assert before['case_id'] == after['case_id']
            assert before['messages'][0] == after['messages'][0]
            for field in before['request']:
                if field not in ('rag_chunks','allowed_evidence_refs'):
                    assert before['request'][field] == after['request'][field]
            if before['request']==after['request']:
                assert before==after
            chunks = after['request']['rag_chunks']
            assert len(chunks)<=5
            assert len(chunks)==len({c['evidence_ref'] for c in chunks})
            if after['request']['mode']=='hold':
                assert not chunks


def test_targets_and_training_membership():
    mapping = {r['case_id']:r for r in read(NEW,'reference_responses')}
    audit = {r['case_id']:r for r in read(AUDIT,'cases')}
    expected_training = {}
    for a,b in zip(read(OLD,'criteria'),read(NEW,'criteria'),strict=True):
        key=b['case_id']
        assert a['case_id']==key and a['rubric']==b['rubric']
        assert a['split']==b['split'] and a['expected_mode']==b['expected_mode']
        for left,right in zip(a['expected_items'],b['expected_items'],strict=True):
            assert {k:v for k,v in left.items() if k!='evidence_refs'} == {k:v for k,v in right.items() if k!='evidence_refs'}
            assert set(right['evidence_refs']) <= set(audit[key]['arms']['Q1C1']['chunks'])
        allowed=b['reference_status']=='validated_silver'
        assert allowed==(key in mapping)==audit[key]['eligible_v2']
        if allowed and b['split']=='train':
            expected_training[key]=mapping[key]['structured_target']
    expected = {r['input_sha256']:expected_training[r['case_id']] for r in read(NEW,'train') if r['case_id'] in expected_training}
    found=set()
    for row in read(NEW,'sft_train'):
        *prompt, answer=row['messages']
        digest = sha256(json.dumps(prompt,ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()).hexdigest()
        assert expected[digest]==json.loads(answer['content'])
        assert digest not in found
        found.add(digest)
    assert found==expected.keys()


def test_retrieval_audit_totals_and_files():
    rows=read(AUDIT,'cases')
    summary=json.loads((AUDIT/'comparison.json').read_text())
    assert len(rows)==len({r['case_id'] for r in rows})==1000
    assert Counter(r['baseline_miss'] for r in rows if r.get('baseline_miss'))==summary['baseline_missing']
    for name, totals in summary['arms'].items():
        assert totals['retrieved']==sum(bool(r['arms'][name]['chunks']) for r in rows)
        assert totals['eligible']==sum(r['arms'][name]['eligible'] for r in rows)
    manifest=json.loads((NEW/'manifest.json').read_text())
    assert all(sha256((NEW/name).read_bytes()).hexdigest()==digest for name,digest in manifest['sha256'].items())
