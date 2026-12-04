"""Draft/confirmation/presentation layer. Never completes hidden engine observations."""
from copy import deepcopy
from collections import Counter
from pathlib import Path
import json,hashlib
from .routine import FIELD_OPTIONS

VERSION='onboarding-preview-1'
VISIBLE=('product_id','schedule','site','order','frequency')
SCHEDULES={'morning':['morning'],'evening':['evening'],'both':['morning','evening'],'unassigned':['unknown'],'not_used':[]}
CONTEXT={'discomfort':['none','current','unknown','skipped'],
 'concern':['none','dryness','friction','pilling','other','unknown','skipped'],
 'goal':['review','comfort','combination','detail','unknown','skipped']}
SPECIAL={'ascorbic_acid_care','copper_peptide_care','retinoid','aha_exfoliating','bha_exfoliating'}
STAGE_LABELS={'cleanse':'세정','toner':'세정 후 · 토너','serum':'세정 후 · 앰플/세럼','cream':'세정 후 · 보습','sun':'세정 후 · 자외선차단','other':'사용 단계 미확인'}
STAGE_ORDER={'cleanse':1,'toner':2,'serum':3,'cream':4,'sun':5,'other':6}

def stage(p):
    roles=set(p['roles'])
    if roles&{'cleanser','makeup_remover'}:return 'cleanse'
    if p.get('category')=='toner':return 'toner'
    if p.get('category')=='serum':return 'serum'
    if 'hydrating_toner' in roles:return 'toner'
    if roles&{'ascorbic_acid_care','vitamin_c_derivative_care','copper_peptide_care','general_peptide_care','retinoid'}:return 'serum'
    if 'moisturizer' in roles:return 'cream'
    if 'sunscreen' in roles:return 'sun'
    return 'other'

