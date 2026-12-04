"""Development question acquisition contracts. Counterfactuals never enter user state.

Compare actual KB outputs for the finite UI answers, rather than asking every
unknown field. These are software decision differences, not clinical probabilities.
"""
from copy import deepcopy
import json
from pathlib import Path
from .app_bridge import digest

VERSION = 'kb-question-contracts-2-action-differences'
NONANSWERS = {'unknown', 'skipped', 'conflicting', 'unassigned'}

def signature(result, uid, cards=None):
    # Comparison labels alone are internal bookkeeping, not a reason to ask a
    # participant anything. Compare the actual scoped advice and action instead.
    return [list(v) for v in sorted({(x['card_id'], x['text'], x.get('action', ''))
                   for x in result['results']
                   if (uid is None or uid in x['scope']) and
                   (not cards or x['card_id'] in cards)})]

def answered(doc, path):
    bits = path.split('.', 2)
    if bits[0] == 'observations':
        if bits[1]=='routine~face':return bits[2] in doc.get('routine_observations',{})
        return bits[2] in doc.get('app_observations', {}).get(bits[1], {})
    if bits[0] == 'uses':
        rid, session = bits[1].split('~')
        row = next(r for r in doc['rows'] if r['id'] == rid)
        return bits[2] in row.get('answers', {}) or bits[2] in row.get('event_answers', {}).get(session, {})
    return False

def rank(question, context):
    """Ordinal acquisition priority, not an ingredient/effect/safety score."""
    policy=json.loads(Path(__file__).with_name('dialogue_policy.json').read_text())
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
    outcome_signature=signature
    behavioral=doc.get('behavior_guidance_version')
    if behavioral is not None:
        from .behavior_guidance import SUPPORTED,signature as behavior_signature
        if behavioral not in SUPPORTED:raise ValueError('Original behavior guidance version required')
        outcome_signature=behavior_signature
    r = deepcopy(result); audit = []; retained = []
    candidates = r['questions']
    for omission in r.get('question_acquisition_omissions',[]):
        audit.append({'path':omission['path'],'disposition':'omit','reason':omission['reason'],
                      'kb_ids':[omission['card_id']],'counterfactuals':[]})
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
                    'outcome_basis': 'scoped_advice_text_and_action_not_comparison_label',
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
        if behavioral=='poppy-behavior-guidance-v2' and path.startswith('uses.') and path.endswith('.discomfort'):
            contract.update(disposition='omit',reason='unattributed_global_discomfort_not_product_causality')
        elif dryness_resolved:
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
                outcome = outcome_signature(evaluated, uid, q.get('card_ids'))
                contract['counterfactuals'].append({'answer': value, 'outcomes': outcome})
            outcomes = contract['counterfactuals']
            variants = {digest(x['outcomes']) for x in outcomes}
            if behavioral is not None and len(variants)<2:
                from .behavior_guidance import followup_outcomes
                reachable=followup_outcomes(bridge,doc,q)
                if reachable is not None:
                    outcomes=contract['counterfactuals']=reachable
                    variants={digest(x['outcomes']) for x in outcomes}
                    contract['dependent_question_depth']=1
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
        if behavioral is not None:
            contract['outcome_basis']='structured_behavior_or_existing_safety_actions_not_prose'
        audit.append(contract)
    retained.sort(key=lambda q: (q.get('acquisition_priority', 9), q['path']))
    r['questions'] = retained
    r['question_policy'] = {'version': VERSION, 'audit': audit,
                            'method': 'finite_answer_actual_engine_counterfactuals',
                            'counterfactuals_are_user_facts': False}
    return r
