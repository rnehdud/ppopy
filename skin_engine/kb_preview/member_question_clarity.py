"""One fact per answer; old combined answers never acquire a new meaning.

Only v11 sessions use this adapter. Two current explicit answers are required
before synthesizing the legacy planner's ordinary-use guard. Prior safety facts
are confirmation prompts, never seeds that silently establish current safety.
"""
from copy import deepcopy

from ..config_loader import load
from ..dev_afa.decision import observation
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