class Onboarding:
    context_options = CONTEXT
    def __init__(self,engine):
        self.engine=engine;self.policy=json.loads(Path(__file__).with_name('onboarding_policy.json').read_text())
        if self.policy['production_enabled'] is not False:raise ValueError('Onboarding is local only')
    def draft(self,registered,*,example=None):
        if not isinstance(registered,list) or len(registered)>self.engine.max_products:raise ValueError('Invalid product list')
        products=[]
        for i,item in enumerate(registered):
            u={'product_id':item['product_id'],'temporary_name':item.get('temporary_name'),'id':f'r{i+1}'};products.append((u,self.engine.product(u)))
        if len({p['id'] for u,p in products})!=len(products):raise ValueError('Product already registered')
        counts=Counter(stage(p) for u,p in products)
        rows=[]
        for u,p in products:
            st=stage(p);hint=self.policy['product_usage_hints'].get(p['id'])
            if hint and hashlib.sha256((p.get('instructions') or '').encode()).hexdigest()!=hint['instructions_sha256']:raise ValueError('Product usage hint source changed')
            special=bool(set(p['roles'])&SPECIAL or p.get('avoid_roles'))
            pending=bool(hint and hint['conditional_use']) or counts[st]>1 or special or st=='other' or 'makeup_remover' in p['roles']
            schedule='unassigned' if pending else 'morning' if st=='sun' else 'both'
            if hint and hint['suggested_slots'] and not pending:schedule='both' if len(hint['suggested_slots'])==2 else hint['suggested_slots'][0]
            reason='같은 단계의 여러 제품·별도 사용 빈도/병용 맥락은 실제 사용 회차를 확인해요.' if pending else '확인된 제품 유형으로 만든 편집 가능한 배치 예상. 실제 사용·새 권고가 아님.'
            rows.append({'id':u['id'],'product_id':p['id'],'temporary_name':u.get('temporary_name'),
              'schedule':schedule,'site':'face','order':None if counts[st]>1 or st=='other' else STAGE_ORDER[st],'frequency':'unknown' if pending else 'regular',
              'usage_hint':hint,'draft_policy_version':self.policy['version'],'label_instructions':p.get('application_instruction') or p.get('instructions'),'stage':st,'stage_label':STAGE_LABELS[st],'draft_reason':reason,'confirmation':{},'answers':{},'event_answers':{}})
        return {'project':'Poppy','mode':'development_preview','workflow':VERSION,'name':'현재 얼굴 루틴',
                'scope_label':'얼굴 루틴 예상 초안 — 새 사용 권고가 아닙니다','rows':rows,
                'context':{k:'unknown' for k in self.context_options},'context_confirmation':{},'history':[],
                'morning_water_only':False,'water_confirmation':None,'example':example,
                'draft_source':'product_metadata_plus_editable_layout_hypothesis','revision':0}
    def register(self,doc,registered):
        self.validate(doc)
        fresh=self.draft(registered,example=doc.get('example'));d=deepcopy(doc)
        existing={r['product_id']:r for r in d['rows']};rows=[]
        next_id=max([int(r['id'][1:]) for r in d['rows'] if r['id'].startswith('r') and r['id'][1:].isdigit()]+[0])+1
        for row in fresh['rows']:
            old=existing.get(row['product_id'])
            if old:
                if all(self.known(old,k) for k in VISIBLE):row=deepcopy(old)
                else:
                    row['id']=old['id']
                    for k in VISIBLE:
                        if self.known(old,k):row[k]=old[k];row['confirmation'][k]=old['confirmation'][k]
                    row['answers']=deepcopy(old.get('answers',{}));row['event_answers']=deepcopy(old.get('event_answers',{}))
            else:row['id']='r'+str(next_id);next_id+=1
            if d['morning_water_only'] and row['stage']=='cleanse':row['schedule']={'both':'evening','morning':'not_used'}.get(row['schedule'],row['schedule'])
            rows.append(row)
        self.event(d,'registered_products',[r['product_id'] for r in d['rows']],[r['product_id'] for r in rows]);d['rows']=rows
        return d
    def validate(self,d):
        if d.get('project')!='Poppy' or d.get('mode')!='development_preview' or d.get('workflow')!=VERSION:raise ValueError('Local Poppy onboarding only')
        if not isinstance(d.get('rows'),list) or len(d['rows'])>self.engine.max_products:raise ValueError('Invalid rows')
        ids=[r['id'] for r in d['rows']]
        if any(not isinstance(i,str) or not i or '.' in i or '~' in i for i in ids) or len(ids)!=len(set(ids)):raise ValueError('Invalid row IDs')
        for r in d['rows']:
            self.engine.product(r)
            if r['schedule'] not in SCHEDULES or r['frequency'] not in ('regular','occasional','unknown'):raise ValueError('Invalid schedule/frequency')
            if r['site'] not in ('face','neck','body','hands','unknown'):raise ValueError('Invalid site')
            if r['order'] is not None and (type(r['order']) is not int or not 1<=r['order']<=100):raise ValueError('Invalid order')
            for answers in [r.get('answers',{})]+list(r.get('event_answers',{}).values()):
                for key,value in answers.items():
                    if key not in set(FIELD_OPTIONS)-{'site','session'}|{'mix_group','mix_contract','co_use'}:raise ValueError('Invalid hidden observation')
                    if key=='co_use' and value not in ('yes','no','unknown','skipped'):raise ValueError('Invalid co-use observation')
                    if key in FIELD_OPTIONS and value not in FIELD_OPTIONS[key][1]+['unknown','skipped','conflicting']:raise ValueError('Invalid detail observation')
                    if key in ('mix_group','mix_contract') and (not isinstance(value,str) or len(value)>80):raise ValueError('Invalid mixing metadata')
            if any(k not in ('morning','evening','unknown') for k in r.get('event_answers',{})):raise ValueError('Invalid event scope')
        for k,choices in self.context_options.items():
            if d['context'].get(k) not in choices:raise ValueError('Invalid context')
    def confirm(self,doc):
        self.validate(doc);d=deepcopy(doc)
        # Only the five visibly summarized fields. Never mode/action/amount/friction etc.
        for r in d['rows']:r['confirmation']={k:{'value':deepcopy(r[k]),'source':'visible_summary_confirmation','example':d.get('example')} for k in VISIBLE}
        d['water_confirmation']=d['morning_water_only']
        self.event(d,'visible_summary',None,[{k:r[k] for k in VISIBLE} for r in d['rows']]);return d
    def event(self,d,path,before,after):
        d['revision']+=1;d['history'].append({'revision':d['revision'],'path':path,'before':deepcopy(before),'after':deepcopy(after),'source':'local_explicit_input','example':d.get('example')})
    def edit(self,doc,changes):
        self.validate(doc);d=deepcopy(doc)
        for path,v in changes.items():
            bits=path.split('.')
            if len(bits)==2 and bits[0]=='context' and bits[1] in self.context_options:
                f=bits[1]
                if v not in self.context_options[f]:raise ValueError('Invalid context answer')
                before=d['context'][f]
                if f=='discomfort' and before!=v:
                    for row in d['rows']:
                        for a in [row.get('answers',{})]+list(row.get('event_answers',{}).values()):
                            a.pop('discomfort',None);a.pop('timing',None)
                d['context'][f]=v;d['context_confirmation'][f]=v
                self.event(d,path,before,v);continue
            if path=='morning_water_only':
                if type(v) is not bool:raise ValueError('Invalid water wash')
                self.event(d,path,d['morning_water_only'],v);d['morning_water_only']=v;d['water_confirmation']=v
                if v:
                    for r in d['rows']:
                        if stage(self.engine.product(r))!='cleanse':continue
                        new={'both':'evening','morning':'not_used'}.get(r['schedule'],r['schedule'])
                        if new!=r['schedule']:
                            self.event(d,'rows.'+r['id']+'.schedule',r['schedule'],new);r['schedule']=new
                            r['confirmation']['schedule']={'value':new,'source':'explicit_morning_water_edit'}
                continue
            if len(bits)==3 and bits[0]=='uses':
                uid,f=bits[1:];rid,session=uid.split('~')
                r=next(x for x in d['rows'] if x['id']==rid)
                if session not in SCHEDULES[r['schedule']]:raise ValueError('Stale use context')
                if f not in set(FIELD_OPTIONS)-{'site','session'}|{'mix_group','mix_contract','co_use'}:raise ValueError('Invalid targeted field')
                if f=='co_use' and v not in ('yes','no','unknown','skipped'):raise ValueError('Invalid co-use answer')
                if f in FIELD_OPTIONS and v not in FIELD_OPTIONS[f][1]+['unknown','skipped','conflicting']:raise ValueError('Invalid targeted answer')
                a=r.setdefault('event_answers',{}).setdefault(session,{})
                old=a.get(f)
                if old!=v:
                    for dependent in {'discomfort':['timing'],'action':['tool','friction','label_followed'],'mode':['mix_group','mix_contract','method','flow']}.get(f,[]):a.pop(dependent,None)
                a[f]=v;self.validate(d);self.event(d,path,old,v);continue
            if len(bits)!=3 or bits[0]!='rows':raise ValueError('Invalid edit path')
            r=next(x for x in d['rows'] if x['id']==bits[1]);f=bits[2]
            if f in ('schedule','site','order','frequency'):
                old=r[f];r[f]=v;self.validate(d)
                if old!=v and f=='site':
                    self.event(d,'rows.'+r['id']+'.invalidated_event_answers',r.get('event_answers',{}),{})
                    r['event_answers']={};r['answers']={}
                elif old!=v and f in ('frequency','schedule'):
                    for a in r.get('event_answers',{}).values():a.pop('co_use',None)
                r['confirmation'][f]={'value':deepcopy(v),'source':'explicit_row_edit'}
                if f=='schedule' and 'morning' in SCHEDULES[v] and stage(self.engine.product(r))=='cleanse' and d['morning_water_only']:raise ValueError('Morning water-only conflicts with cleanser. Change the visible morning wash choice first.')
            elif f in FIELD_OPTIONS and f not in ('session','site'):
                if v not in FIELD_OPTIONS[f][1]+['unknown','skipped','conflicting']:raise ValueError('Invalid detail answer')
                old=r['answers'].get(f);r['answers'][f]=v
            else:raise ValueError('Only explicit visible or targeted detail edits allowed')
            self.event(d,path,old,v)
        return d
    def known(self,r,f):return f in r.get('confirmation',{}) and r['confirmation'][f]['value']==r[f]
    def confirmed(self,d):return all(self.known(r,f) for r in d['rows'] for f in VISIBLE) and bool(d['rows'])
    def order_for(self,r,session):return r['order'] if self.known(r,'order') else None
    def evaluate(self,doc):
        self.validate(doc);d=deepcopy(doc);uses=[];mapping={};pending=[]
        for r in d['rows']:
            if not self.known(r,'product_id'):
                pending.append(r['id']);continue
            sessions=SCHEDULES[r['schedule']] if self.known(r,'schedule') else ['unknown']
            for session in sessions:
                if d['morning_water_only'] and session=='morning' and stage(self.engine.product(r))=='cleanse':raise ValueError('Conflicting water wash/cleanser schedule')
                u={'id':r['id']+'~'+session,'product_id':r['product_id'],'temporary_name':r.get('temporary_name'),
                   'session':session,'site':r['site'] if self.known(r,'site') else 'unknown'}
                order=self.order_for(r,session)
                if order is not None:u['order']=order
                if self.known(r,'frequency'):u['frequency']=r['frequency']
                u.update(r.get('answers',{}));u.update(r.get('event_answers',{}).get(session,{}))
                override=d.get('use_scope_overrides',{}).get(u['id'],{})
                if override.get('site') in ('face','neck','body','hands'):u['site']=override['site']
                # A slot for occasional/unspecified frequency is not evidence of actual co-use.
                if r['frequency']!='regular' and u.get('co_use')!='yes':u['session']='unknown'
                # A group name is local to its actual AM/PM context, not a cross-session mix.
                if u.get('mix_group'):u['mix_group']=session+'::'+u['mix_group']
                # A global explicit "no current discomfort" applies to the current routine;
                # "some discomfort" never claims every product caused it.
                if d['context_confirmation'].get('discomfort')==d['context']['discomfort']=='none' and 'discomfort' not in u:u['discomfort']='none'
                uses.append(u);mapping[u['id']]=r
        engine_doc={'project':'Poppy','mode':'development_preview','name':d['name'],'uses':uses,'history':deepcopy(d['history'])}
        raw=self.engine.evaluate(engine_doc);context={k:v if d['context_confirmation'].get(k)==v else 'unknown' for k,v in d['context'].items()}
        products={r['id']:self.engine.product(r) for r in d['rows']}
        paired=set()
        for a in d['rows']:
            for b in d['rows']:
                if a['id']>=b['id']:continue
                pa,pb=products[a['id']],products[b['id']];ar,br=set(pa['roles']),set(pb['roles'])
                important=(self.engine.vitamin_c_pair(ar,br) or bool(set(pa.get('avoid_roles',[]))&br or set(pb.get('avoid_roles',[]))&ar) or any(x in ar and y in br or y in ar and x in br for x,y in [('retinoid','aha_exfoliating'),('retinoid','bha_exfoliating'),('aha_exfoliating','bha_exfoliating')]))
                if not important:continue
                if a['schedule']=='not_used' or b['schedule']=='not_used':continue
                # Already confirmed different sites remove the pending same-site context questions.
                if self.known(a,'site') and self.known(b,'site') and a['site']!='unknown' and b['site']!='unknown' and a['site']!=b['site']:continue
                if self.known(a,'schedule') and self.known(b,'schedule') and a['schedule']!='unassigned' and b['schedule']!='unassigned' and not set(SCHEDULES[a['schedule']])&set(SCHEDULES[b['schedule']]):
                    # Retinoid/exfoliating rules can still consider same-day split; raw engine retains them.
                    if not (ar|br)&{'retinoid','aha_exfoliating','bha_exfoliating'}:continue
                paired.update([a['id'],b['id']])
        detailed=context['goal']=='detail';trouble=context['discomfort']=='current';qs={};deferred=[]
        def relevant(r,f,u):
            if detailed:return True
            if f=='session':return r['id'] in paired and u.get('co_use') not in ('no','skipped')
            if f=='site':return r['id'] in paired
            if f=='label_match':return r['id'] in paired
            if f=='mode':return (r['id'] in paired and u.get('co_use')!='no' and u.get('instruction')!='individual_plan') or context['goal']=='combination' or context['concern']=='pilling'
            if f=='discomfort':return trouble
            if f=='timing':return u.get('discomfort')=='current'
            if f=='instruction':return (r['id'] in paired and u.get('co_use')!='no') or u.get('discomfort')=='current'
            if f=='flow':return context['concern']=='pilling'
            if f in ('action','tool'):return context['concern']=='friction' or trouble and bool(set(products[r['id']]['roles'])&{'hydrating_toner','aha_exfoliating','bha_exfoliating','mask','makeup_remover'})
            if f=='friction':return context['concern']=='friction' or u.get('action')=='wipe'
            if f=='label_followed':return bool(products[r['id']].get('application_instruction')) or u.get('action')=='attach'
            return False
        for q in raw['questions']:
            _,uid,f=q['path'].split('.');r=mapping[uid]
            if relevant(r,f,next(u for u in uses if u['id']==uid)):
                path='rows.'+r['id']+'.'+f if f=='site' else 'rows.'+r['id']+'.schedule' if f=='session' else q['path']
                new=deepcopy(q);new['text']=({'morning':'아침','evening':'저녁','unknown':'회차 미확인'}[uid.split('~')[1]]+' · '+q['text']);new['path']=path;new['priority_reason']='중요한 제품 조합' if r['id'] in paired else 'current_goal_or_observation'
                if f=='session' and self.known(r,'schedule') and r['schedule']!='unassigned' and r['frequency']!='regular':
                    path=q['path'].rsplit('.',1)[0]+'.co_use';new.update(path=path,text=new['text'].rsplit(' · ',1)[0]+' · 다른 조합 제품도 이 회차에 함께 쓰나요?',options=['yes','no','unknown','skipped'],current=next(u for u in uses if u['id']==uid).get('co_use','unknown'))
                elif f=='session':new.update(text=products[r['id']]['name']+' · 실제 사용하는 회차',options=['morning','evening','both','unassigned','not_used'],current=r['schedule'])
                qs[path]=new
            else:deferred.append(q)
        # Existing engine asks action/tool together. Once action is spread/rinse,
        # tool no longer changes the friction branch; defer rather than fill it.
        for path in list(qs):
            if not path.startswith('uses.'):continue
            uid,f=path.split('.')[1:];u=next(u for u in uses if u['id']==uid)
            if f=='tool' and u.get('action') in ('spread','rinse'):deferred.append(qs.pop(path))
        for u in uses:
            if u.get('mode') in ('palm_mix','container_mix') and not u.get('mix_group'):
                path='uses.'+u['id']+'.mix_group'
                qs[path]={'path':path,'text':products[mapping[u['id']]['id']]['name']+' · 함께 섞는 제품에 같은 그룹 이름을 입력해 주세요 ('+u['session']+')','current':'','options':None}
        visible_results=[];deferred_results=[]
        for item in raw['results']:
            keep=item['comparison_status'] not in ('unknown',) or detailed
            if item['card_id']=='B-G05' and item['comparison_status']=='unknown':keep=keep or context['concern']=='friction' or trouble
            if item['card_id']=='B-I02' and item['comparison_status']=='unknown':keep=keep or context['concern']=='pilling'
            if item['card_id'] in ('B-G18','B-G13','B-G14','B-G15'):keep=True
            (visible_results if keep else deferred_results).append(item)
        allowed={(i['card_id'],i['text'],uid) for i in visible_results for uid in i['scope']}
        guidance=[]
        for g in raw['guidance']:
            if any((cid,g['text'],uid) in allowed for cid in g['rule_ids'] for uid in g['use_ids']):guidance.append(g)
        return {**raw,'input':d,'engine_input':engine_doc,'engine_result':raw,'workflow':VERSION,'questions':list(qs.values()),
          'guidance':guidance,'results':visible_results,'deferred_questions':deferred,'deferred_results':deferred_results,
          'confirmation_required':not self.confirmed(d),'pending_confirmation_rows':pending,'pending_use_context':[r['id'] for r in d['rows'] if r['schedule']=='unassigned' or r['schedule']!='not_used' and r['frequency']=='unknown'],'context':context,
          'overview':'표시된 루틴 초안을 먼저 확인해 주세요.' if not self.confirmed(d) else '회차·빈도 등 아직 확인하지 않은 부분이 있어요. 확인된 범위의 안내만 표시합니다.' if any(r['schedule']=='unassigned' or r['schedule']!='not_used' and r['frequency']=='unknown' for r in d['rows']) else '현재 확인한 범위에서 바꾸도록 안내할 항목이 없어요. 미확인 세부 사용법까지 적합하다는 뜻은 아니에요.' if not any(g['bucket']=='adjust' for g in guidance) else '확인한 사용 방식에서 조정할 점을 먼저 살펴보세요.',
          'metrics':{'registered_products':len(d['rows']),'confirmed_rows':sum(all(self.known(r,f) for f in VISIBLE) for r in d['rows']),
            'required_summary_confirmations':1,'baseline_context_fields':3,'additional_questions':len(qs),'deferred_questions':len(deferred)},
          'scope':'development onboarding, not clinical validation'}
    def scenarios(self):
        from .routine_scenarios import menu
        result=[]
        for case in menu():
            registered=[]
            for u in case['input']['uses']:
                if u['product_id'] not in [p['product_id'] for p in registered]:registered.append({'product_id':u['product_id']})
            result.append({'id':case['id'],'name':case['name'],'kind':'synthetic','input':self.draft(registered,example={'id':case['id'],'kind':'synthetic_scenario','human_confirmed':False})})
        # Common onboarding checks, as product lists, with no hidden use answers.
        for id,name,ids in [('ordinary','일반 세정·보습·선크림',['CLN-0002','SYN-T','SYN-M','SYN-S']),('same-role','같은 역할의 보습제 두 개',['SYN-M','SYN-LABEL'])]:
            result.append({'id':id,'name':name,'kind':'synthetic_context','input':self.draft([{'product_id':p} for p in ids],example={'id':id,'kind':'synthetic_scenario','human_confirmed':False})})
        return result
