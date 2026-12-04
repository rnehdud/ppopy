"""KB B-G01/B-G07 preventive guidance for v15+; historical turns are unchanged."""
from copy import copy
from hashlib import sha256
from pathlib import Path
from ..config_loader import load

POLICY = load('routine_precaution_care')


def contract():
    from .app_bridge import digest
    return digest([POLICY, sha256(Path(__file__).read_bytes()).hexdigest()])


def filtered_environment(env):
    if not env.get('precaution_care'):
        return env
    groups = []
    for judge, base in env['groups']:
        local = copy(judge)
        local.questions = {k:q for k,q in judge.questions.items() if q['field'] not in POLICY['exclude_questions']}
        groups.append((local,base))
    return {**env,'groups':groups}


def guidance(env):
    # Called only after the existing current safety gate. Do not assert that
    # every functional cosmetic irritates, infer certification, or stop treatment.
    def action(key, card, text, product=None):
        evidence=list(env['cards'][card]['evidence']['source_ids'])
        return dict(id=key,card=card,text=text,target=None,
                    fields={'concern':'context.recent_breakout','policy':POLICY['version'],
                            **({'product':product['id'],'version':product.get('version')} if product else {})},
                    evidence=evidence+POLICY['sources'])
    result=[action('precaution_additional_care','B-G07',POLICY['copy']['additional'])]
    owned=env['breakout']['owned'].values()
    active=[(row,p) for row,p in owned if row['schedule'] in ('morning','evening','both')]
    seen=set()
    from ..dev_afa.breakout import label_facts
    for row,p in active:
        if p['id'] in seen:continue
        seen.add(p['id'])
        if label_facts(p)[1]:
            result.append(action('precaution_fragrance','B-G01',p['name']+' · '+POLICY['copy']['fragrance'],p))
    for period in ('morning','evening'):
        categories={p.get('category') or next(iter(p.get('roles',[])),None)
                    for row,p in active if row['schedule'] in (period,'both')}
        if 'moisturizer' in categories and categories.intersection({'toner','serum'}):
            result.append(action('precaution_simplify','B-G07',POLICY['copy']['simplify']))
            break
    return result


def concern_question(env):
    if not env.get('precaution_care') or env.get('care_concern_checked') or env['context'].get('concern') not in ('unknown','skipped'):
        return None
    spec=POLICY['concern_question']
    return dict(id='context.concern',text=spec['text'],choices=dict(spec['choices']),scope=None,cards=['B-G07'])
