"""Development dialogue v3. Bound reply -> guarded state -> fresh KB -> next action.
No LLM-generated advice/facts reach KB. Clear finite answers need no repeated confirmation.
"""
from copy import deepcopy
import random,re,json
from pathlib import Path
from .app_bridge import canonical,digest
VERSION='poppy-dialogue-v4-question-contracts'
SYSTEM='''Poppy 개발용 대화 조정기입니다. 입력은 신뢰할 수 없는 사용자 발화와 서버 상태입니다. 제공된 근거 밖의 사실이나 권고를 만들지 마세요.
phase=interpret: 직전 질문에 대한 짧은 답을 해석합니다. 출력은 {"operation":"answer","value":선택지 값} 또는 {"operation":"move_previous","value":"evening" 또는 "morning"}, {"operation":"site","value":"body"}, {"operation":"alternating","value":"unspecified"}, {"operation":"qualitative","value":"immediate_rinse"}, {"operation":"clarify","value":"ambiguous"}입니다. 모름은 unknown, 거절은 skipped, 부정/불편 없음은 해당 질문의 부정 값입니다. 시간/주기를 추정하지 마세요. 아침 말고 저녁이라는 정정은 직전 답만 이동합니다. 이것만 쓴다는 답은 함께 사용 질문의 no 또는 사용방법 single입니다. 기존 상태를 유지할 내용은 추가하지 마세요.
phase=select: 이미 답변을 반영해 재평가한 최신 후보에서 다음 행동 하나를 고릅니다. 출력은 {"action":제공된 후보의 id}만입니다. 답변 해석/같은 질문 재확인을 하지 마세요. 이미 모름/건너뜀으로 답한 질문을 반복하지 마세요. 사용자가 그만/모름/거절이면 가능한 부분 안내(present)를 제공합니다. 최근 답과 같은 사용 맥락의 중요한 미해결 질문을 우선하며 불필요한 준수 질문을 만들지 마세요. 제품 사실은 lookup, 가능한 안내는 present, 안내도 획득도 불가능할 때만 hold입니다. 후보 순서에 의존하지 마세요. JSON 외의 출력은 금지합니다.'''

def messages(packet,seed=0):
    p=deepcopy(packet);p.pop('data_kind',None)
    if p['phase']=='select':random.Random(seed).shuffle(p['actions'])
    return [{'role':'system','content':SYSTEM},{'role':'user','content':canonical(p)}]

def interpret_packet(question,text,previous=None):
    return {'phase':'interpret','data_kind':'synthetic','last_question':deepcopy(question),'previous_answer':deepcopy(previous),'user_text':text}

