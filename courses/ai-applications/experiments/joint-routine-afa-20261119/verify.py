"""Replay frozen synthetic paths and verify the presentation's policy totals."""
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    manifest = json.loads((HERE / 'source-manifest.json').read_text())
    for name, info in manifest['files'].items():
        require(hashlib.sha256((HERE / name).read_bytes()).hexdigest()
                == info['exported_sha256'], f'Exported file changed: {name}')
    for name, expected in manifest['shared_dependencies'].items():
        require(hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                == expected, f'Pinned shared dependency changed: {name}')

    from task import BUDGET, CARDS, ENGINE, cases, reveal, snapshot

    frozen = json.loads((HERE / 'results.json').read_text())
    require(ENGINE.sha == frozen['kb_sha256'], 'Historical KB hash differs')
    data = cases()
    require(len(data['train']) == frozen['train_cases'] == 600, 'Training size differs')
    require(len(data['test']) == frozen['test_cases'] == 200, 'Test size differs')
    require({r['family'] for r in data['train']}.isdisjoint(
        r['family'] for r in data['test']), 'Train/test family overlap')
    expected_cases = {(r['family'], r['view']): r for r in data['test']}
    policies = {name: [] for name in frozen['results']}
    seen = set()
    with gzip.open(HERE / 'traces.jsonl.gz', 'rt', encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            name = row['policy']
            require(name in policies, f'Unexpected policy: {name}')
            key = (name, row['family'], row['view'])
            require(key not in seen, f'Duplicate path: {key}')
            seen.add(key)
            case = expected_cases[(row['family'], row['view'])]
            for field in ('initial', 'truth', 'safety'):
                require(row[field] == case[field], f'Changed fixture: {key}, {field}')
            known = case['initial'].copy()
            asked = set()
            require(len(row['questions']) <= BUDGET == 4, f'Budget exceeded: {key}')
            for field, answer in row['questions']:
                require(not case['safety'], f'Question after safety hold: {key}')
                require(field not in asked and field in snapshot(known)[1],
                        f'Ineligible or repeated question: {key}, {field}')
                require(answer == case['truth'][field], f'Answer differs: {key}, {field}')
                reveal(known, field, answer)
                asked.add(field)
            expected = {} if case['safety'] else snapshot(case['truth'])[0]
            actual = {} if case['safety'] else snapshot(known)[0]
            if name == 'cleanser_only':
                actual = {k: v for k, v in actual.items() if k.startswith('B-C')}
            require(row['expected'] == expected and row['actual'] == actual,
                    f'KB replay differs: {key}')
            require(all(expected.get(k) == v for k, v in actual.items()),
                    f'Unsupported judgment: {key}')
            policies[name].append(row)

    for name, rows in policies.items():
        require(len(rows) == 200, f'Missing test paths: {name}')
        counts = Counter(cases=len(rows))
        cards = {k: Counter(available=0, matched=0) for k in CARDS}
        for row in rows:
            counts['questions'] += len(row['questions'])
            counts['exact'] += row['actual'] == row['expected']
            counts['safety_holds'] += row['safety']
            for card in CARDS:
                got, wanted = row['actual'].get(card), row['expected'].get(card)
                cards[card]['available'] += wanted is not None
                cards[card]['matched'] += got is not None and got == wanted
                counts['wrong'] += got is not None and got != wanted
        actual_summary = dict(counts, cards=cards,
                              available=sum(c['available'] for c in cards.values()),
                              matched=sum(c['matched'] for c in cards.values()))
        require(actual_summary == frozen['results'][name], f'Aggregate differs: {name}')

    from functools import lru_cache

    bounds = []
    exact = 0
    for case in data['test']:
        @lru_cache(None)
        def ceiling(items, left):
            known = dict(items)
            outcomes, candidates = snapshot(known)
            best = len(outcomes)
            if left:
                for field in candidates:
                    after = known.copy()
                    reveal(after, field, case['truth'][field])
                    best = max(best, ceiling(tuple(sorted(after.items())), left - 1))
            return best
        bound = 0 if case['safety'] else ceiling(tuple(sorted(case['initial'].items())), BUDGET)
        expected_count = 0 if case['safety'] else len(snapshot(case['truth'])[0])
        bounds.append(bound)
        exact += bound == expected_count
        for rows in policies.values():
            row = next(r for r in rows if (r['family'], r['view']) == (case['family'], case['view']))
            require(row['reachable_with_hindsight'] == bound,
                    'Per-condition hindsight bound differs')
    require(sum(bounds) == frozen['max_reachable_cards'] == 744, 'Upper bound differs')
    require(exact == frozen['max_exact_cases'] == 73, 'Exact-condition bound differs')
    require([frozen['results'][n]['matched'] for n in
             ('fixed_all', 'ppo-0', 'ppo-1', 'ppo-2', 'adaptive_rule')]
            == [532, 643, 637, 634, 656], 'Presentation totals differ')
    require(len(seen) == 1400, 'Path count differs')
    print('PASS: pinned files and KB, 600/200 split, 1,400 synthetic paths,')
    print('      question eligibility, 4-question budget, holds, outcomes and aggregates.')
    print('PASS: hindsight upper bound 744/930; exact-condition ceiling 73/200.')
    print('Presentation: fixed 57.20, PPO 68.17–69.14, rule 70.54, upper bound 80.00 / 100.')


if __name__ == '__main__':
    main()
