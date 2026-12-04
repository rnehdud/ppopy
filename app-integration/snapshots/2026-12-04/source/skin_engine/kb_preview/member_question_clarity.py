"""One fact per answer; old combined answers never acquire a new meaning.

Only v11 sessions use this adapter. Two current explicit answers are required
before synthesizing the legacy planner's ordinary-use guard. Prior safety facts
are confirmation prompts, never seeds that silently establish current safety.
"""
from copy import deepcopy

from ..config_loader import load
from ..dev_afa.decision import observation
from ..dev_afa.whole import POLICY as PLANNER, select
from . import member_context

POLICY = load('member_question_clarity')
VERSION = POLICY['version']


def pair(key):
    prefix = key.split('|', 1)[0] + '|' if '|' in key else key + ':'
    return [prefix + field for field in POLICY['fields']]


def combined(answers, keys, day):
    facts = [answers.get(key) for key in keys]
    if any(f and f['state'] == 'known' and f['value'] == 'exception' for f in facts):
        value = 'exception'
    elif any(f and f['state'] != 'known' for f in facts):
        value = 'unknown'
    elif all(f and f['state'] == 'known' and f['value'] == 'ordinary' for f in facts):
        value = 'ordinary'
    else:
        return None
    fact = observation(value, 0, at=day)
    fact['reference'] = '+'.join(f['reference'] for f in facts if f)
    return fact


def question(key, scope):
    field = next(f for f in POLICY['fields'] if key.endswith(f))
    return dict(id=key, scope=scope, field=field,
                text=POLICY['questions' if scope else 'global_questions'][field],
                choices=dict(POLICY['choices']))


def remembered(doc):
    return {member_context.remap(doc, i['scope']): i for i in doc['afa_review'].get('memory', {}).get('items', [])
            if i['scope']['field'] in POLICY['fields'] and i['value'] in ('ordinary', 'exception')}


def risk_keys(doc):
    """Reconfirm an identified prior risk in its own product scope."""
    keys = []
    for risk in doc['afa_review'].get('memory', {}).get('risks', []):
        target = risk.get('scope')
        key = member_context.remap(doc, target) if target else None
        if not key or target['field'] not in POLICY['fields']:
            return pair('memory_safety')  # Old combined report stays ambiguous.
        keys.extend(pair(key))
    return list(dict.fromkeys(keys))


def presented(q, doc):
    item = remembered(doc).get(q['id'])
    if item and q['id'] not in doc['afa_review'].get('changed_safety', []):
        return {**q, 'text': POLICY['previous'][q['field']][item['value']] + ' 지금도 같은가요?',
                'choices': dict(POLICY['confirmation_choices'])}
    return q


def walk(env, review, *, doc, prune=False):
    from .member_afa import _control
    answers, reused = member_context.seed(env, review, doc) if 'memory' in review else ({}, [])
    controls, accepted = [], []
    for q, item in reused:
        key = q['id']
        value = review.get('corrections', {}).get(key, item['value'])
        if value not in q['choices']:
            raise ValueError('Invalid remembered answer')
        if key in review.get('corrections', {}):
            answers[key] = observation(value, 0, at=review['day'])
        control = _control(q, env)
        control['text'] = '이전 확인 (' + item['confirmed_at'] + ') · ' + control['text']
        controls.append({**control, 'current': value})

    guards = {base['target'] + '|' + judge.guard: base['target'] for judge, base in env['groups']}
    guards['safety'] = None
    registry = {k: question(k, scope) for guard, scope in guards.items() for k in pair(guard)}
    registry.update({k: question(k, None) for k in pair('memory_safety')})
    memory_keys = risk_keys(doc)
    habits = member_context.habit_questions(env)

    def hold(q=None):
        return dict(question=q, decisions=[], withheld=[POLICY['hold']], policy=PLANNER['version'],
                    kind='ASK' if q else 'ABSTAIN')

    def next_step():
        remaining = max(0, PLANNER['budget'] - len(accepted))
        if review.get('memory', {}).get('risks'):
            keys = memory_keys
            fact = combined(answers, keys, review['day'])
            if fact is None:
                return hold(registry[next(k for k in keys if k not in answers)] if remaining else None)
            if fact['state'] != 'known' or fact['value'] != 'ordinary':
                return hold()
        projected = dict(answers)
        for guard in guards:
            fact = combined(answers, pair(guard), review['day'])
            if fact:
                projected[guard] = fact
        result = select(env, projected, remaining)
        q = result['question']
        if q and q['id'] in guards:
            keys = pair(q['id'])
            # An unavailable answer must not be asked again or mean "no".
            if combined(answers, keys, review['day']) is not None:
                return hold()
            result = {**result, 'question': registry[next(k for k in keys if k not in answers)]}
        return result

    for key, value in review['history']:
        current = next_step()['question']
        q = current
        # Preserve independently answered facts when a correction changes order.
        if not q or q['id'] != key:
            q = habits.get(key) or registry.get(key)
        if not q or value not in q['choices'] or key in answers:
            if prune:
                continue
            raise ValueError('Answer is outside the offered v11 path')
        answers[key] = observation(value, len(answers) + 1, at=review['day'])
        controls.append({**_control(q, env), 'current': value})
        accepted.append([key, value])
    result = next_step()
    if result['question'] and result['question']['id'] in registry:
        result['question'] = presented(result['question'], doc)
    return result, controls, accepted


def edit(bridge, original, key, value):
    from .member_afa import _environment
    doc = deepcopy(original)
    review = doc['afa_review']
    result, controls, _ = walk(_environment(bridge, doc), review, doc=doc)
    prior = next((c for c in controls if c['path'] == key), None)
    q = result['question']
    if key in ('context.discomfort', 'context.concern'):
        field = key.split('.')[1]
        if value not in bridge.context_options[field] and not (field == 'concern' and value == 'recent_breakout'):
            raise ValueError('Invalid current context answer')
        doc = bridge.edit(doc, {key: 'other' if value == 'recent_breakout' else value})
        review = doc['afa_review']
        if field == 'concern':
            review['recent_change_concern'] = value == 'recent_breakout'
    else:
        if prior:
            if value not in prior['options']:
                raise ValueError('Invalid answer correction')
        elif not q or q['id'] != key or value not in q['choices']:
            raise ValueError('Answer was not offered')
        if value == 'changed':
            review.setdefault('changed_safety', []).append(key)
            return doc
        if value == 'same':
            value = remembered(doc)[key]['value']
        if any(c['path'] == key for c in controls) and key in review.get('corrections', {}):
            review['corrections'][key] = value
        elif any(item[0] == key for item in review['history']):
            review['history'] = [[k, value if k == key else v] for k, v in review['history']]
        elif prior:
            review.setdefault('corrections', {})[key] = value
        else:
            review['history'].append([key, value])
    _, _, review['history'] = walk(_environment(bridge, doc), review, doc=doc, prune=True)
    vals = dict(review['history'])
    # Only both explicit current global confirmations resolve old ambiguous risk.
    review['memory_safety'] = 'ordinary' if all(vals.get(k) == 'ordinary' for k in pair('memory_safety')) else None
    return doc