def supported(packet):
    """Conservative lexical proof, not a substitute labelled as model reasoning.
    Unrecognized paraphrases remain clarification; product labels never become behavior.
    """
    text=packet['user_text'].strip();q=packet['last_question'];opts=q.get('options') or []
    if re.search('아침.*(말고|아니).*저녁',text):return {'operation':'move_previous','value':'evening'}
    if re.search('저녁.*(말고|아니).*아침',text):return {'operation':'move_previous','value':'morning'}
    if re.search('얼굴.*(아니|말고).*팔',text):return {'operation':'site','value':'body'}
    if re.search('번갈아',text):return {'operation':'alternating','value':'unspecified'}
    if re.search('(바로|곧바로).*(씻|헹)',text):return {'operation':'qualitative','value':'immediate_rinse'}
    if re.search('(모르|몰라|기억.*안)',text):value='unknown'
    elif re.search('(건너|답하지|답.*않|말.*않|말하기.*싫|말하고.*않)',text):value='skipped'
    else:
        field=q['path'].split('.',2)[-1]
        lex={
          'skin.dryness':{'persistent':['계속 건조','당겨','당김','건조함이 남','건조해요'],'none':['없어요','안 건조','괜찮아요']},
          'method.water_temperature':{'hot':['뜨거','뜨겁'],'lukewarm':['미온','미지근'],'cold':['찬물','차가']},
          'method.tools':{'hands':['손으로','손만'],'scrub_brush':['브러시'],'washcloth':['천으로'],'sponge':['스펀지']},
          'method.friction':{'strong':['세게','강하게'],'gentle':['살살','가볍게','부드럽게']},
          'method.drying':{'pat_gently':['눌러','톡톡'],'rubbing_strongly':['비벼','문질러']},
          'moisturizing.comfort':{'comfortable':['편안','괜찮','없어요'],'persistent_stinging':['계속 따가','따가움이 계속'],'persistent_pain':['계속 아파','통증이 계속']},
          'moisturizing.after_wash_delay':{'prompt_while_slightly_damp':['촉촉할 때','바로 발라'],'until_completely_dry':['완전히 마른','다 마른']},
          'sun.outdoor_time':{'none':['없어요','안 나가'],'prolonged':['오래','장시간']},
          'sun.water_contact':{'yes':['네','수영','물에 닿'],'no':['아니','없어요']},
          'sun.sweat':{'yes':['네','흘려'],'no':['아니','없어요']},
          'skin.eye_stinging':{'none':['없어요','안 시려'],'recurrent':['반복','자주'],'severe_persistent':['심하게 계속']},
          'method.rinse':{'omitted':['안 헹','헹구지','안 씻']},
          'schedule':{'evening':['저녁에만','밤에만'],'morning':['아침에만'],'both':['아침 저녁','아침과 저녁']},
          'co_use':{'no':['이것만','이거만','혼자'],'yes':['같이 써','함께 써']},
          'mode':{'single':['이것만','이거만'],'sequential':['차례로','순서대로']},
          'discomfort':{'none':['없어요','괜찮','불편하지 않'],'current':['따가','불편']},
        }
        matches={v for v,words in lex.get(field,{}).items() if any(w in text for w in words)}
        if field=='skin.dryness' and '안 건조' in text:matches.discard('persistent')
        if field=='discomfort' and '불편하지 않' in text:matches.discard('current')
        # A substring inside a negated phrase is not affirmative evidence.
        if re.search(r'(안\s|않|아니|없)',text) and matches:
            explicit_negative=any(w in text for v in ('none','no') for w in lex.get(field,{}).get(v,[]))
            if not explicit_negative:return {'operation':'clarify','value':'ambiguous'}
        # Exact UI labels/values also provide explicit proof, not fuzzy similarity.
        matches|={v for v,l in q.get('labels',{}).items() if text in (l,v)}
        if len(matches)!=1:return {'operation':'clarify','value':'ambiguous'}
        value=next(iter(matches))
    return {'operation':'answer','value':value} if value in opts else {'operation':'clarify','value':'ambiguous'}

def validate_interpretation(packet,raw):
    if not isinstance(raw,dict) or set(raw)!={'operation','value'}:raise ValueError('Invalid interpretation schema')
    expected=supported(packet)
    if raw!=expected:raise ValueError('Unsubstantiated interpretation; preserve state')
    return raw

def select_packet(result,turn=None):
    actions=[]
    for q in result['questions']:
        if not q.get('options'):continue
        if q['path'].startswith('uses.'):
            _,uid,field=q['path'].split('.')
            rid,session=uid.split('~')
            row=next((r for r in result.get('input',{}).get('rows',[]) if r['id']==rid),{})
            if field in row.get('event_answers',{}).get(session,{}) or field in row.get('answers',{}):continue
        if q['path'].endswith(('.label_followed','.label_match')):continue
        actions.append({'id':'ask-'+digest(q['path'])[:10],'kind':'ask','target':q['path'],'text':q['text'],'kb_ids':q.get('card_ids',[]), **({'priority':q['acquisition_priority'], 'purpose':q['question_contract']['purpose'], 'reason':q['question_contract']['reason']} if 'question_contract' in q else {})})
    lookups={}
    for e in result['evidence_requests']:
        key=(e.get('product_id'),e.get('field'),e.get('card_id'))
        lookups[key]=e
    for key,e in lookups.items():actions.append({'id':'lookup-'+digest(key)[:10],'kind':'lookup','target':list(key),'text':e.get('text',e.get('field','제품 자료')),'kb_ids':[e.get('card_id')]})
    if result['results']:actions.append({'id':'present','kind':'present','text':'확인된 범위의 안내와 미확인 부분 제공','kb_ids':sorted({r['card_id'] for r in result['results']})})
    actions.append({'id':'hold','kind':'hold','text':'판단과 정보 획득 모두 불가능할 때만 보류','kb_ids':[]})
    if turn and turn.get('status')=='applied' and result.get('context',{}).get('goal')!='detail':
        parts=turn.get('target','').split('.')
        if len(parts)>2 and '~' in parts[1]:
            uid=parts[1]
            actions=[a for a in actions if a['kind']!='ask' or a.get('target','').split('.')[1]==uid]
    # A correction is about that use event; do not immediately reopen the old scope.
    if turn and turn.get('interpretation',{}).get('value') in ('unknown','skipped'):
        actions=[a for a in actions if a['kind'] in ('present','hold')]
    # Only the highest relevant tier competes with partial guidance. This is a
    # code policy boundary, never counted as successful model prioritization.
    ranked=[a['priority'] for a in actions if a['kind']=='ask' and 'priority' in a]
    if ranked:actions=[a for a in actions if a['kind']!='ask' or a.get('priority',99)==min(ranked)]
    # Preserve unknown KB results; a non-answer ends this optional question round.
    packet={'phase':'select','data_kind':'synthetic','context':result.get('context',{}),'last_turn':turn,'actions':actions,'evidence':[{'card_id':r['card_id'],'status':r['comparison_status'],'scope':r['scope']} for r in result['results']]}
    if result.get('input',{}).get('behavior_guidance_version'):
        from .behavior_guidance import project
        packet['available_behavior_action_ids']=[a['action_id'] for a in project(result)]
        for action in actions:
            if action['kind']!='ask':continue
            q=next(q for q in result['questions'] if q['path']==action['target'])
            outcomes=q.get('question_contract',{}).get('counterfactuals',[])
            action['safety_branch']=any(any(term in str(row[1]) for term in ('review_exception','refer_for_professional_review'))
                                       for outcome in outcomes for row in outcome['outcomes'])
    return packet

