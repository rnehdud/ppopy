"""v0.7 use-event overlay on the pinned app KB; frozen source files stay unchanged."""
from copy import deepcopy
from itertools import combinations
from pathlib import Path
import json
import uuid
from .engine import PreviewEngine, aggregate_comparison, scoped_request
import hashlib

HERE=Path(__file__).parent
FIELD_OPTIONS={
 'session':('사용 회차',['morning','evening','other']),
 'site':('사용 부위',['face','neck','body','hands']),
 'mode':('제품을 어떻게 함께 사용하나요?',['single','sequential','palm_mix','container_mix']),
 'tool':('도구',['hands','cotton','pad','other']),
 'action':('사용행동',['spread','wipe','attach','rinse']),
 'friction':('문지르는 방식',['gentle','repeated','strong']),
 'flow':('바를 때 흘러내리거나 밀리나요?',['none','pilling','running']),
 'label_followed':('제품 표시 사용법을 따르고 있나요?',['yes','no']),
 'skin_state':('도포할 때 피부 상태',['damp','dry']),
 'discomfort':('사용 중 불편이 있나요?',['none','current']),
 'timing':('불편을 느낀 시점',['during','later','not_applicable']),
 'instruction':('해당 사용에 개별 지시가 있나요?',['none','individual_plan']),
 'method':('혼합 시스템의 지정 방법',['unspecified','specified_equal_parts']),
 'label_match':('보유 제품이 선택한 국가·웹 표시 버전과 같은지 확인했나요?',['yes','no']),
}
UNKNOWN={'unknown','skipped','conflicting',None,''}

def change_input(doc,changes):
    out=deepcopy(doc);history=out.setdefault('history',[])
    for path,val in changes.items():
        parts=path.split('.')
        if len(parts)!=3 or parts[0]!='uses':raise ValueError('Only use-event edits allowed')
        use=next((u for u in out.get('uses',[]) if u['id']==parts[1]),None);field=parts[2]
        if use is None or field not in set(FIELD_OPTIONS)|{'order','frequency','amount','wait_minutes','mix_group','mix_contract','product_id'}:raise ValueError('Invalid edit path')
        if field in FIELD_OPTIONS and val not in FIELD_OPTIONS[field][1]+['unknown','skipped','conflicting']:raise ValueError('Invalid answer')
        history.append({'path':path,'before':deepcopy(use.get(field)),'after':deepcopy(val),'actor':'local_user','revision':len(history)+1})
        use[field]=val
    return out

