"""Conservative local care guidance; no diagnosis, functional-label or culprit inference."""
from skin_engine.dev_afa.v5_policy import Question, Target, Snapshot

from pathlib import Path
import json

CARE = json.loads((Path(__file__).resolve().parents[1] / 'skin_engine/config/team_preview_catalog_care.json').read_bytes())
if CARE['production_enabled'] is not False:
    raise ValueError('Catalog care is a development preview')
TESTING, SIMPLE = CARE['sources']['reaction'], CARE['sources']['simple_care']
CARE_VERSION, STATE = CARE['version'], CARE['skin_state']
TROUBLED = {'bumps','irritated'}


def value(answers,key):
    fact=answers.get(key,{})
    return fact.get('value') if fact.get('state')=='known' else fact.get('state')


def gate(env,answers,versions,safety_spec):
    """Only actual-catalog test sessions ask state; fixture tests keep their context."""
    if not env['preview_doc'].get('preview_catalog'):
        return None,False
    view=Snapshot({}, {},versions=versions)
    def ask(key,spec):
        current=value(answers,key)
        view.questions[key]=Question(key,spec['text'],spec['choices'],1,eligible=key not in answers,source=CARE_VERSION)
        view.targets[key]=Target(key,(key,) if current is None else (), 'UNRESOLVED' if current is None else 'APPLICABLE',tier=0)
        return current
    state=ask('preview.skin_state',STATE)
    if state is None:
        return view,True
    if state in TROUBLED:
        safety=ask('safety',safety_spec)
        if safety!='ordinary':
            if safety=='worsening':
                view.global_safety_rule='existing_worsening_safety_rule'
                view.withheld=['지금은 제품을 바꾸기보다 피부과에 상담해 주세요. 통증이 심하거나 계속 악화되는 상태의 제품 조정은 여기서 진행하지 않아요.']
            elif safety is not None:
                view.targets['safety']=Target('safety',status='DEFERRED',tier=0)
                view.withheld=['통증이나 악화 여부가 확인되지 않아 제품별 변경을 보류해요.']
            return view,True
    return view,False


def add_care(env,answers,view,guarded,selected,ask,discomfort_field):
    if not env['preview_doc'].get('preview_catalog'):
        return
    troubled=value(answers,'preview.skin_state') in TROUBLED
    rows=env['plan_uses']
    def add(key,text,target,evidence):
        view.actions.append({'id':key,'text':text,'target':target,'card':'preview:'+CARE_VERSION,
            'fields':{'state':'preview.skin_state','basis':CARE_VERSION},'evidence':[evidence]})
    if troubled:
        add("precaution_additional_care",CARE["copy"]["additional"],None,"https://www.aad.org/public/everyday-care/skin-care-secrets/anti-aging/retinoid-retinol")
    for uid in sorted(selected):
        use,p=rows[uid]
        if uid in env['exceptions'] or uid in env['blocked']:
            continue
        if value(answers,uid+'|'+discomfort_field)=='exception':
            text='따갑거나 아픈 부위에는 이 제품 사용을 잠시 쉬어 보세요. 불편이 계속되면 피부과에 상담해 주세요.'
            if 'sunscreen' in p['roles']:
                text+=' 그동안 모자·그늘 등으로 자외선 보호를 이어가세요.'
            add('pause_uncomfortable_cosmetic',text,uid,TESTING)
        fragrance=p.get('facts',{}).get('product.fragrance',{})
        if (troubled and fragrance.get('state')=='known' and fragrance.get('value')=='declared_present'
                and fragrance.get('reference') and fragrance.get('derivation',{}).get('validator_passed')):
            add('prefer_fragrance_free', CARE['copy']['fragrance_precaution'],uid,CARE['sources']['fragrance'])
    if not troubled or env['preview_goal'] not in ('review','detail'):
        return
    for period in ('morning','evening'):
        label={'morning':'아침','evening':'저녁'}[period]
        period_ids=[uid for uid in sorted(selected) if rows[uid][0]['session']==period]
        creams=[uid for uid in period_ids if rows[uid][1].get('display_category') in ('cream','lotion')]
        optional=[uid for uid in period_ids if rows[uid][1].get('category') in ('toner','serum')]
        if len(creams)!=1 or not optional:
            continue
        relevant=creams+optional
        if not all(guarded.get(uid) for uid in relevant):
            view.withheld.append('보습 단계를 줄인 조합은 제품별 불편 여부가 확인된 뒤 제안할 수 있어요.')
            continue
        cream=creams[0]
        if any(a['id']=='prefer_fragrance_free' and a.get('target')==cream for a in view.actions):
            view.withheld.append(label+' 보습제에 향료가 확인되어 이 제품만 남기는 조합은 제안하지 않았어요. 편안하게 쓸 수 있는 무향료 보습 대안을 먼저 확인해 주세요.')
            continue
        retained={'cream_only':[cream]}
        fragrance_scopes={a.get('target') for a in view.actions if a['id']=='prefer_fragrance_free'}
        if any(rows[uid][1].get('category')=='toner' for uid in optional):
            for uid in optional:
                if rows[uid][1].get('category')=='serum' and uid not in fragrance_scopes:
                    retained[uid]=[uid,cream]
        choices={key:' + '.join(rows[uid][1]['name'] for uid in ids) for key,ids in retained.items()}
        chosen=ask('preview.sufficient:'+period,{'text':label+' 보습 단계를 줄여 썼을 때도 건조하거나 불편하지 않았던 조합이 있나요?',
            'choices':{**choices,'not_tried':'줄여 써본 적이 없어요','uncomfortable':'줄이면 건조하거나 불편해요',
                       'unknown':'잘 모르겠어요','skipped':'건너뛰기'}},tier=1)
        if chosen in retained:
            keep=retained[chosen];removed=[uid for uid in relevant if uid not in keep]
            names=lambda ids:' + '.join(rows[uid][1]['name'] for uid in ids)
            add('simplify_confirmed_layers','별도 사용 지시가 없다면 '+names(removed)+' 단계를 잠시 빼고, 편안했다고 확인한 '+names(keep)+' 조합으로 줄여 볼 수 있어요. 세안과 낮의 자외선 보호는 유지해 주세요.',','.join(relevant),SIMPLE)
        elif chosen is not None:
            view.withheld.append(label+'에는 줄여도 충분한 보습 조합이 확인되지 않아 특정 제품을 빼도록 정하지 않았어요.')
