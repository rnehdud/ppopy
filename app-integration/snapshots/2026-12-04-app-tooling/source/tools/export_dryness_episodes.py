"""Replay the development family on the member runtime with its field-context adapter."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from skin_engine.kb_preview import member_afa, recommendation_plan
from skin_engine.kb_preview.release_catalog import PopulationScopedReleaseBridge
from skin_engine.member_sheet_catalog import connect


def replay(bridge, family, case, version):
    from skin_engine.kb_preview import field_context, member_slm_request

    routine = family['routine_variants'][case['routine_variant']] if 'routine_variant' in case else family
    products = [dict(id=pid, name=bridge.engine.catalog[pid]['name'], frequency=freq, match_source='catalog')
                for pid, freq in zip(family['product_ids'], routine['frequency'], strict=True)]
    portfolio = dict(version='1.3.0', products=products, periods=routine['periods'],
                     weekly_plans={}, morning_water_only=family['morning_water_only'])
    envelope = dict(revision=1, portfolio=portfolio)
    day = family['day']
    doc = bridge.confirm_member_context(bridge.from_portfolio(envelope, date_key=day),
              dict(population='adult', goal='review', concern='dryness', discomfort=case['discomfort']))
    member_afa.begin(doc, datetime.fromisoformat(day).replace(tzinfo=timezone.utc), 'dryness',
                     bridge=bridge, policy_version=version)
    recommendation_plan.enable_new_review(doc['afa_review'])
    field_context.enable(doc, envelope)
    turns = []
    for key, answer in case['answers']:
        turn = member_afa.assess(bridge, doc)
        question, = turn['questions']
        if question['path'] != key or answer not in question['options']:
            raise ValueError(f"{case['id']}: unexpected turn {question['path']} (expected {key}={answer})")
        turns.append({'id': key, 'question': question['text'], 'answer': answer, 'label': question['labels'][answer]})
        doc = member_afa.edit(bridge, turn['input'], key, answer)
    final = member_afa.assess(bridge, doc)
    if final['questions']:
        raise ValueError(f"{case['id']}: did not reach a terminal result")
    result = json.loads(final['afa_display'])
    from skin_engine.kb_preview.member_afa_public import display_view
    actions = [[a['action_id'], a['use_ids']] for a in result['behavior_guidance']['actions']]
    core = display_view(result)['recommendation']['core']['items']
    public = [[a['action_id'], [u['id'] for u in a['target']]] for a in core]
    if actions != case['expected_actions'] or public != actions:
        raise ValueError(f"{case['id']}: unexpected guidance {actions}")
    request = member_slm_request.from_saved_result(result, final['answer_controls'])
    rows = request['context']['routine_configuration']
    if [r['product_id'] for r in rows] != family['product_ids'] or [r['frequency'] for r in rows] != routine['frequency']:
        raise ValueError('Full catalog routine and original frequency required')
    for source, period in [('am', 'morning'), ('pm', 'evening')]:
        actual = sorted((r['period_orders'][period], r['product_id']) for r in rows if period in r['period_orders'])
        if [pid for _, pid in actual] != routine['periods'][source]:
            raise ValueError('Routine order changed during projection')
    details = request['context']['scoped_answers']
    if any(details[k]['raw_value'] != v or details[k]['answer_label'] != t['label']
           for t, (k, v) in zip(turns, case['answers'], strict=True)):
        raise ValueError('An offered answer was lost during projection')
    return dict(case_id=case['id'], family=family['family'], split=family['split'], turns=turns,
                request=request, actions=actions, stop_reason=request['context']['stop_reason'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenarios', type=Path)
    parser.add_argument('--catalog-root', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    family = json.loads(args.scenarios.read_text())
    bridge = connect(PopulationScopedReleaseBridge.from_package_resources(args.catalog_root))
    if {pid: bridge.engine.catalog[pid]['version'] for pid in family['product_ids']} != family['product_versions']:
        raise ValueError('Pinned synthetic catalog versions required')
    data = []
    for case in family['cases']:
        stable, adaptive = [replay(bridge, family, case, v) for v in (member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION)]
        if stable['turns'] != adaptive['turns'] or stable['actions'] != adaptive['actions']:
            raise ValueError(f"Different member policy outcomes: {case['id']}")
        data.append(json.dumps(adaptive, ensure_ascii=False, separators=(',', ':')))
    args.out.write_text('\n'.join(data) + '\n')
    print(f'{len(data)} synthetic sessions replayed on each member policy')


if __name__ == '__main__':
    main()
