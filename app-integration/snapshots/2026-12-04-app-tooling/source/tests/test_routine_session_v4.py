"""Reconcile the compact training package with serving inputs and paired AFA choices."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'data/afa'


def rows(name, version='v4'):
    path = DATA / ('routine_sessions_' + version) / (name + '.jsonl')
    return [json.loads(line) for line in path.read_text().splitlines()]


def indexed(name, version='v4'):
    return {r['case_id']: r for r in rows(name, version)}


def test_preserved_inputs_reference_labels_and_training_isolation():
    for name in ('sources','criteria','baseline','reference_responses','lineage'):
        new = indexed(name)
        for key, old in indexed(name,'v3_1').items():
            assert new[key] == old
    expect = indexed('reference_responses')
    cases = indexed('sources')
    trained = []
    hashes = set()
    for split in ('train','dev','test'):
        previous = indexed(split,'v3_1')
        for row in rows(split):
            case = row['case_id']
            if case in previous:
                assert row['request'] == previous[case]['request']
            assert cases[case]['split'] == split
            assert row['input_sha256'] not in hashes
            hashes.add(row['input_sha256'])
            if split == 'train' and case in expect:
                trained.append((row['messages'],expect[case]['structured_target']))
    actual = [(r['messages'][:-1],json.loads(r['messages'][-1]['content'])) for r in rows('sft_train')]
    assert actual == trained
    assert len(hashes) == 1500
    new_cases = indexed('new_cases')
    assert set(new_cases) == {k for k,r in indexed('lineage').items() if r['origin']=='v4'}
    for key, row in new_cases.items():
        assert row['reference'] == expect.get(key,{}).get('final')
        assert row['structured_target'] == expect.get(key,{}).get('structured_target')
    ds = DATA / 'routine_sessions_v4'
    for name, checksum in json.loads((ds/'manifest.json').read_text())['sha256'].items():
        assert sha256((ds/name).read_bytes()).hexdigest() == checksum


def test_fresh_routine_contrasts_products_and_periods():
    lineage = indexed('lineage')
    records = indexed('sources')
    products = {p['product_id']:p for p in rows('catalog')}
    families = defaultdict(list)
    splits = {}
    portfolios = {}
    for r in records.values():
        assert splits.setdefault(r['routine_shape'],r['split']) == r['split']
        ids = json.dumps(r['portfolio'], sort_keys=True)
        assert portfolios.setdefault(ids,r['family']) == r['family']
        if lineage[r['case_id']]['origin']=='v4':
            families[r['family']].append(r)
    counts = Counter()
    for pair in families.values():
        first, other = pair
        assert first['portfolio']==other['portfolio'] and first['split']==other['split']
        purpose = lineage[first['case_id']]['purpose']
        counts[purpose] += 1
        period = first['portfolio']['periods']
        assert {'cleanser','moisturizer'} <= {products[k]['category'] for k in period['pm']}
        choices = {q['answer'] for r in pair for q in r['questions']}
        if purpose=='multiple_cleansers':
            pm_cleansers = [products[k]['name'].replace(' ','') for k in period['pm'] if products[k]['category']=='cleanser']
            assert any('클렌징워터' in n for n in pm_cleansers) and any('폼' in n for n in pm_cleansers)
            assert {'water','foam'} <= choices
        elif purpose=='am_pm_moisturizers':
            am,pm = ({k for k in period[slot] if products[k]['category']=='moisturizer'} for slot in ('am','pm'))
            assert len(am)==len(pm)==1 and am.isdisjoint(pm)
            assert {'morning_wash','evening_wash'} <= choices
        elif purpose=='change_and_response':
            assert {'started','repeated_tight'} <= choices or {'increased','comfortable'} <= choices
        else:
            assert purpose=='use_or_nonresponse' and {'unused','unknown'} <= choices
    assert counts == {'multiple_cleansers':80,'am_pm_moisturizers':60,'change_and_response':60,'use_or_nonresponse':50}
    assert len(portfolios)==450
