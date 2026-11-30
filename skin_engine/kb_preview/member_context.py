from ..config_loader import load
from .app_bridge import digest

POLICY = load("member_context_reuse")
VERSION = POLICY["version"]


def scope(doc, key):
    if '|' not in key:
        return None
    uid, field = key.split('|', 1)
    rid, period = uid.rsplit('~', 1)
    row = next((r for r in doc['rows'] if r['id'] == rid), None)
    if row is None or period not in ('morning', 'evening'):
        return None
    slots = {'morning':['morning'], 'evening':['evening'], 'both':['morning','evening']}.get(row['schedule'], [])
    if period not in slots:
        return None
    return dict(product_id=row['product_id'], product_version=doc['product_versions'].get(row['product_id']),
                period=period, site=row['site'], frequency=row['frequency'], field=field)


def remap(doc, target):
    for row in doc['rows']:
        key = row['id'] + '~' + target['period'] + '|' + target['field']
        if scope(doc, key) == target:
            return key
    return None


def seed(env, review, doc):
    """Create zero-cost AFA inputs and editable controls from eligible facts."""
    from ..dev_afa.decision import observation
    if review['memory'].get('version') != VERSION:
        raise ValueError('Unsupported remembered context policy')
    registry = {base['target']+'|'+q['field']: {**q, 'id':base['target']+'|'+q['field'], 'scope':base['target']}
                for judge, base in env['groups'] for q in judge.questions.values()}
    answers, reused = {}, []
    for item in review.get('memory', {}).get('items', []):
        key = remap(doc, item['scope'])
        q = registry.get(key)
        if not q or item['value'] not in q['choices']:
            continue
        obs = observation(item['value'], 0, at=item['confirmed_at'])
        obs['reference'] = item['source']['operation_ref'] + ':' + digest(item['scope'])
        answers[key] = obs
        reused.append((q, item))
    return answers, reused