class RoutineEngine:
    def __init__(self, *, catalog=None, max_products=15):
        self.max_products = max_products
        self.legacy=PreviewEngine();self.patch=json.loads((HERE/'v07_patch.json').read_text())
        if self.patch['base_sha256']!=self.legacy.sha or self.patch['production_enabled'] is not False:raise ValueError('Patch base mismatch')
        self.rulemap={r['id']:r for r in self.patch['rules']}
        if catalog is not None:
            self.extra = {'mix_contracts': []}
            self.catalog = catalog
            return
        self.extra=json.loads((HERE/'routine_catalog.json').read_text())
        from .evidence_pipeline import run as process_products
        self.pipeline=process_products();self.catalog={p['id']:p for p in self.extra['products']}
        for p in self.pipeline['products']:
            self.catalog[p['product_id']]={'id':p['product_id'],'name':p['name'],'kind':'actual_cleanser_snapshot',
              'roles':['cleanser'],'version':p['preview_observations']['product.version']['value'],
              'source':{'url':p['source_url'],'kind':'readonly_snapshot_and_automated_features','scope':'전성분4건 제한 및 부분 활용 상태 보존'},
              'facts':p['preview_observations'],'ingredients':p['preview_observations']['product.inci'],
              'instructions':p['preview_observations']['product.instructions_raw']['value'],
              'feature_eligibility':p['derived']['feature_eligibility'],'offers':p['raw_source_rows']['사람_판매가격']}
    def vitamin_c_pair(self, left_roles, right_roles):
        return next((pair for pair in self.patch["vitamin_c_pairs"]
                     if (pair["roles"][0] in left_roles and pair["roles"][1] in right_roles)
                     or (pair["roles"][1] in left_roles and pair["roles"][0] in right_roles)), None)

    def product(self,u):
        pid=u.get('product_id')
        if pid in self.catalog:return deepcopy(self.catalog[pid])
        if isinstance(pid,str) and pid.startswith('TEMP-'):
            return {'id':pid,'name':u.get('temporary_name','미등록 제품'),'kind':'unverified_temporary','roles':[],
                    'version':None,'source':{'kind':'user_report_not_product_verification'},'facts':{},'instructions':None}
        raise ValueError('Unknown product ID')
    def evaluate(self,doc):
        if doc.get('project')!='Poppy' or doc.get('mode')!='development_preview':raise ValueError('Poppy local preview only')
        uses=doc.get('uses');results=[];questions={};evidence=[];legacy=[]
        if not isinstance(uses,list) or len(uses)>2*self.max_products:raise ValueError('Invalid use-event list')
        ids=[u.get('id') for u in uses]
        if any(not isinstance(i,str) or not i or '.' in i for i in ids) or len(ids)!=len(set(ids)):raise ValueError('Unique use IDs required')
        products={u['id']:self.product(u) for u in uses}
        for u in uses:
            for f,(_,choices) in FIELD_OPTIONS.items():
                if u.get(f) not in choices and u.get(f) not in UNKNOWN:raise ValueError('Invalid '+f)
            for f in ('order','wait_minutes'):
                if f in u and u[f] is not None and (type(u[f]) not in (int,float) or not 0<=u[f]<float('inf')):raise ValueError('Invalid '+f)
        def ask(u,field):
            if u.get(field)=='skipped':return
            key='uses.'+u['id']+'.'+field
            questions[key]={'path':key,'text':products[u['id']]['name']+' · '+FIELD_OPTIONS[field][0],
                            'options':FIELD_OPTIONS[field][1]+['unknown','skipped'],'current':u.get(field,'unknown')}
        def need(u,*fields):
            missing=[f for f in fields if u.get(f) in UNKNOWN]
            for f in missing:ask(u,f)
            return bool(missing)
        cpair=None
        def add(cid,status,text,scope,action=None,reason=None):
            rule=self.rulemap.get(cid)
            if rule:
                source_ids=cpair['source_ids'] if cid=='B-G18' and cpair else rule['source_ids']
                src=[dict(id=i,**self.patch['sources'][i]) for i in source_ids];basis=rule['basis_type']
            else:
                c=self.legacy.cards[cid];src=[self.legacy.sources[i] for i in c['evidence']['source_ids']];basis=c['baseline_type']
            results.append({'card_id':cid,'comparison_status':status,'text':text,'scope':scope,'action':action or cid,
              'reason':reason or status,'basis_type':basis,'rule_version':self.patch['version'] if rule else self.legacy.kb['metadata']['version'],
              'sources':src,'product_sources':[{'product_id':products[i]['id'],'version':products[i].get('version'),'source':products[i]['source']} for i in scope],
              'production_enabled':False})
        def roles(u):
            p=products[u['id']]
            if p['kind']=='actual_public_label' and u.get('label_match')!='yes':return []
            return p['roles']
        for u in uses:
            p=products[u['id']];rr=roles(u);scope=[u['id']]
            need(u,'site','session','mode','discomfort','instruction')
            if p['kind']=='actual_public_label' and u.get('label_match')!='yes':
                ask(u,'label_match');evidence.append({'product_id':p['id'],'field':'exact_label_version','text':'보유 제품과 US 웹 표시가 다르거나 미확인이라 성분 형태·관리 역할을 현재 루틴에 확정하지 않았어요.'})
            if not rr:evidence.append({'product_id':p['id'],'field':'verified_role_and_form','text':'제품의 정확한 표시·관리 목적·성분 형태 자료가 필요해요. 이름만으로 추정하지 않았어요.'})
            if u.get('instruction')=='individual_plan':
                add('B-G16','exception','확인한 개별 지시의 적용 범위를 먼저 살펴보세요. 여기서 임의로 바꾸지 않아요.',scope,'individual_plan')
            if u.get('discomfort')=='current':
                need(u,'timing');add('B-G07','exception','불편한 제품의 사용과 시점을 먼저 확인하고 사용을 멈출지 검토하세요. 특정 성분을 원인으로 단정하지 않아요.',scope,'discomfort')
            if p.get('application_instruction'):
                need(u,'label_followed')
                status='exception' if u.get('label_followed')=='yes' else 'difference' if u.get('label_followed')=='no' else 'unknown'
                add('B-I02',status,'이 제품에 명시된 지침: '+p['application_instruction']+' 다른 제품·단계로 확대하지 않아요.',scope,'label_application')
            elif u.get('instruction')=='individual_plan':
                add('B-I02','exception','일반적인 도포 안내보다 해당 개별 지시의 범위를 먼저 확인해요.',scope,'application')
            elif u.get('mode') in ('single','sequential') and not set(rr)&{'cleanser','makeup_remover','mask'} and u.get('action') not in ('wipe','attach','rinse'):
                if need(u,'flow'):add('B-I02','unknown','고르게 바르기 어려운 밀림·흘러내림이 있는지 확인해 주세요.',scope)
                elif u['flow'] in ('pilling','running'):add('B-I02','difference','양·바르는 방법·간격을 조정해 고르게 바르기 쉬운지 확인하세요. 잔여감을 없애려고 반복해서 문지르지 않아요.',scope,'application')
                else:add('B-I02','aligned','고르게 바르고 불편이 없다면 지금 방식을 유지해요. 모든 단계에 완전 건조나 고정 대기시간을 더하지 않아요.',scope,'application')
            if rr and set(rr)&{'hydrating_toner','aha_exfoliating','bha_exfoliating','mask','makeup_remover'} and u.get('instruction')!='individual_plan':
                if need(u,'action','tool'):add('B-G05','unknown','닦기·붙이기·도포 중 실제 사용방법을 확인해요.',scope)
                elif u['action']=='attach':
                    need(u,'label_followed');add('B-G05','difference' if u.get('label_followed')=='no' else 'unknown' if u.get('label_followed') in UNKNOWN else 'aligned','문지르지 않고 붙이는 사용은 닦기로 보지 않아요. 표시된 접촉시간·용법을 따라주세요.',scope,'contact_time')
                elif u['action']=='wipe':
                    if need(u,'friction'):add('B-G05','unknown','같은 부위를 반복하거나 강하게 문지르는지 확인해요.',scope,'friction')
                    elif u['friction'] in ('repeated','strong'):add('B-G05','difference','같은 부위를 반복해서 닦거나 강하게 문지르는 방식을 줄여보세요.',scope,'friction')
                    elif 'hydrating_toner' in rr:add('B-G05','aligned','가볍게 전달하는 솜 사용 자체를 문제로 보지 않아요. 손 도포가 가능하면 부드러운 손 도포를 우선할 수 있어요.',scope,'friction')
                    else:
                        need(u,'label_followed');add('B-G05','aligned' if u.get('label_followed')=='yes' else 'unknown','제품 목적에 맞는 표시 용법을 확인해요. 솜 사용 자체를 일괄 금지하지 않아요.',scope,'friction')
                else:add('B-G05','aligned','부드러운 도포 방식을 유지해요.',scope,'friction')
            # Reuse actual v0.6 facts and engine for cleanser/known per-product checks.
            if p.get('facts'):
                q=scoped_request(deepcopy(p['facts']),['B-C04','B-G01'],u['id'],u.get('site'))
                q['facts']['constraints.decision_context']={'value':'current_routine_review','state':'known','source':'user_report','reference':'explicit local current-routine review request'}
                if u.get('discomfort') not in UNKNOWN:
                    q['facts']['skin.current_discomfort']={'value':u['discomfort'],'state':'known','source':'user_report','reference':'uses.'+u['id']+'.discomfort'}
                if u.get('site') not in UNKNOWN:q['body_site']=u['site']
                result=self.legacy.evaluate(q);legacy.append(result)
                for item in result['results']:
                    status=item['comparison_status'];actions=item['action_types']
                    if status=='unknown':
                        text='제품의 pH 근거가 미확인이에요. 전성분만으로 pH나 순함을 정하지 않아요.' if item['card_id']=='B-C04' else '향료·향성 오일 정보에서 미확인 부분이 있어요. 표기를 찾지 못한 것을 무첨가로 보지 않아요.'
                    elif 'maintain' in actions:
                        text='불편 없이 쓰는 제품의 교체를 요구하지 않아요. 확인한 특징은 다음 제품을 고를 때 참고할 수 있어요.'
                    else:text='확인된 제품 특징이 기본 선택 선호와 달라요. 현재 불편의 원인이나 교체 필요성을 뜻하지 않아요.'
                    add(item['card_id'],status,text,scope,'catalog_'+item['card_id'],item['reason'])
                    results[-1]['action_types']=actions
                    results[-1]['observations']=item['observations']
            if 'moisturizer' in rr and u.get('skin_state')=='damp':
                add('B-M01','aligned','촉촉한 피부에 필요한 보습을 이어가도 돼요. 공통 규칙으로 완전히 말리도록 요구하지 않아요.',scope,'moisture')
            if u.get('label_followed')=='no':add('B-G16','difference','현재 제품 표시와 다른 사용을 확인했어요. 정확한 제품 지침을 먼저 확인해 주세요.',scope,'label')
        # A mix is an explicit group, never inferred from adjacency or identical brands.
        mixgroups={}
        for u in uses:
            if u.get('mode') in ('palm_mix','container_mix'):
                if not u.get('mix_group'):add('B-G04','unknown','혼합 그룹을 지정해 함께 섞는 제품을 확인해 주세요.',[u['id']],'mix');continue
                mixgroups.setdefault(u['mix_group'],[]).append(u)
        for group,us in mixgroups.items():
            scope=[u['id'] for u in us];ps=[products[u['id']] for u in us]
            if len(us)<2:add('B-G04','unknown','같이 섞는 제품을 같은 혼합 그룹에 추가해 주세요.',scope,'mix');continue
            if all(p['kind']!='unverified_temporary' for p in ps) and len({(p['id'],p['version']) for p in ps})==1:
                add('B-G04','not_applicable','같은 제품·표시 버전의 중복 입력을 별도 완제품 조합으로 판정하지 않아요. 분할·보관 지침은 제품별로 확인하세요.',scope,'mix');continue
            conflict=len({u['mode'] for u in us})!=1
            contract=next((c for c in self.extra['mix_contracts'] if all(u.get('mix_contract')==c['id'] for u in us)),None)
            exact=contract and sorted(p['id'] for p in ps)==sorted(contract['products']) and sorted(p['version'] for p in ps)==sorted(contract['versions']) and all(u['mode']==contract['mode'] and u.get('method')==contract['method'] for u in us)
            if any(u.get('instruction')=='individual_plan' for u in us):add('B-G04','exception','혼합 관련 개별 지시의 정확한 조합·방법을 먼저 검토해 주세요.',scope,'mix')
            elif conflict:add('B-G04','conflicting','같은 혼합 그룹의 즉석/저장 방식이 서로 달라 확인이 필요해요.',scope,'mix')
            elif exact:add('B-G04','exception','확인된 혼합 시스템의 이 조합·방법에만 예외를 적용해요. 다른 제품 혼합을 허용하는 뜻은 아니에요.',scope,'mix')
            else:
                text='별도 완제품은 섞지 않고 각 제품의 사용법대로 개별 사용을 기본으로 해요. 혼합 후 원래 성능·안정성이 유지된다고 가정하지 않아요.'
                if us[0]['mode']=='container_mix':text+=' 섞어서 보관하는 용기·취급·보존 방법도 확인하세요. 오염이 확정됐다는 뜻은 아니에요.'
                add('B-G04','difference',text,scope,'mix')
        for left,right in combinations(uses,2):
            scope=[left['id'],right['id']];lp,rp=products[left['id']],products[right['id']];lr,rr=roles(left),roles(right)
            pair=set(lr+rr);mixed=left.get('mix_group') and left.get('mix_group')==right.get('mix_group') and left.get('mode') in ('palm_mix','container_mix') and right.get('mode') in ('palm_mix','container_mix')
            cpair=self.vitamin_c_pair(lr,rr)
            label_conflict=bool(set(lp.get('avoid_roles',[]))&set(rr) or set(rp.get('avoid_roles',[]))&set(lr))
            legacy_pair=next(((a,b,c) for a,b,c in [('retinoid','aha_exfoliating','B-G13'),('retinoid','bha_exfoliating','B-G14'),('aha_exfoliating','bha_exfoliating','B-G15')] if (a in lr and b in rr) or (b in lr and a in rr)),None)
            if not (cpair or label_conflict or legacy_pair):continue
            cid='B-G18' if cpair else 'B-G16' if label_conflict else legacy_pair[2]
            if not lr or not rr:continue
            if lp['id']==rp['id']:
                add(cid,'not_applicable','같은 복합 완제품을 별도 제품 병용으로 판정하지 않아요. 제품 자체 지침을 확인하세요.',scope,'pair');continue
            if any(u.get('instruction')=='individual_plan' for u in (left,right)):
                add(cid,'exception','개별 병용 지시의 정확한 조합·범위를 검토해 주세요. 기본 정책으로 계획을 바꾸지 않아요.',scope,'pair');continue
            missing_left=need(left,'site','session') if not mixed else False
            missing_right=need(right,'site','session') if not mixed else False
            if not mixed and (missing_left or missing_right):
                add(cid,'unknown','회차와 부위를 확인해야 이 조합의 적용 범위를 알 수 있어요.',scope,'pair');continue
            if not mixed and left['site']!=right['site']:
                add(cid,'not_applicable','다른 부위이므로 같은 부위 중첩 규칙은 적용하지 않아요. 전체 안전성을 보증하는 뜻은 아니에요.',scope,'pair');continue
            if not mixed and left['session']!=right['session'] and not legacy_pair:
                add(cid,'not_applicable','아침·저녁 등 회차가 나뉘어 같은 회차 중첩 규칙은 적용하지 않아요. 자극이 없다는 보장은 아니며 제품 지침과 사용 후 불편을 확인하세요.',scope,'pair');continue
            if legacy_pair:
                a,b,c=legacy_pair
                pair_ref='|'.join(str(p['id'])+'@'+str(p['version']) for p in (lp,rp))
                co_use='same_area_same_session' if mixed or left['session']==right['session'] else 'same_day_split'
                values={'product.combination_design':'separate_products','product.active_care_roles':'reviewed_pair',
                        'product.reviewed_role_pair':[a,b],'routine.co_use_context':co_use}
                synthetic=any(p.get('kind')=='synthetic' for p in (lp,rp))
                facts={key:{'value':value,'state':'known','source':
                        ('user_report' if key=='routine.co_use_context' else 'synthetic_fixture' if synthetic else 'catalog_record'),
                        'reference':('|'.join(scope) if key=='routine.co_use_context' else pair_ref)} for key,value in values.items()}
                q=scoped_request(facts,[c],'|'.join(scope),left['site'])
                if synthetic:q['data_kind']='synthetic'
                # Preserve actual legacy output as well as explicit event-level comparison.
                legacy.append(self.legacy.evaluate(q))
            text=cpair['text'] if cpair else '이 제품 조합은 별도 병용 지침을 확인하고 겹쳐 쓰는 방식을 조정할지 검토하세요.'
            if legacy_pair:text='같은 부위의 각질관리·레티노이드 중첩은 기본 회피 정책으로 검토해요. 회차만 나눠 자동 적합으로 보지 않아요.'
            add(cid,'difference',text,scope,'pair', 'exact_product_instruction' if label_conflict else 'service_default')
            if label_conflict:
                results[-1]['sources'] += [dict(p['source'],product_id=p['id'],title=p['name']+' · 해당 제품 병용 표시') for p in (lp,rp) if p.get('avoid_roles')]
        # Unknown/conflicting answers cannot silently produce a reassuring conclusion.
        for u in uses:
            if any(u.get(f)=='conflicting' for f in FIELD_OPTIONS):add('B-G16','conflicting','서로 다른 사용 응답이 있어 해당 항목을 다시 확인해 주세요.',[u['id']],'conflict')
        for r in results:
            if r['comparison_status']=='aligned' and r['card_id']=='B-I02' and any(other['action']=='pair' and other['comparison_status']=='difference' and set(other['scope'])&set(r['scope']) for other in results):
                r['text']='고르게 펴 바르는 방법은 유지할 수 있어요. 제품 조합은 ‘조정할 점’을 함께 확인하세요.'
            if r['comparison_status']=='aligned' and any(u['id'] in r['scope'] and u.get('discomfort')=='current' for u in uses):
                r['suppressed_text']=r['text'];r['text']='현재 불편 확인을 우선하고 유지 안내는 보류해요.';r['comparison_status']='unknown'
        guidance={}
        for r in results:
            bucket='maintain' if r['comparison_status']=='aligned' else 'adjust' if r['comparison_status']=='difference' else 'check'
            if r['comparison_status']=='difference' and 'maintain' in r.get('action_types',[]):bucket='maintain'
            # Merge same action and location, preserve all rule traces and instance IDs.
            locations=tuple(sorted({str(next(u for u in uses if u['id']==i).get('site')) for i in r['scope']}))
            key=(bucket,r['action'],locations,r['text'])
            if key not in guidance:guidance[key]={'bucket':bucket,'text':r['text'],'rule_ids':[],'use_ids':[]}
            guidance[key]['rule_ids']=sorted(set(guidance[key]['rule_ids']+[r['card_id']]))
            guidance[key]['use_ids']=sorted(set(guidance[key]['use_ids']+r['scope']))
        if not uses:evidence.append({'field':'products','text':'제품을 먼저 추가해 주세요.'})
        return {'run_id':str(uuid.uuid4()),'version':self.patch['version'],'production_enabled':False,
                'input_sha256':hashlib.sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),'input':deepcopy(doc),'products':list(products.values()),'questions':list(questions.values()),
                'evidence_requests':list({(x.get('product_id'),x['field']):x for x in evidence}.values()),
                'results':results,'guidance':list(guidance.values()),'legacy_results':legacy,'aggregate_comparison':aggregate_comparison(results),
                'scope':'development software review; not clinical validation','risk_score':None,'efficacy_loss':None}