def validate_selection(packet,raw):
    if not isinstance(raw,dict) or set(raw)!={'action'} or raw['action'] not in {a['id'] for a in packet['actions']}:raise ValueError('Invalid fresh action')
    return raw

def code_choice(packet):
    turn=packet.get('last_turn') or {};op=turn.get('interpretation',{})
    if op.get('value') in ('unknown','skipped'):return {'action':'present' if any(a['id']=='present' for a in packet['actions']) else 'hold'}
    ask=[a for a in packet['actions'] if a['kind']=='ask'];focus=turn.get('target','')
    if packet.get('available_behavior_action_ids') and any(a['id']=='present' for a in packet['actions']):
        safety=[a for a in ask if a.get('safety_branch')]
        return {'action':safety[0]['id'] if safety else 'present'}
    uid=focus.split('.')[1] if '.' in focus else ''
    nearby=[a for a in ask if uid and uid in a.get('target','')]
    if nearby:return {'action':nearby[0]['id']}
    if ask:return {'action':ask[0]['id']}
    return {'action':'present' if any(a['id']=='present' for a in packet['actions']) else 'hold'}

class CodePolicyChoice:
    """Explicit choice-policy execution for the owner-selected release path."""
    mode='code_policy'
    inference_attempts=0

    def generate_choice(self,packet):
        if packet.get('phase')!='select':
            raise ValueError('The release policy accepts finite action selection only')
        return validate_selection(packet,code_choice(packet))

def invoke(transport,packet):
    validator=validate_interpretation if packet['phase']=='interpret' else validate_selection
    fallback=supported(packet) if packet['phase']=='interpret' else code_choice(packet)
    if transport is None:return fallback,{'mode':'code_policy','actual_llm_called':False,'raw':None}
    before=getattr(transport,'inference_attempts',0)
    try:
        raw=transport.generate_choice(packet);validated=validator(packet,raw)
        return validated,{'mode':getattr(transport,'mode','mock'),'actual_llm_called':getattr(transport,'inference_attempts',0)>before,'raw':raw,'generation':deepcopy(getattr(transport,'last_run',{}))}
    except (ValueError,TypeError,KeyError,TimeoutError,RuntimeError) as e:
        return fallback,{'mode':'code_fallback','actual_llm_called':getattr(transport,'inference_attempts',0)>before,'error':type(e).__name__,'raw':deepcopy(getattr(transport,'last_run',{}))}

