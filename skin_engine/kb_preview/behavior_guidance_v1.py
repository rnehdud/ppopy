"""Concrete projections of existing KB decisions, never new clinical rules.

The raw cards stay unchanged. Only exact card/status/confirmed-observation
matches receive a concrete action; absent facts never become observations.
"""
from functools import lru_cache
import json
from pathlib import Path

VERSION='poppy-behavior-guidance-v1'


@lru_cache(maxsize=1)
def policy():
    value=json.loads(Path(__file__).with_name('behavior_guidance_v1.json').read_bytes())
    if value['version']!=VERSION or value['research_enabled'] is not False:
        raise ValueError('Exact behavior presentation policy required')
    return value


def project(result):
    """Return scoped actions plus their existing card and explicit observations."""
    uses={u['id']:u for u in result['engine_input']['uses']}
    doc=result['input'];rows=[]
    for card in result['results']:
        if card['comparison_status'] not in ('aligned','difference'):continue
        for uid in card['scope']:
            use=uses.get(uid)
            if use is None or use.get('instruction')=='individual_plan':continue
            if any(r['card_id']==card['card_id'] and uid in r['scope'] and
                   r['comparison_status'] in ('exception','conflicting') for r in result['results']):continue
            facts={}
            for trace in result.get('axis_trace',[]):
                if trace['use_id']==uid:
                    facts.update({k:v for k,v in trace['request']['facts'].items() if v.get('state')=='known'})
            facts.update({k:v for k,v in doc.get('app_observations',{}).get(uid,{}).items() if v.get('state')=='known'})
            for rule in policy()['actions']:
                if rule['card']!=card['card_id'] or rule['status']!=card['comparison_status']:continue
                if any(facts.get(k,{}).get('value') not in values for k,values in rule['when'].items()):continue
                item=dict(action_id=rule['id'],bucket='maintain' if rule['status']=='aligned' else 'adjust',
                          action=rule['text'],observations=[dict(field=k,value=facts[k]['value'],
                          reference=facts[k].get('reference'),text=rule['observations'][k]) for k in rule['when']],
                          use_ids=[uid],card_ids=[card['card_id']],source_ids=[s['id'] for s in card.get('sources',[])],
                          kb_version=card['rule_version'])
                if not any(r['action_id']==item['action_id'] and r['use_ids']==item['use_ids'] for r in rows):rows.append(item)
                break
            for rule in policy().get('use_actions',[]):
                if (rule['card']!=card['card_id'] or rule['status']!=card['comparison_status']
                        or card['text'] not in rule['source_texts']):continue
                if any(use.get(k) not in values for k,values in rule['when'].items()):continue
                item=dict(action_id=rule['id'],bucket='maintain' if rule['status']=='aligned' else 'adjust',
                    action=rule['text'],observations=[dict(field=k,value=use[k],reference=uid+':confirmed_use',
                    text=rule['observations'][k]) for k in rule['when']],use_ids=[uid],card_ids=[card['card_id']],
                    source_ids=[s['id'] for s in card.get('sources',[])],kb_version=card['rule_version'])
                if not any(a['action_id']==item['action_id'] and a['use_ids']==item['use_ids'] for a in rows):rows.append(item)
                break
    return rows


def signature(result,uid,cards=None):
    """Compare actions/safety outcomes, never prose alone or status labels."""
    actions=project(result)
    projected={cid for a in actions if uid is None or uid in a['use_ids'] for cid in a['card_ids']}
    rows={(cid,a['action_id'],'') for a in actions if uid is None or uid in a['use_ids']
          for cid in a['card_ids'] if not cards or cid in cards}
    for r in result['results']:
        cid=r['card_id']
        if cid in projected or (cards and cid not in cards) or (uid is not None and uid not in r['scope']):continue
        # These are the existing engine's structured actions, not inferred from
        # natural-language recommendation text. Unknowns remain unknown.
        types=r.get('action_types')
        if types:rows.add((cid,json.dumps(sorted(set(types))),''))
        elif r.get('action') and r['action']!=cid:rows.add((cid,r['action'],''))
        elif r['comparison_status'] in ('exception','conflicting'):
            rows.add((cid,'review_existing_exception',''))
    return [list(row) for row in sorted(rows)]


def followup_outcomes(bridge,doc,question):
    """One finite dependent question for the existing pilling/mode branch.

    A useful behavior may require two facts jointly. Do not discard the first
    question just because its immediate output is still unknown. Only the
    already generated same-use flow question is explored, with existing finite
    choices; hypothetical facts never enter the real document.
    """
    if doc['context'].get('concern')!='pilling' or not question['path'].endswith('.mode'):return None
    if question.get('card_ids') and 'B-I02' not in question['card_ids']:return None
    cards=['B-I02']
    uid=question['path'].split('.',2)[1];outcomes=[]
    for value in question['options']:
        if value in ('unknown','skipped','conflicting'):continue
        changed=bridge.edit(doc,{question['path']:value});evaluated=bridge.evaluate(changed)
        possible=signature(evaluated,uid,cards);steps=[]
        for q in evaluated['questions']:
            if q['path']!='uses.'+uid+'.flow' or not q.get('options'):continue
            for answer in q['options']:
                if answer in ('unknown','skipped','conflicting'):continue
                terminal=bridge.evaluate(bridge.edit(changed,{q['path']:answer}))
                reached=signature(terminal,uid,cards)
                possible+=reached;steps.append(dict(path=q['path'],answer=answer,outcomes=reached))
        outcomes.append(dict(answer=value,outcomes=[list(x) for x in sorted({tuple(x) for x in possible})],
                             hypothetical_followups=steps))
    return outcomes
