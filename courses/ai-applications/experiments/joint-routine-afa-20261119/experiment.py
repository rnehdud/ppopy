"""Run from the repository root with PYTHONPATH=. and the isolated research venv."""
import argparse
from functools import lru_cache
import gzip
import json
from collections import Counter
from pathlib import Path

import gymnasium as gym
import numpy as np
import torch
from sb3_contrib import MaskablePPO

from task import BUDGET, CARDS, DOMAINS, ENGINE, FIELDS, SIGNATURES, TARGETS, cases, reveal, snapshot

FINISH = len(FIELDS)
BITS = [(f,v) for f in FIELDS for v in DOMAINS[f]]
SEEDS = (0, 1, 2)


class JointRoutine(gym.Env):
    def __init__(self, rows):
        self.rows = rows
        self.action_space = gym.spaces.Discrete(FINISH+1)
        self.observation_space = gym.spaces.Box(0, 1, (len(BITS)+2,), dtype=np.float32)

    def observation(self):
        bits = [self.known.get(f) == v for f,v in BITS]
        return np.array([*bits, self.case['safety'], 1-len(self.trace)/BUDGET], dtype=np.float32)

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        ix = options['index'] if options is not None else self.np_random.integers(len(self.rows))
        self.case = self.rows[ix]
        self.known = self.case['initial'].copy()
        self.trace = []
        self.refresh()
        return self.observation(), {}

    def refresh(self):
        if self.case['safety']:
            self.outcomes, self.candidates = {}, {}
        else:
            self.outcomes, self.candidates = snapshot(self.known)

    def action_masks(self):
        return np.array([f in self.candidates for f in FIELDS]+[True], dtype=bool)

    def step(self, action):
        if not self.action_masks()[action]:
            raise ValueError('Ineligible action')
        if action == FINISH:
            return self.observation(), 0., True, False, {}
        field = FIELDS[action]
        before = len(self.outcomes)
        answer = self.case['truth'][field]
        self.trace.append((field, answer))
        reveal(self.known, field, answer)
        self.refresh()
        # Equal research utility per newly established KB card, including exceptions.
        reward = len(self.outcomes)-before-0.15
        return self.observation(), reward, len(self.trace)>=BUDGET or not self.candidates, False, {}


def rule(env):
    """One-question expected gain, then number of affected cards; no population prior."""
    def rank(field):
        gains = []
        for val in DOMAINS[field]:
            if field=='cleansing.target_load' and val=='heavy_sweat' and env.known.get('sun.sweat')=='none':
                continue
            hypothetical = env.known.copy()
            reveal(hypothetical, field, val)
            outcomes, _ = snapshot(hypothetical)
            gains.append(len(outcomes)-len(env.outcomes))
        return (sum(gains)/len(gains), len(env.candidates[field]), -FIELDS.index(field))
    return FIELDS.index(max(env.candidates, key=rank)) if env.candidates else FINISH


def fixed_rollout(known, truth, order):
    for _ in range(BUDGET):
        _, candidates = snapshot(known)
        field = next((f for f in order if f in candidates), None)
        if field is None:
            break
        reveal(known, field, truth[field])
    return len(snapshot(known)[0])


def fit_fixed(rows):
    # Greedy global order fitted only on train. Skip unavailable candidates at runtime.
    order = []
    ordinary = [r for r in rows if not r['safety']]
    while len(order) < len(FIELDS):
        scores = {}
        for f in FIELDS:
            if f not in order:
                scores[f] = sum(fixed_rollout(r['initial'].copy(), r['truth'], order+[f]) for r in ordinary)
        order.append(max(scores, key=scores.get))
    return order


def ceiling(row):
    """Hindsight upper bound, enumerating legal question paths with the SAME budget."""
    if row['safety']:
        return 0
    @lru_cache(None)
    def search(items, left):
        known = dict(items)
        outcomes, candidates = snapshot(known)
        best = len(outcomes)
        if left:
            for f in candidates:
                after = known.copy()
                reveal(after, f, row['truth'][f])
                best = max(best, search(tuple(sorted(after.items())), left-1))
        return best
    return search(tuple(sorted(row['initial'].items())), BUDGET)


def run(env, policy, fixed_order, model=None):
    rows = []
    for i, case in enumerate(env.rows):
        obs, _ = env.reset(options={'index':i})
        done = False
        while not done:
            if model is not None:
                action = int(model.predict(obs, action_masks=env.action_masks(), deterministic=True)[0])
            elif policy=='adaptive_rule':
                action = rule(env)
            else:
                fields = {'cleanser_only': FIELDS[:4], 'fixed_all': FIELDS, 'fitted_fixed': fixed_order}[policy]
                action = next((FIELDS.index(f) for f in fields if f in env.candidates), FINISH)
            obs, _, done, _, _ = env.step(action)
        expected = {} if case['safety'] else snapshot(case['truth'])[0]
        actual = env.outcomes.copy()
        if policy=='cleanser_only':
            actual = {k:v for k,v in actual.items() if k.startswith('B-C')}
        assert len(env.trace) == len(set(k for k,_ in env.trace)) <= BUDGET
        assert not case['safety'] or not env.trace and not actual
        rows.append(dict(family=case['family'], view=case['view'], safety=case['safety'],
                         initial=case['initial'], truth=case['truth'], questions=env.trace,
                         expected=expected, actual=actual))
    return rows