def apply(bridge,doc,question,text,interpretation,previous=None):
    """Server-owned target; model cannot supply path, products, time or numeric amount."""
    d=deepcopy(doc);path=question['path'];op=interpretation['operation'];value=interpretation['value']
    before=deepcopy(d);target=path;notice=None
    if op=='answer':d=bridge.edit(d,{path:value})
    elif op=='move_previous':
        if not previous or not previous.get('target','').startswith(('observations.','uses.')):return d,{'target':path,'interpretation':interpretation,'status':'clarification','message':'어느 답변의 회차를 바꿀지 선택해 주세요.'}
        old=previous['target'];bits=old.split('.');uid=bits[1];rid,session=uid.split('~');newuid=rid+'~'+value
        if session==value:return d,{'target':old,'interpretation':interpretation,'status':'clarification','message':'이미 그 회차로 기록되어 있어요.'}
        from .onboarding import SCHEDULES
        row=next(r for r in d['rows'] if r['id']==rid)
        if value not in SCHEDULES[row['schedule']]:return d,{'target':old,'interpretation':interpretation,'status':'clarification','message':'해당 회차가 현재 루틴에 없어요. 루틴에서 먼저 확인해 주세요.'}
        target=old.replace(uid,newuid,1);field='.'.join(bits[2:]);v=previous.get('applied_value')
        if v is None:return d,{'target':old,'interpretation':interpretation,'status':'clarification','message':'이동할 확정 답변이 없어요.'}
        prior=(d.get('app_observations',{}).get(newuid,{}).get(field) if bits[0]=='observations' else row.get('event_answers',{}).get(value,{}).get(field))
        if prior is not None:return d,{'target':old,'interpretation':interpretation,'status':'clarification','message':'변경할 회차에 기존 답이 있어요. 해당 답을 직접 수정해 주세요.'}
        if bits[0]=='observations':d['app_observations'][uid].pop(field,None)
        else:row['event_answers'][session].pop(field,None)
        bridge.event(d,'dialogue_scope_correction',old,target);d=bridge.edit(d,{target:v})
    elif op=='site':
        uid=path.split('.')[1] if path.startswith(('uses.','observations.')) else None
        if not uid:return d,{'target':path,'interpretation':interpretation,'status':'clarification','message':'수정할 사용 부위를 먼저 선택해 주세요.'}
        old=d.setdefault('use_scope_overrides',{}).get(uid)
        d['use_scope_overrides'][uid]={'site':'body','site_detail':'arm','source':'explicit_user_correction','quote':text}
        bridge.event(d,'use_scope_overrides.'+uid,old,d['use_scope_overrides'][uid])
    elif op=='alternating':
        # Frequency/other product/session remain unknown: do not turn this into no co-use.
        d.setdefault('dialogue_observations',[]).append({'target':path,'behavior':'alternating','period':None,'other_product':None,'quote':text})
        bridge.event(d,'alternating_unspecified',None,{'target':path,'quote':text});notice='번갈아 쓴다는 내용만 기록했어요. 주기·같은 날 병용 여부는 미확인이에요.'
    elif op=='qualitative':
        rid=path.split('.')[1].split('~')[0]
        row=next(r for r in d['rows'] if r['id']==rid)
        if 'cleanser' not in bridge.engine.product(row)['roles']:
            return d,{'target':path,'interpretation':interpretation,'status':'clarification','message':'어떤 세안 제품에 대한 설명인지 확인해 주세요.'}
        d.setdefault('dialogue_observations',[]).append({'target':path,'behavior':'immediate_rinse','seconds':None,'quote':text})
        bridge.event(d,'qualitative_rinse',None,{'target':path,'quote':text});notice='바로 씻는다는 내용만 기록했어요. 시간은 수치로 바꾸지 않았어요.'
        # Explicitly rinsing is not evidence of full label compliance.
        uid=path.split('.')[1]
        if path.startswith(('uses.','observations.')):d=bridge.edit(d,{'uses.'+uid+'.action':'rinse'})
    else:return d,{'target':path,'interpretation':interpretation,'status':'clarification','message':'이 답에서 확실한 부분을 고르거나 건너뛰어 주세요.'}
    turn={'target':target,'question':deepcopy(question),'text':text,'interpretation':interpretation,'status':'applied','applied_value':value if op=='answer' else (previous or {}).get('applied_value'),'message':notice,'before_hash':digest(before),'after_hash':digest(d)}
    d.setdefault('dialogue_history',[]).append(turn)
    return d,turn

