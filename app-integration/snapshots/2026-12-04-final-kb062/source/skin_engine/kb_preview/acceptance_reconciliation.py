"""Current expectations for five historical conflicts, using unchanged input facts."""
from copy import deepcopy
from hashlib import sha256
import json

from ..config_loader import load
from .audit import request
from .engine import PreviewEngine, ROOT


def contract():
    policy = load('kb_acceptance_reconciliation')
    raw = (ROOT / policy['source']).read_bytes()
    if sha256(raw).hexdigest() != policy['source_sha256']:
        raise ValueError('Original acceptance source changed')
    return policy, {s['id']: s for s in json.loads(raw)['acceptance_scenarios']}


def check(expected, output):
    """Exact per-card semantics; a known case ID never exempts a mismatch."""
    failures = []
    cards = {row['card_id']: row for row in output['results']}
    if set(cards) != set(expected['cards']):
        failures.append('card_set')
    if output['aggregate_comparison'] != expected['aggregate_comparison']:
        failures.append('aggregate_comparison')
    for cid, target in expected['cards'].items():
        actual = cards.get(cid, {})
        if actual.get('comparison_status') != target['status']:
            failures.append(cid + ':status')
        if sorted(actual.get('action_types', [])) != sorted(target['actions']):
            failures.append(cid + ':actions')
        if actual.get('automatic_product_replacement') is not False:
            failures.append(cid + ':automatic_product_replacement')
        for field in ('comparison_scope', 'policy_conflicts'):
            if field in target and actual.get(field) != target[field]:
                failures.append(cid + ':' + field)
    return failures


def run():
    policy, source = contract()
    engine = PreviewEngine()
    manufacturing = load('manufacturing_evidence')['ranking_contract']
    # A name-only historical opinion must never be called product evidence.
    # The current policy still permits verified, product-linked capability.
    policy_ok = (manufacturing['manufacturer_name_weight'] == 0
                 and manufacturing['commercial_interest_weight'] == 0
                 and manufacturing['manufacturer_preference_allowed'] is True
                 and manufacturing['preference_basis'] == 'verified_product_or_category_linked_manufacturing_evidence'
                 and manufacturing['unknown_evidence_effect'] == 'unknown_not_inferior_no_penalty'
                 and manufacturing['quality_evidence_may_override_safety'] is False)
    rows = []
    for expected in policy['cases']:
        original = source[expected['revision_of']]
        facts = deepcopy(original['facts'])
        output = engine.evaluate(request(facts, original['card_ids']))
        failures = check(expected, output)
        if facts != original['facts']:
            failures.append('input_mutated')
        if expected['revision_of'] == 'T20' and not policy_ok:
            failures.append('current_manufacturing_policy')
        rendered = json.dumps(output, ensure_ascii=False)
        failures.extend('prohibited:' + text for text in original.get('prohibited_outputs', []) if text in rendered)
        rows.append(dict(id=expected['revision_of'], title=expected['title'], reason=expected['reason'],
                         original_facts=facts, facts_unchanged=True,
                         original_expectation={k:v for k,v in original.items() if k.startswith('expected')},
                         current_expectation=expected, failures=failures, result=output))
    return dict(version=policy['version'], kb_version=engine.kb['metadata']['version'], kb_sha256=engine.sha,
                manufacturing_policy_sha256=sha256((ROOT / policy['manufacturing_policy']).read_bytes()).hexdigest(),
                passed=sum(not r['failures'] for r in rows), total=len(rows), cases=rows)


if __name__ == '__main__':
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(f"Current acceptance: {report['passed']}/{report['total']} ({report['kb_version']})")
    raise SystemExit(0 if report['passed'] == report['total'] else 1)