def summarize(rows):
    counts = Counter()
    cards = {k:Counter() for k in CARDS}
    for r in rows:
        counts['questions'] += len(r['questions'])
        counts['exact'] += r['actual']==r['expected']
        counts['safety_holds'] += r['safety']
        for k in CARDS:
            got, wanted = r['actual'].get(k), r['expected'].get(k)
            cards[k]['available'] += wanted is not None
            cards[k]['matched'] += got is not None and got==wanted
            counts['wrong'] += got is not None and got!=wanted
    return dict(cases=len(rows), **counts, cards=cards,
                available=sum(c['available'] for c in cards.values()),
                matched=sum(c['matched'] for c in cards.values()))


def verify_task():
    for f in FIELDS:
        assert ENGINE.variables[f]['consumer_question_allowed']
    blank = dict()
    _, open_fields = snapshot(blank)
    assert set(open_fields['sun.coverage_gaps'])=={'B-M03','B-P02'}
    reveal(blank, 'cleansing.target_load', 'heavy_sweat')
    assert blank['sun.sweat']=='yes'
    reveal(blank, 'sun.reapplication', 'none')
    confirmed, remaining = snapshot(blank)
    assert 'B-C05' in confirmed and 'B-P03' in confirmed and 'sun.sweat' not in remaining
    for gap in DOMAINS['sun.coverage_gaps']:
        done, _ = snapshot({'sun.coverage_gaps':gap})
        if gap=='intentional_exposed_gaps':
            assert 'B-P02' in done
        if gap=='moisturizing_amount_insufficient_for_protection':
            assert 'B-M03' in done
    for dry, expected in [('persistent','difference'), ('none',None)]:
        done, _ = snapshot({'moisturizing.after_wash_delay':'until_completely_dry','skin.dryness':dry})
        assert (SIGNATURES[done['B-M01']][0] if 'B-M01' in done else None)==expected


def paired_examples(order, policy):
    # Diagnostic perturbations, reported separately from the frozen test score.
    truth = {f:values[0] for f,values in DOMAINS.items()}
    truth.update({'cleansing.target_load':'heavy_sweat', 'sun.sweat':'yes',
                  'skin.dryness':'persistent', 'moisturizing.after_wash_delay':'until_completely_dry'})
    examples = {}
    for field, alternative in [('sun.reapplication','matched_to_exposure_and_label'),
                               ('moisturizing.after_wash_delay','prompt_while_slightly_damp')]:
        initial = {f:v for f,v in truth.items() if f not in (field, 'sun.sweat')}
        reveal(initial, 'cleansing.target_load', truth['cleansing.target_load'])
        pair = [dict(family='paired', view=field, initial=initial, truth={**truth, field:value}, safety=False)
                for value in (truth[field], alternative)]
        rows = run(JointRoutine(pair), 'ppo-0', order, policy)
        changed = {k for k in CARDS if rows[0]['actual'].get(k)!=rows[1]['actual'].get(k)}
        expected_card = 'B-P03' if field=='sun.reapplication' else 'B-M01'
        assert changed == {expected_card} and all(row['questions']==[(field,row['truth'][field])] for row in rows)
        examples[field] = rows
    return examples


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--models', type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    args.models.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(1)
    verify_task()
    data = cases()
    assert {r['family'] for r in data['train']}.isdisjoint(r['family'] for r in data['test'])
    train, test = JointRoutine(data['train']), JointRoutine(data['test'])
    fixed_order = fit_fixed(train.rows)
    policies = {p:None for p in ('cleanser_only','fixed_all','fitted_fixed','adaptive_rule')}
    for seed in SEEDS:
        model = MaskablePPO('MlpPolicy', train, device='cpu', seed=seed, n_steps=128, batch_size=64,
                            n_epochs=5, policy_kwargs={'net_arch':[32,32]}, verbose=0)
        model.learn(8192)
        path = args.models/f'ppo-{seed}'
        model.save(path)
        policies[f'ppo-{seed}'] = MaskablePPO.load(path, device='cpu')
    bounds = [ceiling(row) for row in test.rows]
    summary = {}
    with gzip.open(args.output/'traces.jsonl.gz','wt',encoding='utf-8') as f:
        for name, model in policies.items():
            rows = run(test, name, fixed_order, model)
            summary[name] = summarize(rows)
            for row, bound in zip(rows, bounds):
                assert len(row['actual']) <= bound and all(row['expected'].get(k)==v for k,v in row['actual'].items())
                row['reachable_with_hindsight'] = bound
                f.write(json.dumps(dict(policy=name, **row), ensure_ascii=False)+'\n')
    out = dict(budget=BUDGET, train_cases=len(train.rows), test_cases=len(test.rows),
               seeds=SEEDS, steps_per_seed=8192, kb_sha256=ENGINE.sha, targets=TARGETS,
               fitted_fixed_order=fixed_order, max_reachable_cards=sum(bounds),
               max_exact_cases=sum(n==len(r['expected']) for n,r in zip(bounds, rows)),
               paired_examples=paired_examples(fixed_order, policies['ppo-0']),
               results=summary, outcomes=SIGNATURES)
    (args.output/'results.json').write_text(json.dumps(out, ensure_ascii=False, indent=2)+'\n')
    for k,v in summary.items():
        print(k, {a:b for a,b in v.items() if a!='cards'}, flush=True)


if __name__ == '__main__':
    main()