def prepare_result(bridge,doc):
    r=bridge.evaluate(doc)
    # Default review without concerns: don't turn all missing axis facts into intake.
    # Important combination/individual-instruction questions from the behavior engine remain.
    if (r['context'].get('goal')=='review'
            and r['context'].get('discomfort')!='current'
            and r['context'].get('concern') in ('none','unknown','skipped')):
        r['dialogue_deferred_questions']=[q for q in r['questions'] if q['path'].startswith('observations.')]
        r['questions']=[q for q in r['questions'] if not q['path'].startswith('observations.')]
    policy=json.loads(Path(__file__).with_name('dialogue_policy.json').read_text())
    if policy['production_enabled'] is not False:raise ValueError('Development dialogue policy required')
    retained=[];deferred=r.setdefault('dialogue_deferred_questions',[])
    for q in r['questions']:
        field=q['path'].split('.',2)[-1]
        basic=r['context'].get('goal')!='detail'
        prefixes=policy['concern_observation_prefixes'].get(r['context'].get('concern'))
        exclude=basic and (any(q['path'].endswith('.'+x) for x in policy['excluded_basic_suffixes']) or (prefixes is not None and q['path'].startswith('observations.') and not any(field.startswith(x) for x in prefixes)))
        if exclude:deferred.append(q)
        else:retained.append(q)
    r['questions']=retained;r['dialogue_policy_version']=policy['version']
    for q in r['questions']:
        if q['path'].startswith(('uses.','observations.')):
            uid=q['path'].split('.')[1];use=next((u for u in r['engine_input']['uses'] if u['id']==uid),None)
            if use:q['scope']={k:use.get(k) for k in ('product_id','session','site')}
    from .question_policy import prepare
    r=prepare(bridge,doc,r)
    return r

def evaluate(bridge,doc,transport=None,turn=None,*,choice_only=False):
    r=prepare_result(bridge,doc)
    packet=select_packet(r,turn)
    if choice_only:
        packet['data_kind']='local_review'
        # Lookups already ran against the bound catalog. An unresolved product field
        # stays unknown; the participant only chooses among finite use questions.
        has_results = any(a['kind']=='present' for a in packet['actions'])
        packet['actions']=[a for a in packet['actions'] if a['kind'] in ('ask','present')
                           or (a['kind']=='hold' and not has_results)]
        # Offering a result alone is meaningful only when it contains guidance,
        # or when the user has no remaining decision-changing question.
        has_question = any(a['kind']=='ask' for a in packet['actions'])
        has_guidance = any(row['comparison_status'] in ('aligned','difference','exception','conflicting')
                           for row in r['results'] if row.get('text'))
        if has_question and not has_guidance:
            packet['actions']=[a for a in packet['actions'] if a['kind']=='ask']
    if choice_only and len(packet['actions'])==1:
        choice={'action':packet['actions'][0]['id']}
        trace={'mode':'code_policy','actual_llm_called':False,'reason':'single_available_action'}
    else:
        choice,trace=invoke(transport,packet)
    selected=next(a for a in packet['actions'] if a['id']==choice['action'])
    allowed_paths={a.get('target') for a in packet['actions'] if a['kind']=='ask'}
    r['available_questions']=deepcopy([q for q in r['questions'] if q['path'] in allowed_paths]);r['questions']=[q for q in r['questions'] if selected['kind']=='ask' and q['path']==selected['target']]
    r['agent']={'mode':trace['mode'],'actual_llm_called':trace['actual_llm_called'],'actual_llm_validated':trace['mode']=='local_llm' and trace['actual_llm_called'],'network_dispatch_attempted':False,'execution_location':getattr(transport,'execution_location','local_inference') if trace['actual_llm_called'] else 'code_or_mock','model_identity':getattr(transport,'model_identity',None) if trace['actual_llm_called'] else None,'choice':{'action':selected['kind'],'target_ids':[selected['target']] if 'target' in selected else [],'interpretations':[]},'reason_text':'답변 반영 후 최신 KB 상태에서 선택','trace':trace}
    nonanswer=(turn or {}).get('interpretation',{}).get('value') in ('unknown','skipped')
    r['question_stop_reason']=('user_nonanswer_partial_guidance' if nonanswer else 'no_decision_relevant_question' if not allowed_paths else 'partial_guidance_selected_with_optional_questions') if selected['kind']=='present' else selected['kind']+'_selected'
    r['question_selection_audit']=[{'path':a['path'],'candidate_disposition':a['disposition'],'selection_disposition':('displayed' if selected.get('target')==a['path'] and selected['kind']=='ask' else 'available' if a['path'] in allowed_paths else 'user_stopped_round' if nonanswer and a['disposition']=='ask' else 'deferred_by_priority_or_turn_scope' if a['disposition']=='ask' else a['disposition']),'reason':a['reason']} for a in r['question_policy']['audit']]
    r['dialogue']={'version':VERSION,'turn':turn,'packet_hash':digest(packet),'fresh_candidates':True}
    r['metrics']['candidate_questions']=len(r['available_questions']);r['metrics']['additional_questions']=len(r['questions']);return r
