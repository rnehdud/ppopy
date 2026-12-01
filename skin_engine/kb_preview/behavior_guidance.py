"""Versioned consumer behavior layer; original KB and v1 decisions preserved."""
from copy import deepcopy
from . import behavior_guidance_v1 as prior

VERSION='poppy-behavior-guidance-v2'
SUPPORTED=(prior.VERSION,VERSION)
ROUTINE_SCOPE='routine~face'
policy=prior.policy

def version(doc):
    value=doc.get('behavior_guidance_version')
    if value is not None and value not in SUPPORTED:raise ValueError('Original behavior version required')
    return value

def edit_routine(bridge,doc,changes):
    """Routine observations are not observations about a registered cosmetic."""
    d=deepcopy(doc);other={}
    for path,value in changes.items():
        if not path.startswith('observations.'+ROUTINE_SCOPE+'.'):
            other[path]=value;continue
        if version(d)!=VERSION:raise ValueError('Routine observation version required')
        field=path.split('.',2)[2]
        if field not in ('method.friction','method.drying'):raise ValueError('Exact routine observation required')
        allowed=list(bridge.app_policy['fields'][field][1])+['unknown','skipped','conflicting']
        if value not in allowed:raise ValueError('Finite routine observation required')
        before=d.setdefault('routine_observations',{}).get(field)
        bridge.event(d,path,before,value)
        d['routine_observations'][field]=dict(value=value,state={'unknown':'unknown','skipped':'declined','conflicting':'conflicting'}.get(value,'known'),source='user_report',reference=ROUTINE_SCOPE+'@revision:'+str(d['revision']))
    return d,other

def annotate(bridge,doc,out):
    if version(doc)!=VERSION or out['context'].get('concern')!='friction' or out['confirmation_required']:return out
    uses=out['engine_input']['uses']
    if not any(u.get('site')=='face' for u in uses):return out
    if any(q['path'].endswith(('.method.friction','.method.drying','.friction','.action')) for q in out['questions']):return out
    if any('cleanser' in bridge.engine.product(u)['roles'] for u in uses):return out
    from .afa_scope import scoped_request
    facts=deepcopy(doc.get('routine_observations',{}))
    request=scoped_request(facts,['B-C02'],ROUTINE_SCOPE,'face')
    raw=bridge.engine.legacy.evaluate(request)
    for row in raw['results']:
        out['results'].append({**row,'scope':[ROUTINE_SCOPE],'text':row['recommendation_text'],'rule_version':raw['kb_version'],'axis':'routine_method'})
        if row['comparison_status'] in ('aligned','difference'):
            out['guidance'].append(dict(bucket='adjust' if row['comparison_status']=='difference' else 'maintain',text=row['recommendation_text'],rule_ids=['B-C02'],use_ids=[ROUTINE_SCOPE]))
    out['axis_trace'].append(dict(use_id=ROUTINE_SCOPE,axis='routine_method',request=request))
    if not any(r['comparison_status'] in ('difference','exception','conflicting') for r in raw['results']):
        for field in ('method.friction','method.drying'):
            if field in facts:continue
            _,labels=bridge.app_policy['fields'][field]
            text={'method.friction':'세안할 때 얼굴을 어느 정도 힘으로 문지르나요?','method.drying':'세안 후 얼굴의 물기는 어떻게 닦나요?'}[field]
            out['questions'].append(dict(path='observations.'+ROUTINE_SCOPE+'.'+field,text=text,options=list(labels)+['unknown','skipped'],labels={**labels,'unknown':'잘 모르겠어요','skipped':'건너뛰기'},current='unknown',card_ids=['B-C02']))
            break
    return out

def project(result):
    rows=prior.project(result)
    if version(result['input'])!=VERSION:return rows
    facts=result['input'].get('routine_observations',{})
    for card in result['results']:
        if card['scope']!=[ROUTINE_SCOPE] or card['card_id']!='B-C02':continue
        if card['comparison_status'] not in ('aligned','difference'):continue
        for rule in policy()['actions']:
            if rule['card']!='B-C02' or rule['status']!=card['comparison_status']:continue
            if any(facts.get(k,{}).get('state')!='known' or facts[k]['value'] not in vals for k,vals in rule['when'].items()):continue
            rows.append(dict(action_id=rule['id'],bucket='maintain' if rule['status']=='aligned' else 'adjust',action=rule['text'],scope_label='얼굴 세안·물기 닦기',use_ids=[ROUTINE_SCOPE],card_ids=['B-C02'],source_ids=[s['id'] for s in card['sources']],kb_version=card['rule_version'],observations=[dict(field=k,value=facts[k]['value'],reference=facts[k]['reference'],text=rule['observations'][k]) for k in rule['when']]))
            break
    return rows

def signature(result,uid,cards=None):
    if uid!=ROUTINE_SCOPE:return prior.signature(result,uid,cards)
    return [[cid,a['action_id'],''] for a in project(result) if uid in a['use_ids'] for cid in a['card_ids'] if not cards or cid in cards]

followup_outcomes=prior.followup_outcomes
