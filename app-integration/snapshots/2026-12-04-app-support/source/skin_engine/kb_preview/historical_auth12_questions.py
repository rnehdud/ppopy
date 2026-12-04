"""Development question acquisition contracts. Counterfactuals never enter user state.

Compare actual KB outputs for the finite UI answers, rather than asking every
unknown field. These are software decision differences, not clinical probabilities.
"""
from copy import deepcopy
import json
from pathlib import Path
from .app_bridge import digest

VERSION = 'kb-question-contracts-1'
NONANSWERS = {'unknown', 'skipped', 'conflicting', 'unassigned'}

def signature(result, uid, cards=None):
    return [list(v) for v in sorted({(x['card_id'], x['comparison_status'], x['text'], x.get('action', ''))
                   for x in result['results']
                   if (uid is None or uid in x['scope']) and
                   (not cards or x['card_id'] in cards)})]

def answered(doc, path):
    bits = path.split('.', 2)
    if bits[0] == 'observations':
        return bits[2] in doc.get('app_observations', {}).get(bits[1], {})
    if bits[0] == 'uses':
        rid, session = bits[1].split('~')
        row = next(r for r in doc['rows'] if r['id'] == rid)
        return bits[2] in row.get('answers', {}) or bits[2] in row.get('event_answers', {}).get(session, {})
    return False

def rank(question, context):
    """Ordinal acquisition priority, not an ingredient/effect/safety score."""
    policy=json.loads(Path(__file__).with_name('historical_auth12_policy.json').read_text())
    if policy['production_enabled'] is not False:raise ValueError('Development question policy required')
    priority=policy['priorities']
    field = question['path'].split('.', 2)[-1]
    if context.get('discomfort') == 'current' and field in policy['current_discomfort_fields']:
        return priority['current_discomfort'], 'current_discomfort_scope'
    focus=policy['concern_question_focus'].get(context.get('concern'), [])
    if any(field == f or f.endswith('.') and field.startswith(f) for f in focus):
        return priority['explicit_concern_start'] + next(i for i, f in enumerate(focus) if field == f or f.endswith('.') and field.startswith(f)), 'explicit_user_concern'
    if field == 'sun.outdoor_time':
        return priority['sun_exposure'], 'exposure_before_dependent_sun_questions'
    if field.startswith('sun.'):
        return priority['sun_context'], 'confirmed_exposure_or_application_context'
    if question.get('priority_reason') == '중요한 제품 조합':
        return priority['important_combination'], 'important_combination_context'
    return priority['optional_detail'], 'optional_relevant_detail'


def prepare(bridge, doc, result):
    """Attach reproducible contracts, omit no-effect/answered questions, rank rest.

    No source fact, answer, or KB rule is mutated by counterfactual evaluation.
    Multiple unknown conjuncts may defer a question until an answer can change a
    result; withheld rules remain unknown in the actual result.
    """
    r = deepcopy(result); audit = []; retained = []
    candidates = r['questions']
    for q in r.get('dialogue_deferred_questions', []):
        audit.append({'path': q['path'], 'disposition': 'omit', 'reason': 'outside_current_goal_or_basic_detail',
                      'kb_ids': q.get('card_ids', []), 'counterfactuals': []})
    for q in candidates:
        path = q['path']; bits = path.split('.', 2)
        uid = bits[1] if bits[0] in ('uses', 'observations') else None
        contract = {'path': path, 'purpose': '답변에 따른 KB 비교 변화 확인',
                    'applicability': {'context': r['context'], 'use_id': uid,
                                      'input_hash': digest(doc),
                                      'compiled_dependencies': q.get('decision_dependencies', []),
                                      'observed_facts': next((t['request']['facts'] for t in r.get('axis_trace', []) if t.get('use_id')==uid), {})},
                    'kb_ids': q.get('card_ids', []), 'counterfactuals': [],
                    'omission_conditions': ['already_answered_including_unknown_or_skipped',
                                            'outside_current_goal_or_basic_detail',
                                            'no_distinct_kb_outcome_for_supported_answers']}
        use = next((u for u in r['engine_input']['uses'] if u['id']==uid), {})
        same_context = [t for t in r.get('axis_trace', []) if t['axis']=='moisturizer' and
                        next((u for u in r['engine_input']['uses'] if u['id']==t['use_id']), {}).get('session')==use.get('session') and
                        t['request'].get('body_site')==use.get('site')]
        dryness_resolved = (r['context'].get('concern')=='dryness' and r['context'].get('discomfort')=='none' and
                            bits[0]=='observations' and bits[2].startswith('method.') and same_context and
                            all(t['request']['facts'].get('skin.dryness', {}).get('value')=='none' and
                                t['request']['facts']['skin.dryness']['state']=='known' for t in same_context))
        if dryness_resolved:
            contract.update(disposition='omit', reason='concern_resolved_in_confirmed_same_scope')
        elif answered(doc, path):
            contract.update(disposition='omit', reason='already_answered_including_unknown_or_skipped')
        elif not q.get('options'):
            # Free-form mix-group identity is an explicit unresolved group, not a
            # finite model-selectable question. Keep for the existing manual UI.
            contract.update(disposition='manual', reason='structured_group_identity_needed')
            retained.append(q)
        else:
            for value in q['options']:
                if value in NONANSWERS: continue
                changed = bridge.edit(doc, {path: value})
                evaluated = bridge.evaluate(changed)
                outcome = signature(evaluated, uid, q.get('card_ids'))
                contract['counterfactuals'].append({'answer': value, 'outcomes': outcome})
            outcomes = contract['counterfactuals']
            variants = {digest(x['outcomes']) for x in outcomes}
            all_cards = {x[0] for v in outcomes for x in v['outcomes']}
            changed_cards = {cid for cid in all_cards if len({digest([x for x in v['outcomes'] if x[0] == cid]) for v in outcomes}) > 1}
            contract['kb_ids'] = sorted(changed_cards)
            contract['purpose'] = '답에 따라 달라지는 ' + ', '.join(sorted(changed_cards)) + ' 판단 확인'
            if len(variants) < 2 or not changed_cards:
                contract.update(disposition='omit', reason='no_distinct_kb_outcome_for_supported_answers')
            else:
                priority, reason = rank(q, r['context'])
                contract.update(disposition='ask', reason=reason, priority=priority)
                q.update(card_ids=sorted(changed_cards), question_contract=contract,
                         acquisition_priority=priority)
                retained.append(q)
        audit.append(contract)
    retained.sort(key=lambda q: (q.get('acquisition_priority', 9), q['path']))
    r['questions'] = retained
    r['question_policy'] = {'version': VERSION, 'audit': audit,
                            'method': 'finite_answer_actual_engine_counterfactuals',
                            'counterfactuals_are_user_facts': False}
    return r
