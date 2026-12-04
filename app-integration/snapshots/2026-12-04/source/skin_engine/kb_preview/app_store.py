"""Account-scoped development store using the existing local JSON artifact pattern.
Synthetic developer sessions only; never accepts production credentials.
"""
from copy import deepcopy
from pathlib import Path
import json,os,secrets,threading,uuid
from .app_bridge import AppBridge,canonical,digest
from .app_agent import orchestrate
from . import action_review

class Conflict(ValueError):pass
class Unauthorized(ValueError):pass

class DevelopmentStore:
    def __init__(self,directory,bridge=None,*,agent_transport=None,dialogue_enabled=False,choice_only=False,question_selector=None,editorial=None,afa_enabled=False):
        self.path=Path(directory);self.path.mkdir(parents=True,exist_ok=True,mode=0o700);os.chmod(self.path,0o700)
        if choice_only and dialogue_enabled:
            raise ValueError('Select a single answer mode')
        if (question_selector is not None or editorial is not None) and (not choice_only or agent_transport is not None):
            raise ValueError('Editorial and AFA are only available with the finite-choice development policy')
        self.question_selector=question_selector
        self.editorial=editorial
        self.choice_only=choice_only
        self.agent_transport=agent_transport;self.dialogue_enabled=dialogue_enabled
        if agent_transport and getattr(agent_transport,"mode","mock")=="actual_llm":raise ValueError("Live app input is not authorized for external transmission; use an approved synthetic fixture harness")
        self.bridge=bridge or AppBridge();self.sessions={};self.lock=threading.RLock()
        self.afa = None
        if afa_enabled:
            if not choice_only or agent_transport or question_selector or dialogue_enabled:
                raise ValueError("AFA requires the local finite-choice development mode")
            from ..dev_afa.whole import development_bridge
            self.bridge = development_bridge(self.bridge)
            from ..dev_afa.decision import RoutineDecision, TOPICS
            self.afa_topics = {name: RoutineDecision(self.bridge, name) for name in TOPICS}
            self.afa = self.afa_topics["cleansing"]
    def login(self,account):
        if account not in ('developer-a','developer-b'):raise Unauthorized('Synthetic developer account only')
        with self.lock:
            # New login retires old session, including late requests.
            self.sessions={t:a for t,a in self.sessions.items() if a!=account}
            token=secrets.token_urlsafe(32);self.sessions[token]=account
            return {'token':token,'account':account,'scope':'local_development_not_OAuth'}
    def save_whole_review(self, account, state, payload):
        from ..dev_afa.whole import dispatch
        from ..dev_afa.store import now

        # Rebuild only from this account's confirmed draft and accepted answers.
        shown = dispatch(self.afa_topics, self.bridge, state, "open", payload)
        if (payload.get("binding") != shown["binding"]
                or type(payload.get("revision")) is not int or payload["revision"] != shown["revision"]):
            raise Conflict("답변이 바뀌었어요. 현재 결과를 확인해 주세요.")
        if shown["question"] is not None:
            raise Conflict("점검을 마친 뒤 저장해 주세요.")

        snapshot = {key: shown[key] for key in ("kind", "reason", "policy", "decisions", "withheld", "names")}
        if "hold_evidence" in shown:
            snapshot["hold_evidence"] = deepcopy(shown["hold_evidence"])
        snapshot["answers"] = [{"question": q["text"], "answer": q["choices"][q["value"]], "scope": q["scope"]}
                               for q in shown["controls"]]
        record_id = digest(["whole_routine_afa", shown["binding"], shown["revision"], snapshot])
        if record_id not in state["records"]:
            state["records"][record_id] = {
                "id": record_id, "evaluation_kind": "whole_routine_afa", "owner": account,
                "input": {"revision": state["current"]["revision"]}, "result": snapshot,
                "saved_at": now().isoformat(timespec="seconds"),
            }
            self.write(account, state)
        return {"id": record_id, "saved": True}

    def owner(self,token):
        if token not in self.sessions:raise Unauthorized('Session expired')
        return self.sessions[token]
    def read(self,account):
        path=self.path/(account+'.json')
        if path.exists():return json.loads(path.read_text())
        return {'portfolio':{'revision':0,'portfolio':{'version':'1.2.0','products':[],'periods':{'am':[],'pm':[]}}},'current':None,'records':{}}
    def write(self,account,state):
        tmp=self.path/(account+'.'+uuid.uuid4().hex+'.tmp')
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(canonical(state));f.flush();os.fsync(f.fileno())
        os.replace(tmp,self.path/(account+'.json'))
    def call(self,token,action,payload):
        with self.lock:
            account=self.owner(token);state=self.read(account);bridge=self.bridge
            if action.startswith("afa/"):
                if self.afa is None:
                    raise ValueError("사용 방법 점검이 꺼져 있어요.")
                if action.startswith("afa/whole/"):
                    from ..dev_afa.whole import dispatch
                else:
                    from ..dev_afa.store import dispatch
                if action == "afa/whole/save":
                    return self.save_whole_review(account, state, payload)
                response = dispatch(self.afa_topics, bridge, state, action.removeprefix("afa/whole/" if action.startswith("afa/whole/") else "afa/"), payload)
                self.write(account, state)
                return response
            if action=='logout':del self.sessions[token];return {'logged_out':True}
            if action=='catalog/search' and hasattr(bridge,'search'):
                return bridge.search(payload['query'])
            if action=='portfolio/read':return state['portfolio']
            if action=='portfolio/save':
                if payload['expectedRevision']!=state['portfolio']['revision']:raise Conflict('Portfolio revision changed')
                p=payload['portfolio'];self.validate_portfolio(p)
                state['portfolio']={'revision':state['portfolio']['revision']+1,'portfolio':deepcopy(p)};state['current']=None
                self.write(account,state);return state['portfolio']
            if action == "records/list":
                summaries = [{"id": key, "input_revision": rec["input"]["revision"], "evaluation_kind": rec["evaluation_kind"],
                              **({"saved_at": rec["saved_at"]} if "saved_at" in rec else {})}
                             for key, rec in state["records"].items()]
                return sorted(summaries, key=lambda rec: rec.get("saved_at", ""), reverse=True)
            if action=='records/read':
                if payload['id'] not in state['records']:raise Unauthorized('Record not found in this account')
                return state['records'][payload['id']]
            if action=='records/resume':
                record=state['records'].get(payload['id'])
                if not record:raise Unauthorized('Record not found in this account')
                if record['evaluation_kind'] == 'whole_routine_afa':
                    raise Conflict('저장 당시의 루틴 점검은 기록에서 확인해 주세요.')
                d=deepcopy(record['input'])
                if d['portfolio_fingerprint']!=digest(state['portfolio']['portfolio']):raise Conflict('Saved portfolio differs; start a current review')
                bridge.validate(d)
                bridge.event(d,'reopened_record',payload['id'],None)
                d['revision']=max(d['revision'],(state['current'] or {}).get('revision',0)+1)
                state['current']=d;state.pop('displayed_questions',None);state.pop('last_result',None);self.write(account,state);return d
            if action=='onboarding/draft':
                if not state['current']:state['current']=bridge.from_portfolio(state['portfolio']);self.write(account,state)
                return state['current']
            if self.choice_only and (action=='onboarding/utterance' or 'context_text' in payload.get('changes',{})):
                raise ValueError('이 점검에서는 화면의 선택지를 사용해 주세요.')
            doc=payload.get('input')
            if doc!=state['current'] or doc is None:raise Conflict('Stale input; current account draft required')
            if doc['portfolio_revision']!=state['portfolio']['revision']:raise Conflict('Portfolio changed')
            if action=='onboarding/move-use':
                card=(state.get('last_result') or {}).get('action_review') or {}
                rid=payload.get('row_id')
                if not card.get('allow_change') or not any(uid.split('~')[0]==rid for uid in card['scope']):
                    raise Conflict('사용 지침을 먼저 확인해 주세요.')
                row=next(r for r in doc['rows'] if r['id']==rid)
                destination=payload.get('session')
                if destination not in ('morning','evening') or destination==row['schedule']:
                    raise ValueError('변경할 사용 회차를 선택해 주세요.')
                portfolio=state['portfolio']['portfolio']
                slot='am' if destination=='morning' else 'pm'
                for period,ids in portfolio['periods'].items():
                    if period!=slot and row['product_id'] in ids:ids.remove(row['product_id'])
                if row['product_id'] not in portfolio['periods'][slot]:portfolio['periods'][slot].append(row['product_id'])
                self.validate_portfolio(portfolio)
                doc=bridge.edit(doc,{'rows.'+rid+'.schedule':destination,'rows.'+rid+'.order':portfolio['periods'][slot].index(row['product_id'])+1})
                state['portfolio']['revision']+=1
                doc['portfolio_revision']=state['portfolio']['revision']
                doc['portfolio_fingerprint']=digest(portfolio)
            elif action=='onboarding/confirm':doc=bridge.confirm(doc)
            elif action in ('onboarding/edit','onboarding/answer'):doc=bridge.edit(doc,payload['changes'])
            elif action not in ('onboarding/evaluate','onboarding/utterance','records/save','onboarding/change-intent','onboarding/review-reply','onboarding/revise-review'):raise ValueError('Unsupported app action')
            if self.afa and action in ("onboarding/edit", "onboarding/answer"):
                from ..dev_afa.store import now
                for path in payload["changes"]:
                    if path.startswith("observations."):
                        _, uid, field = path.split(".", 2)
                        observation = doc.get("app_observations", {}).get(uid, {}).get(field)
                        if observation:
                            observation["observed_at"] = now().isoformat()
            state['current']=doc
            if action in ('onboarding/confirm','onboarding/edit'):
                state.pop('displayed_questions',None);state.pop('last_result',None);self.write(account,state);return doc
            # Re-check at execution time too: a later adapter replacement must not
            # authorize transmission of the app's unrestricted local text.
            if self.agent_transport and getattr(self.agent_transport,'mode','mock')=='actual_llm':
                raise ValueError('Live app input is not authorized for external transmission')
            base=bridge.evaluate(doc)
            previous_card=(state.get('last_result') or {}).get('action_review') or {}
            editing=action=='onboarding/change-intent' or (action in ('onboarding/review-reply','onboarding/revise-review','records/save') and previous_card.get('editing',False))
            card=action_review.presentation(doc,base,editing)
            if action=='onboarding/change-intent' and (not card or card['kind']!='pair'):
                raise Conflict('현재 변경할 병용 안내가 없어요.')
            if action=='onboarding/revise-review':
                if not card or not card['can_revise'] or previous_card.get('key')!=card['key']:
                    raise Conflict('현재 답변을 다시 확인해 주세요.')
                doc=deepcopy(doc)
                old=doc['action_review_answers'].pop(card['key'])
                bridge.event(doc,'action_review_answers.'+card['key'],old,None)
                state['current']=doc
                base=bridge.evaluate(doc)
                card=action_review.presentation(doc,base,editing)
            if action=='onboarding/review-reply':
                value=payload.get('answer')
                if not card or previous_card.get('key')!=card['key'] or not previous_card.get('question') or value not in ('yes','no','skip'):
                    raise Conflict('현재 표시된 질문을 확인해 주세요.')
                doc=deepcopy(doc)
                doc.setdefault('action_review_answers',{})[card['key']]=value
                bridge.event(doc,'action_review_answers.'+card['key'],None,value)
                state['current']=doc
                base=bridge.evaluate(doc)
                card=action_review.presentation(doc,base,editing)
            if card:
                if action=='onboarding/utterance':raise Conflict('현재 표시된 선택지를 사용해 주세요.')
                result=action_review.attach(base,card)
                state['displayed_questions']=[]
                state['last_result']=deepcopy(result)
            elif self.choice_only:
                from .. import dev_kb_selection
                turn=None
                if action=='onboarding/answer' and len(payload['changes'])==1:
                    path,value=next(iter(payload['changes'].items()))
                    if any(q['path']==path and value in (q.get('options') or []) for q in state.get('displayed_questions',[])):
                        turn={'status':'applied','target':path,'interpretation':{'value':value}}
                previous=state.get('last_result') or {}
                if action in ('records/save','onboarding/evaluate') and previous.get('input_hash')==digest(doc) and previous.get('choice_only') and (
                    self.editorial is None or previous.get('editorial',{}).get('version')==self.editorial.version):
                    # A refresh does not open a new question round after an explicit skip.
                    result=previous
                else:
                    result=dev_kb_selection.evaluate(bridge,doc,self.agent_transport,turn,choice_only=True,question_selector=self.question_selector)
                    result['choice_only']=True
                state['displayed_questions']=deepcopy(result['questions'])
                state['last_result']=deepcopy(result)
            elif self.dialogue_enabled:
                from . import dialogue
                turn=None;interpret_trace=None
                if action=='onboarding/utterance':
                    text=payload.get('text','')
                    if not isinstance(text,str) or not 0<len(text.strip())<=1000:raise ValueError('Short local reply required')
                    displayed=state.get('displayed_questions',[])
                    previous=next((t for t in reversed(doc.get('dialogue_history',[])) if t.get('applied_value') is not None),None)
                    question=next((q for q in displayed if q['path']==payload.get('question_path')),None)
                    if question is None and previous and payload.get('question_path')==previous['target']:question=previous['question']
                    if question is None:raise Conflict('Reply target was not displayed; reevaluate')
                    packet=dialogue.interpret_packet(question,text,previous)
                    value,interpret_trace=dialogue.invoke(self.agent_transport,packet)
                    doc,turn=dialogue.apply(bridge,doc,question,text,value,previous)
                    state['current']=doc
                    base=bridge.evaluate(doc)
                    card=action_review.presentation(doc,base)
                if card:
                    result=action_review.attach(base,card)
                    result['dialogue']={'turn':turn,'policy':'approved_action_review'}
                elif action=='records/save' and state.get('last_result',{}).get('input_hash')==digest(doc):
                    result=state['last_result'] # preserve the exact displayed model decision; no extra generation
                else:result=dialogue.evaluate(bridge,doc,self.agent_transport,turn)
                if interpret_trace:result['dialogue']['interpretation_trace']=interpret_trace
                if turn and turn['status']=='clarification':result['questions']=displayed
                state['displayed_questions']=deepcopy(result['questions']);state['last_result']=deepcopy(result)
            else:
                if action=='onboarding/utterance':raise ValueError('Dialogue mode required')
                result=base;result['agent']=orchestrate(result,transport=self.agent_transport,user_text=doc.get('context_text',''))
            if not card and not (self.dialogue_enabled or self.choice_only):
                result['available_questions']=result['questions'];result['questions']=result['agent']['display_questions']
            result['metrics']['candidate_questions']=len(result['available_questions'])
            result['metrics']['additional_questions']=int(bool(card['question'])) if card else len(result['questions'])
            result['engine_question_stop_reason']=result['question_stop_reason']
            if not card:result['question_stop_reason']=('selected_questions_remain' if result['questions'] else
                'agent_'+result['agent']['choice']['action'] if result['available_questions'] else
                result['engine_question_stop_reason'])
            if self.editorial is not None:
                self.editorial.apply(result)
                state['last_result']=deepcopy(result)
            if action=='records/save':
                if result['confirmation_required']:raise ValueError('Visible summary confirmation required')
                if ((self.choice_only and result['questions'])
                        or (card and card['kind']=='eye' and card['question'])):
                    raise Conflict('표시된 질문에 답하거나 건너뛴 뒤 저장해 주세요.')
                id=digest({'input':doc,'kb':result['kb_sha256'],'policy':result['policy_version'],'implementation':result['implementation_fingerprint']})
                if self.dialogue_enabled or self.choice_only or card:id=digest({'evaluation_id':id,'displayed_result':result})
                record=state['records'].setdefault(id,{'id':id,'owner':account,'evaluation_kind':'kb_routine','input':deepcopy(doc),'result':result,'legacy_overwrite':False,'external_transmission':False})
                self.write(account,state);return {'id':id,'saved':True,'record':record}
            self.write(account,state);return result
    def validate_portfolio(self,p):
        if isinstance(p, dict) and p.get('version') == '1.3.0':
            from ..app_routine_portfolio import validate_portfolio
            validate_portfolio(p)
            if len(p['products']) > self.bridge.engine.max_products:
                raise ValueError('Development portfolio exceeds routine limit')
            return
        if not isinstance(p,dict) or p.get('version')!='1.2.0' or not isinstance(p.get('products'),list) or len(p['products'])>self.bridge.engine.max_products:raise ValueError('Invalid development portfolio')
        ids=[i['id'] for i in p['products']]
        if any(not isinstance(i,str) or not i or len(i)>200 or any(c in i for c in '.~/\\') for i in ids) or len(ids)!=len(set(ids)):raise ValueError('Invalid IDs')
        if set(p.get('periods',{}))!={'am','pm'}:raise ValueError('Invalid periods')
        for slot in p['periods'].values():
            if not isinstance(slot,list) or len(slot)!=len(set(slot)) or not set(slot)<=set(ids):raise ValueError('Invalid period product')
        for item in p['products']:
            if item.get('frequency') not in [str(n) for n in range(8)]+['unknown','user_does_not_remember','user_refused']:raise ValueError('Invalid frequency')
            if not isinstance(item.get('name'),str) or len(item['name'])>300:raise ValueError('Invalid product name')
