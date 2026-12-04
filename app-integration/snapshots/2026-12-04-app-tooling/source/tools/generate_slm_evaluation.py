"""Generate fresh, paired synthetic reviews through the current isolated AFA runtime."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
from hashlib import sha256
from pathlib import Path
from random import Random

import generate_routine_sessions as legacy
import generate_routine_v3 as previous
from skin_engine.kb_preview import field_context, member_afa, member_slm_request, recommendation_plan

COUNTS = {'cleanser': (60, 30, 10), 'dry_wash': (72, 36, 12),
          'moisturizer': (72, 36, 12), 'retinoid': (72, 36, 12),
          'exfoliant': (72, 36, 12), 'recent_change': (60, 30, 10),
          'layering': (60, 30, 10), 'sun_exposure': (60, 30, 10),
          'sun_removal': (72, 36, 12)}


def scenario_signature(request):
    """Ignore names, IDs, nonanswers and redundant selectors across partitions."""
    context = request['context']
    products = {p['product_id']:p for p in request['product_evidence']}
    shape = [(products[r['product_id']]['category'], sorted(products[r['product_id']].get('care_roles', [])),
              r['period_orders'], r.get('weekly_plan')) for r in context['routine_configuration']]
    answers = {k:f['raw_value'] for k,f in context['scoped_answers'].items()
               if f['state'] == 'known' and 'actual_use' not in k
               and not k.startswith(('removal_label', 'routine.review_focus', 'routine.review_use'))}
    return sha256(json.dumps([shape,answers],sort_keys=True).encode()).hexdigest()


def portfolio(topic, index, invariant):
    n = 1000 + index
    value, period = previous.layout(topic, n)
    cat = legacy.BRIDGE.engine.catalog
    rng = Random(f'research-eval-42/{topic}/{index}')
    if topic == 'sun_removal':
        foam = rng.choice([p for p in legacy.POOLS['cleanser']
                           if any(token in cat[p]['name'].replace(' ', '') for token in ('클렌징폼', '폼클렌저', '폼클렌징'))
                           and not legacy.SPECIAL_USE.search(cat[p]['name'])])
        value['periods']['pm'] = [foam] + [p for p in value['periods']['pm'] if cat[p]['category'] != 'cleanser']
        if foam not in {p['id'] for p in value['products']}:
            value['products'].append(dict(id=foam, name=cat[foam]['name'], frequency='7', match_source='catalog'))
    value['weekly_plans'] = {}
    for product in value['products']:
        pid = product['id']
        slots = [s for s, ids in value['periods'].items() if pid in ids]
        if not slots:
            product['frequency'] = '0'
            continue
        count = max(2 if invariant else 1, int(product['frequency']))
        included = [3, 4] if invariant else [3]
        days = sorted(included + rng.sample([d for d in range(1, 8) if d not in included], count - len(included)))
        product['frequency'] = str(count)
        value['weekly_plans'][pid] = {'mode': 'daily' if count == 7 else 'weekdays',
                                     'am': days if 'am' in slots else [], 'pm': days if 'pm' in slots else []}
    value['morning_water_only'] = not any(cat[p]['category'] == 'cleanser' for p in value['periods']['am'])
    return value, period


def scenario(topic, index, period, changed):
    concern, script = previous.scenario(topic, 1000 + index, 0, period)
    script.update({'routine.weekly_moisturizer_use': 'not_daily' if index % 5 == 0 else 'always',
                   'method.friction': 'gentle', 'method.drying': 'pat_gently',
                   'context.product_discomfort': 'ordinary', 'actual_use': 'yes'})
    if topic == 'cleanser':
        script['method.friction'] = 'gentle' if changed else 'strong'
    elif topic == 'dry_wash':
        script['wash_method'] = 'gentle' if changed else ('towel', 'hot', 'rub', 'delay')[index % 4]
    elif topic == 'moisturizer':
        script.update({'moisturizing.after_wash_delay': 'prompt_while_slightly_damp' if changed else 'until_completely_dry',
                       'moisturizing.comfort': 'comfortable', 'skin.dryness': 'persistent'})
    elif topic in ('retinoid', 'exfoliant'):
        script['dryness_application_response'] = 'irritated' if changed else 'comfortable'
    elif topic == 'layering':
        script.update(dryness_product='sequence', layered_pair='no' if changed else 'yes',
                      dryness_application_response='tight')
    elif topic == 'recent_change':
        script.update(breakout_focus='new', product_comfort='no' if changed else 'yes')
    elif topic == 'sun_exposure':
        script.update({'sun.outdoor_time': 'prolonged', 'sun.reapplication': 'applied_again' if changed else 'none',
                       'sun.contact_event': 'none'})
    elif topic == 'sun_removal':
        script['removal_method'] = 'water_rinse' if changed else 'foam'
    # Single cases include legitimate safety and missing-answer holds. The paired
    # strata keep their single authored intervention so its effect is measurable.
    local = index % 1000
    _, response_pairs, stable_pairs = COUNTS[topic]
    if local >= response_pairs + stable_pairs:
        if topic in ('retinoid', 'exfoliant') and local % 4 in (0, 1):
            script['dryness_application_response'] = 'worsening' if local % 4 == 0 else 'individual'
        elif topic == 'moisturizer' and local % 6 == 1:
            script['moisturizing.after_wash_delay'] = 'unknown'
        elif topic == 'dry_wash' and local % 6 == 1:
            script['wash_method'] = 'unknown'
        elif topic == 'recent_change' and local % 5 == 0:
            script['context.product_discomfort'] = 'exception'
    return concern, script


def answer(question, topic, period, script):
    path, options = question['path'], question['options']
    if path == 'routine.review_focus':
        value = {'cleanser': 'cleansing', 'moisturizer': 'moisture',
                 'sun_exposure': 'sun', 'sun_removal': 'removal'}[topic]
    elif path.startswith('routine.review_use:'):
        value = 'r1~' + period
    elif path.endswith('skin.dryness_use_change'):
        value = 'same'
    else:
        value = legacy.choose(path, options, script)
    if value not in options:
        raise ValueError(f'Unsupported authored answer {path}={value}, available={options}')
    return value


def replay(topic, index, suffix, portfolio_value, period, *, changed=False, day='2026-12-02'):
    concern, script = scenario(topic, index, period, changed)
    ctx = dict(population='adult', goal='review', concern='other' if concern == 'recent_breakout' else concern,
               discomfort='current' if topic == 'recent_change' else 'none')
    env = dict(revision=1, portfolio=deepcopy(portfolio_value))
    bridge = legacy.BRIDGE
    doc = bridge.confirm_member_context(bridge.from_portfolio(env, date_key=day), ctx)
    version = member_afa.CARE_ADAPTIVE_VERSION
    member_afa.begin(doc, datetime.fromisoformat(day).replace(tzinfo=timezone.utc), concern,
                     bridge=bridge, policy_version=version)
    recommendation_plan.enable_new_review(doc['afa_review'])
    field_context.enable(doc, env)
    transcript = []
    while True:
        turn = member_afa.assess(bridge, doc)
        if not turn['questions']:
            break
        question, = turn['questions']
        chosen = answer(question, topic, period, script)
        assert len(transcript) < 25 and question['path'] not in {q['id'] for q in transcript}
        transcript.append(dict(id=question['path'], question=question['text'], choices=question['labels'], answer=chosen))
        doc = member_afa.edit(bridge, deepcopy(turn['input']), question['path'], chosen)
    saved = json.loads(turn['afa_display'])
    request = member_slm_request.from_saved_result(saved, turn['answer_controls'])
    fid = f'eval20261202-{topic}-{index:03}'
    return dict(case_id=f'{fid}-{suffix}', family=fid, topic=topic,
                source=dict(portfolio=portfolio_value, context=ctx, concern=concern, day=day,
                            policy=version, questions=transcript), request=request,
                provenance=dict(synthetic_user=True, synthetic_weekdays=True, generator_seed=42,
                                focused_current_afa=True),
                afa_audit={key: saved['recommendation_plan'].get(key) for key in ('judgment','termination','unresolved')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--pilot', action='store_true')
    parser.add_argument('--protected-signatures', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    legacy.initialize(args.runtime)
    seen = set(json.loads(args.protected_signatures.read_text())) if args.protected_signatures else set()
    for topic, (base_count, response_pairs, stable_pairs) in COUNTS.items():
        indices = [0, response_pairs, response_pairs + stable_pairs] if args.pilot else range(base_count)
        for index in indices:
            path = args.out / f'{topic}-{index:03}.jsonl'
            if path.exists():
                seen.update(scenario_signature(json.loads(line)['request']) for line in path.open())
                continue
            invariant = response_pairs <= index < response_pairs + stable_pairs
            pair_kind = 'invariance' if invariant else 'sensitivity' if index < response_pairs else 'single'
            for attempt in range(100):
                candidate = index + 1000 * attempt
                p, period = portfolio(topic, candidate, invariant)
                rows = [replay(topic, candidate, 'a', p, period)]
                if pair_kind != 'single':
                    rows.append(replay(topic, candidate, 'b', p, period, changed=not invariant,
                                       day='2026-12-03' if invariant else '2026-12-02'))
                answers = [{q['id']:q['answer'] for q in r['source']['questions']} for r in rows]
                if pair_kind == 'sensitivity' and answers[0] == answers[1]:
                    continue
                if pair_kind == 'invariance' and answers[0] != answers[1]:
                    continue
                signatures = {scenario_signature(r['request']) for r in rows}
                if signatures & seen:
                    continue
                break
            else:
                raise ValueError(f'Cannot author valid contrast: {topic}/{index}')
            for row in rows:
                row['pair_kind'] = pair_kind
                suffix = row['case_id'].rsplit('-',1)[1]
                row['family'] = f'eval20261202-{topic}-{index:03}'
                row['case_id'] = row['family'] + '-' + suffix
                row['provenance'].update(candidate_index=candidate, input_only_resamples=attempt)
            seen.update(signatures)
            path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
            print(topic, index, pair_kind, [(len(r['source']['questions']), r['request']['mode']) for r in rows], flush=True)


if __name__ == '__main__':
    main()
