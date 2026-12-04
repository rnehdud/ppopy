"""Development app boundary: existing onboarding + v0.6.2 comparisons + v0.7 exceptions.
No production imports, calls, source mutation or fabricated product properties.
"""
from copy import deepcopy
from pathlib import Path
import hashlib,json
from .onboarding import Onboarding,SCHEDULES
from .routine import RoutineEngine
from .engine import scoped_request

HERE=Path(__file__).parent

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value):return hashlib.sha256(canonical(value).encode()).hexdigest()

def make_engine():
    engine=RoutineEngine()
    catalog=json.loads((HERE/'app_products.json').read_text())
    if catalog['production_enabled'] is not False:raise ValueError('Development catalog required')
    engine.catalog.update({p['id']:p for p in catalog['products']})
    return engine

class AppBridge(Onboarding):
    def __init__(self,engine=None):
        super().__init__(engine or make_engine())
        self.app_policy=json.loads((HERE/'app_policy.json').read_text())
        if self.app_policy['production_enabled'] is not False:raise ValueError('Development policy required')
        self.acquisition_policy=json.loads((HERE/'dialogue_policy.json').read_text())
        if self.acquisition_policy['production_enabled'] is not False:raise ValueError('Development acquisition policy required')
    def implementation_fingerprint(self):
        return digest({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in HERE.iterdir() if p.suffix in ('.py','.json')})

    def portfolio_product_id(self, item):
        return item['id'] if item['id'] in self.engine.catalog else 'TEMP-' + item['id']

    def from_portfolio(self,envelope, *, date_key=None):
        p=envelope['portfolio'];doc=self.draft([{'product_id':self.portfolio_product_id(i),'temporary_name':i['name']} for i in p['products']])
        doc['morning_water_only']=p.get('morning_water_only',False)
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from ..app_weekly_schedule import planned_product_ids
        date_key = date_key or datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
        planned = {s:set(planned_product_ids(p,date_key,s)) for s in ('am','pm')}
        if p['version']=='1.3.0':doc['planning_date']=date_key
        for row,item in zip(doc['rows'],p['products']):
            plan = p.get('weekly_plans',{}).get(item['id'])
            scheduled = plan is not None and plan['mode'] != 'unset'
            slots=[s for s in ('am','pm') if item['id'] in (planned[s] if scheduled else p['periods'][s])]
            from .onboarding import stage
            if doc['morning_water_only'] and stage(self.engine.product(row))=='cleanse':slots=[s for s in slots if s!='am']
            # The portfolio is ownership; only its explicit periods are the current routine.
            # Exclusion is not a claim about frequency, site, or hidden behaviour.
            if slots:
                row['schedule']='both' if len(slots)==2 else {'am':'morning','pm':'evening'}[slots[0]]
                ranks=[p['periods'][s].index(item['id'])+1 for s in slots]
                row['order']=ranks[0] if len(set(ranks))==1 else None
                row['period_orders']={{'am':'morning','pm':'evening'}[s]:p['periods'][s].index(item['id'])+1 for s in slots}
            else:
                row['schedule']='not_used'
                row['order']=None
                row['period_orders']={}
            freq=item['frequency']
            row['frequency']='regular' if freq=='7' else 'occasional' if freq in ('1','2','3','4','5','6') else 'unknown'
            if freq=='0' and not scheduled:row['schedule']='not_used'
        doc['portfolio_revision']=envelope['revision'];doc['portfolio_fingerprint']=digest(p)
        doc['app_observations']={};doc['evaluation_kind']='kb_routine';return doc
    def confirm(self,doc):
        d=super().confirm(doc)
        for row in d['rows']:
            if row.get('period_orders'):row['confirmation']['period_orders']={'value':deepcopy(row['period_orders']),'source':'user_summary_confirmation'}
        return d
    def order_for(self,row,session):
        orders=row.get('period_orders')
        if orders:return orders.get(session) if row.get('confirmation',{}).get('period_orders',{}).get('value')==orders else None
        return super().order_for(row,session)
    def confirmed(self,d):
        return super().confirmed(d) and all(not r.get('period_orders') or r.get('confirmation',{}).get('period_orders',{}).get('value')==r['period_orders'] for r in d['rows'])
    def edit(self,doc,changes):
        from .behavior_guidance import edit_routine
        d,changes=edit_routine(self,doc,changes);other={}
        for path,value in changes.items():
            if path=='context_text':
                if not isinstance(value,str) or len(value)>1000:raise ValueError('Context text limit')
                self.event(d,path,d.get(path,''),value);d[path]=value;continue
            if path.startswith('period_orders.'):
                _,rid,session=path.split('.')
                row=next(r for r in d['rows'] if r['id']==rid)
                if session not in SCHEDULES[row['schedule']] or type(value) is not int or not 1<=value<=100:raise ValueError('Invalid visible order')
                self.event(d,path,row.get('period_orders',{}).get(session),value)
                row.setdefault('period_orders',{})[session]=value;row['confirmation'].pop('period_orders',None);continue
            if not path.startswith('observations.'):
                other[path]=value;continue
            use,field=path[len('observations.'):].split('.',1)
            rowid,session=use.split('~');row=next((r for r in d['rows'] if r['id']==rowid),None)
            if row is None or session not in SCHEDULES[row['schedule']]:raise ValueError('Stale observation scope')
            if field not in self.app_policy['fields'] or value not in list(self.app_policy['fields'][field][1])+['unknown','skipped','conflicting']:raise ValueError('Invalid observation')
            before=d.setdefault('app_observations',{}).setdefault(use,{}).get(field)
            self.event(d,path,before,value)
            d['app_observations'][use][field]={'value':value,'state':{'unknown':'unknown','skipped':'declined','conflicting':'conflicting'}.get(value,'known'),'source':'user_report','reference':f'{use}@revision:{d["revision"]}'}
        if other:
            old=deepcopy(d);d=super().edit(d,other)
            # A changed use context retires only its own prior observations.
            for row in d['rows']:
                prev=next(r for r in old['rows'] if r['id']==row['id'])
                if row.get('period_orders'):
                    row['period_orders']={k:v for k,v in row['period_orders'].items() if k in SCHEDULES[row['schedule']]}
                if row['order']!=prev['order']:row.pop('period_orders',None);row['confirmation'].pop('period_orders',None)
                if any(row[k]!=prev[k] for k in ('product_id','site','schedule','frequency')):
                    origin = d.get('routine_source', {}).get('rows', {}).get(row['id'])
                    if origin is not None and any(row[k] != prev[k] for k in ('product_id', 'frequency')):
                        origin['invalidated'] = True
                    for field in ('app_observations','use_scope_overrides'):
                        for key in list(d.get(field,{})):
                            if key.startswith(row['id']+'~'):del d[field][key]
            # A changed goal does not erase an explicit prior observation.
        return d
    def evaluate(self,doc):
        out=super().evaluate(doc);extra=[];questions={};lookups=[];traces=[];omissions=[]
        policy=self.app_policy;context=out['context'];engine=self.engine.legacy
        for use in out['engine_input']['uses']:
            product=self.engine.product(use);role=next((r for r in ('cleanser','moisturizer','sunscreen') if r in product['roles']),None)
            if not role:continue
            row=deepcopy(next(r for r in doc['rows'] if r['id']==use['id'].split('~')[0]))
            if use.get('site') in ('face','neck','body','hands'):row['site']=use['site'];row['confirmation']['site']={'value':use['site'],'source':'explicit_event_scope'}
            facts=deepcopy(product.get('facts',{}));obs=deepcopy(doc.get('app_observations',{}).get(use['id'],{}));facts.update(obs)
            reviewed=engine.kb.get('dryness_concern_contract',{}).get('product_context',{}).get('reviewed_formulations',{}).get(product['id'],{})
            if product.get('version') and reviewed.get('version')==product['version']:
                for field in ('product.type','product.instructions'):
                    if field in reviewed and field not in facts:
                        facts[field]={'value':reviewed[field],'state':'known','source':'catalog_record',
                                      'reference':product['id']+'@'+product['version']+':KB-reviewed-label'}
            def fact(field,value,reference,source='user_report'):
                facts[field]={'value':value,'state':'known','source':source,'reference':reference}
            if product['kind']=='public_catalog_record':
                fact('product.roles',product['roles'],product['id']+'@'+product['version']+':category','catalog_record')
            else:
                fact('product.roles',product['roles'],product['id']+':catalog_roles','product_label')
            if self.known(row,'site'):fact('method.body_site',row['site'],use['id']+':visible_site')
            if role=='moisturizer' and use.get('session') not in ('unknown',None):
                fact('method.current_routine','moisturizing_function_used',use['id']+':confirmed_product_use')
                if obs.get('skin.dryness',{}).get('value')=='persistent' and obs['skin.dryness']['state']=='known' and obs.get('moisturizing.after_wash_delay',{}).get('value')=='until_completely_dry':
                    fact('method.current_routine','moisturizing_needed',use['id']+':persistent_dryness')
            if use.get('instruction')=='individual_plan':fact('context.individual_instruction',True,use['id']+':instruction')
            # Role and type are separate: cleanser does NOT imply rinse-off.
            cards=list(policy['cards'][role]['base'])
            if context['goal'] in ('detail','comfort') or context['discomfort']=='current' or role=='moisturizer' and context['concern']=='dryness' or role=='cleanser' and context['concern']=='friction':cards+=policy['cards'][role]['detail']
            cards=[c for c in cards if not any(r['card_id']==c and use['id'] in r['scope'] for r in out['results'])]
            request=scoped_request(facts,cards,use['id'],row['site'] if self.known(row,'site') else None)
            result=engine.evaluate(request)
            for r in result['results']:
                item={**r,'text':r['recommendation_text'],'scope':[use['id']],'rule_version':result['kb_version'],'axis':role,'input_revision':doc['revision'],'product_id':product['id'],'product_version':product.get('version')}
                extra.append(item)
                for lookup in r['evidence_requests']:
                    lookups.append({**lookup,'use_id':use['id'],'product_id':product['id'],'text':product['name']+' · '+lookup['field']+' 자료 미확인','attempt':'existing_catalog_lookup','outcome':'missing_or_unusable','route':'retrieve_product_evidence'})
                if r['comparison_status'] not in ('unknown','conflicting') or use.get('instruction')=='individual_plan':continue
                if role=='cleanser' and context['goal'] not in ('detail','comfort') and context['discomfort']!='current' and context['concern']!='friction':continue
                # Predicate-specific first unresolved dependency. Unknown/skipped answers stop
                # this path without being converted into negative observations.
                for field in policy['priority_fields'].get(r['card_id'],[]):
                    existing=obs.get(field)
                    if existing is not None:continue
                    if field in facts and facts[field]['state']=='known':continue
                    # A KB dependency is not automatically a worthwhile intake
                    # question. Keep special tool identity in explicit detail
                    # mode; basic review can ask about actual rubbing/drying.
                    if context['goal']!='detail' and field in self.acquisition_policy['detail_only_observation_fields']:
                        omissions.append({'path':f'observations.{use["id"]}.{field}','card_id':r['card_id'],
                                          'reason':'specialized_tool_identity_not_needed_for_basic_review'})
                        continue
                    # Do not ask later dependencies when their enabling condition is absent.
                    value=lambda f:facts.get(f,{}).get('value') if facts.get(f,{}).get('state')=='known' else None
                    if field=='dose.proxy_amount' and role=='moisturizer' and value('skin.dryness')!='persistent':continue
                    if field=='moisturizing.comfort' and value('skin.dryness') is None:continue
                    if field=='sun.reapplication' and value('sun.outdoor_time')!='prolonged':continue
                    if field in ('sun.water_contact','sun.sweat') and value('sun.outdoor_time')!='prolonged':continue
                    if field=='sun.application_method' and value('product.application_form') not in ('nongas_spray','aerosol'):continue
                    # Compliance is not an observable answer. Missing rinse detail stays unknown;
                    # explicit atypical behavior can still be recorded through dialogue.
                    if field=='method.rinse':continue
                    # Record real downstream branch changes, including incomplete conjunctions.
                    branches=[{'branch_id':b['branch_id'],'answer_values':b['when'][field],'status':b['status'],'remaining_conditions':{f:v for f,v in b['when'].items() if f!=field}} for b in engine.rules[r['card_id']] if field in b['when']]
                    if not branches and r['card_id'] not in ('B-P01',):continue
                    path=f'observations.{use["id"]}.{field}';text,labels=policy['fields'][field]
                    q=questions.setdefault(path,{'path':path,'text':product['name']+' · '+{'morning':'아침','evening':'저녁'}.get(use.get('session'),'회차 미확인')+' · '+text,'options':list(labels)+['unknown','skipped','conflicting'],'labels':{**labels,'unknown':'모름','skipped':'건너뛰기','conflicting':'정보가 서로 달라요'},'current':'unknown','card_ids':[],'decision_dependencies':[],'acquisition':'user_observation','reason':'해당 답이 비교 상태 또는 다음 필요한 조건을 바꿉니다.'})
                    q['card_ids'].append(r['card_id']);q['decision_dependencies']+=branches or [{'special_comparator':r['card_id'],'field':field}]
                    break
            traces.append({'use_id':use['id'],'axis':role,'cards':cards,'context_selection':context,'request':request})
        out['results']+=extra;out['engine_result']['results']+=extra
        out['questions']+=list(questions.values());out['evidence_requests']+=lookups
        out['answer_controls']=[]
        valid_uses={u['id'] for u in out['engine_input']['uses']}
        for uid,observations in doc.get('app_observations',{}).items():
            if uid not in valid_uses:continue
            for field,observation in observations.items():
                if field not in policy['fields']:continue
                label,labels=policy['fields'][field]
                answered_use=next(u for u in out['engine_input']['uses'] if u['id']==uid)
                product_name=self.engine.product(answered_use)['name'];session_name={'morning':'아침','evening':'저녁'}.get(uid.split('~')[1],'회차 미확인')
                out['answer_controls'].append({'path':f'observations.{uid}.{field}','current':observation['value'],'text':product_name+' · '+session_name+' · '+label,'options':list(labels)+['unknown','skipped','conflicting'],'labels':{**labels,'unknown':'모름','skipped':'건너뛰기','conflicting':'정보가 서로 달라요'}})
        # Preserve scope and exact card advice; merge only identical guidance.
        for r in extra:
            bucket='maintain' if r['comparison_status']=='aligned' else 'adjust' if r['comparison_status']=='difference' else 'check'
            if r['comparison_status']=='not_applicable':continue
            found=next((g for g in out['guidance'] if g['bucket']==bucket and g['text']==r['text']),None)
            if found:found['use_ids']=list(dict.fromkeys(found['use_ids']+r['scope']));found['rule_ids']=list(dict.fromkeys(found['rule_ids']+[r['card_id']]))
            else:out['guidance'].append({'bucket':bucket,'text':r['text'],'use_ids':r['scope'],'rule_ids':[r['card_id']]})
        out['evaluation_kind']='kb_routine';out['policy_version']=policy['version'];out['kb_sha256']=engine.sha
        out['kb_version']=engine.kb['metadata']['version']
        out['question_acquisition_omissions']=omissions
        out['axis_trace']=traces;out['overview']='확인된 사용과 제품 자료를 세정·보습·자외선차단 기준에 비교했어요. 미확인 부분은 아래에 구분했어요.'
        out['metrics']['additional_questions']=len(out['questions'])
        out['implementation_fingerprint']=self.implementation_fingerprint()
        out['input_hash']=digest(doc);out['input_revision']=doc['revision']
        out['question_stop_reason']='actionable_dependencies_remain' if out['questions'] else 'available_observations_exhausted_or_answer_declined; independent_guidance_available'
        out['context_usage']={'dryness':'B-M01 selection and skin.dryness acquisition; NOT assumed persistent','comfort':'current-discomfort exception path','combination':'v0.7 pair context','detail':'optional axis dependencies','other':'unmapped_optional_context_not_a_fact'}
        from .behavior_guidance import annotate
        return annotate(self,doc,out)
