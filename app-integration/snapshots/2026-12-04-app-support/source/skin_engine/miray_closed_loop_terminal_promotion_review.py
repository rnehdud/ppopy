"""Explicit immutable promotion and single dispatch, synthetic local review only.

The retained complete new input remains the admission original. A separate loop
snapshot and immutable operation binding qualify it for the existing atomic
worker. No runtime registration, listener, grant, crypto adapter or scheduler.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from .app_history import _ref, _text
from .app_quota_operation import _issue_server_quota_operation_context, require_server_quota_operation_context
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_intake_decision_review import parse_review_intake_answers
from .miray_closed_loop_next_precheck_review import assert_next_precheck_review_only, next_input_precheck
from .miray_closed_loop_postgres import _db_time
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


def _hash(value):
    return 'sha256:'+hashlib.sha256(_json(value)).hexdigest()


def promotion_config():
    assert_next_precheck_review_only()
    c=load('miray_closed_loop_terminal_promotion_review')
    disk=json.loads((Path(__file__).parent/'config/miray_closed_loop_terminal_promotion_review.json').read_text())
    if (c!=disk or c['deployment_context']!='synthetic_test'
            or any(c[k] is not False for k in ('enabled','registered','automatic_retry','automatic_poll',
                'real_user_question_exposure_enabled','registration_confirms_actual_use'))):
        raise PermissionError('terminal promotion runtime is not approved')
    for name in ('miray_closed_loop_terminal_fresh_review','miray_closed_loop_next_review','miray_closed_loop_intake_review'):
        d=load(name)
        if d['enabled'] is not False or d['registered'] is not False:
            raise PermissionError('dependent terminal review activation is not approved')
    return c


def _rows(store,tx,sql,params):
    store._require_review_authority()
    return _returned_rows(store.execute(sql,params,transaction_id=tx,formatted=True))


def _one(rows):
    if len(rows)!=1:raise PermissionError('one intact terminal promotion parent required')
    return rows[0]


def _live_record(row,a,category,key):
    if (row['account_ref']!=a[0] or row['consent_ref']!=a[1] or row['category']!=category
            or row['encryption_key_ref']!=key or not a[3]<=_db_time(row['first_collected_at'])<=a[4]
            or (row['delete_after'] and _db_time(row['delete_after'])<=a[4])):
        raise PermissionError('live same-account same-consent terminal record required')
    a[5].add(row['record_ref'])


def _plain(store,row,a,aad,cfg):
    cipher=bytes.fromhex(row['ciphertext'])
    if not 0<len(cipher)<=cfg['max_ciphertext_bytes']:raise ValueError('bounded terminal ciphertext required')
    plain=store._decrypt_for_review(cipher,aad)
    if not isinstance(plain,bytes) or len(plain)>cfg['max_plaintext_bytes']:raise ValueError('bounded terminal plaintext required')
    return json.loads(plain)


def _request(answers,snapshot):
    parsed,complete=parse_review_intake_answers(answers)
    if not complete:raise ValueError('complete explicit new intake required')
    values={k:v['value'] for k,v in parsed.items()};consumer=load('consumer_api')
    request={'schema_version':consumer['request_schema_version'],'deployment_context':'synthetic_test',
        'confirmed_current_product_ids':[p['id'] for p in snapshot['payload']['portfolio']['products']],
        **{k:values[k] for k in ('product_context_status','care_priorities','aggravating_answers')},
        'survey':{k:values[k] for k in consumer['allowed_survey_fields']}}
    _validate_care_request(request);return request


def _bound_metadata(store,a,tx,table,column,key,limit):
    rows=_rows(store,tx,f'''SELECT r.record_ref,d.{column} AS correlation
        FROM care_sensitive.app_history_record r LEFT JOIN care_sensitive.{table} d USING(record_ref)
        WHERE r.account_ref=:account AND r.consent_ref=:consent
          AND (d.record_ref IS NOT NULL OR r.encryption_key_ref=:key)
        ORDER BY r.record_ref LIMIT :limit''',{'account':a[0],'consent':a[1],'key':key,'limit':limit+1})
    if len(rows)>limit or any(r['correlation'] is None for r in rows):
        raise PermissionError('bounded intact terminal input metadata required')


def read_retained_terminal_input(store,a,tx,terminal_next_ref):
    """Exact ciphertext/parent oracle independent of current selector recursion."""
    promotion_config();_ref(terminal_next_ref,'terminal next')
    f=load('miray_closed_loop_terminal_fresh_review');n=load('miray_closed_loop_next_review')
    i=load('miray_closed_loop_intake_review')
    for table,column,c in (('app_loop_terminal_fresh_input','fresh_ref',f),
            ('app_loop_next_admission','next_ref',n),('app_loop_next_intake','next_ref',i)):
        _bound_metadata(store,a,tx,table,column,c['encryption_key_ref'],promotion_config()['max_metadata_rows'])
    query='''SELECT d.*,r.account_ref,r.consent_ref,r.category,r.encryption_key_ref,
        r.first_collected_at,r.delete_after,encode(r.payload_ciphertext,'hex') AS ciphertext
        FROM care_sensitive.{table} d JOIN care_sensitive.app_history_record r USING(record_ref)
        WHERE d.{column}=:ref FOR SHARE OF d,r'''
    row=_one(_rows(store,tx,query.format(table='app_loop_terminal_fresh_input',column='terminal_next_ref'),{'ref':terminal_next_ref}))
    original=_one(_rows(store,tx,query.format(table='app_loop_next_admission',column='next_ref'),{'ref':terminal_next_ref}))
    _live_record(row,a,f['category'],f['encryption_key_ref']);_live_record(original,a,n['category'],n['encryption_key_ref'])
    episode=store._episode(a,tx,original['parent_decision_ref']);previous=episode['next_state']
    if previous is None or previous['ref']!=original['snapshot_ref']:raise ValueError('exact original followup required')
    op=_hash([n['purpose'],n['version'],*a[:2],episode['decision']['ref'],previous['ref']])
    old_context={'next_ref':_hash([n['version'],*a[:2],op,previous['payload']['portfolio_revision']]),
        'parent_decision_ref':episode['decision']['ref'],'snapshot_ref':previous['ref'],
        'portfolio_revision':previous['payload']['portfolio_revision']}
    if (original['next_ref']!=old_context['next_ref'] or original['operation_ref']!=op
            or original['record_ref']!=_hash([n['purpose'],n['version'],*a[:2],op,'original'])):
        raise ValueError('terminal original identity differs')
    old=_exact(_plain(store,original,a,_json([n['version'],original['record_ref'],*a[:2],terminal_next_ref,
        op,original['parent_decision_ref'],previous['ref'],_text(_db_time(original['first_collected_at']))]),n),
        {'version','context','operation_ref','full_inputs','manifest_digest'})
    old_full=_exact(old['full_inputs'],{'request','catalog','manifest','expected_manifest_digest'})
    _validate_care_request(old_full['request']);verify_review(old_full['manifest'],old_full['catalog'],expected_digest=old_full['expected_manifest_digest'])
    if (old['version']!=n['version'] or old['context']!=old_context or old['operation_ref']!=op
            or old['manifest_digest']!=old_full['expected_manifest_digest']
            or old_full['request']['deployment_context']!='synthetic_test'
            or old_full['request']['confirmed_current_product_ids']!=[p['id'] for p in previous['payload']['portfolio']['products']]):
        raise ValueError('terminal original ciphertext provenance differs')
    quota=_one(_rows(store,tx,'''SELECT account_ref,feature,status,created_at,settled_at
        FROM service.app_quota_usage WHERE operation_ref=:op''',{'op':op}))
    if (quota['account_ref']!=a[0] or quota['feature']!='routine_review'
            or quota['status'] not in f['permitted_terminal_statuses'] or quota['status']!=row['terminal_status']
            or not _db_time(quota['created_at'])<=_db_time(quota['settled_at'])<=_db_time(row['first_collected_at'])):
        raise PermissionError('intact original terminal outcome required')
    context={'terminal_next_ref':terminal_next_ref,'fresh_ref':_hash([f['purpose'],f['version'],*a[:2],terminal_next_ref,old_context]),
        'parent_decision_ref':original['parent_decision_ref'],'previous_snapshot_ref':previous['ref'],
        'portfolio_revision':old_context['portfolio_revision']}
    if (row['fresh_ref']!=context['fresh_ref'] or row['parent_decision_ref']!=original['parent_decision_ref']
            or row['previous_snapshot_ref']!=previous['ref'] or row['original_record_ref']!=original['record_ref']
            or row['record_ref']!=_hash([f['purpose'],f['version'],*a[:2],context['fresh_ref'],'retained-input'])):
        raise ValueError('retained fresh identity differs')
    parents=[episode['decision'],previous]
    for raw in (original,row):
        parents.append({'ref':raw['record_ref'],'collected_at':_text(_db_time(raw['first_collected_at'])),
            'delete_after':_text(_db_time(raw['delete_after'])) if raw['delete_after'] else None})
    intake=_rows(store,tx,query.format(table='app_loop_next_intake',column='next_ref'),{'ref':terminal_next_ref})
    if len(intake)>1:raise ValueError('one original complete intake required')
    if intake:
        ir=intake[0];_live_record(ir,a,i['category'],i['encryption_key_ref'])
        if (ir['parent_decision_ref']!=original['parent_decision_ref'] or ir['snapshot_ref']!=previous['ref']
                or ir['record_ref']!=_hash([i['purpose'],i['version'],*a[:2],terminal_next_ref])
                or not _db_time(previous['collected_at'])<=_db_time(ir['first_collected_at'])<=_db_time(original['first_collected_at'])):
            raise ValueError('original intake parent differs')
        prior=_exact(_plain(store,ir,a,_json([i['version'],ir['record_ref'],*a[:2],terminal_next_ref,
            original['parent_decision_ref'],previous['ref'],_text(_db_time(ir['first_collected_at']))]),i),{'version','context','answers','full_inputs'})
        if (prior['version']!=i['version'] or prior['context']!=old_context or prior['full_inputs']!=old_full
                or _request(prior['answers'],previous)!=old_full['request']):raise ValueError('original intake provenance differs')
        parents.append({'ref':ir['record_ref'],'collected_at':_text(_db_time(ir['first_collected_at'])),
                        'delete_after':_text(_db_time(ir['delete_after'])) if ir['delete_after'] else None})
    for p in parents:
        if (_time(p['collected_at'])>_db_time(row['first_collected_at'])
                or (p['delete_after'] and (row['delete_after'] is None or _db_time(row['delete_after'])>_time(p['delete_after'])))):
            raise ValueError('fresh input cannot extend its earliest original parent')
    data=_exact(_plain(store,row,a,_json([f['version'],row['record_ref'],*a[:2],row['fresh_ref'],terminal_next_ref,
        row['original_record_ref'],row['parent_decision_ref'],row['previous_snapshot_ref'],row['terminal_status'],
        _text(_db_time(row['first_collected_at']))]),f),{'version','context','snapshot','answers','full_inputs'})
    candidate=_exact(data['snapshot'],{'ref','kind','collected_at','delete_after','payload'})
    if (data['version']!=f['version'] or data['context']!=context or candidate['ref']!=row['record_ref']
            or candidate['kind']!='snapshot' or candidate['collected_at']!=_text(_db_time(row['first_collected_at']))
            or candidate['delete_after']!=(_text(_db_time(row['delete_after'])) if row['delete_after'] else None)
            or candidate['payload']['previous_snapshot_ref']!=previous['ref']
            or candidate['payload']['source']!=load('miray_closed_loop_reentry')['snapshot_source']
            or _time(candidate['payload']['observation']['observed_at'])<=_db_time(quota['settled_at'])):
        raise ValueError('fresh candidate provenance differs')
    store._validate('snapshot',candidate['payload'],_time(candidate['collected_at']),
        lambda ref,kind:previous['payload'] if ref==previous['ref'] and kind=='snapshot' else (_ for _ in ()).throw(ValueError('wrong original snapshot')),
        lambda ref:_time(previous['collected_at']))
    adapted=deepcopy(episode);adapted['next_state']=candidate
    full=_exact(data['full_inputs'],{'request','catalog','manifest','expected_manifest_digest'})
    if _request(data['answers'],candidate)!=full['request'] or next_input_precheck(adapted,candidate)['status']!='full_intake_required':
        raise ValueError('complete eligible new input required')
    verify_review(full['manifest'],full['catalog'],expected_digest=full['expected_manifest_digest'])
    promotion_config();return data,episode


def promotion_context(a,data):
    cfg=promotion_config();c=data['context']
    operation=_hash([cfg['purpose'],cfg['version'],*a[:2],c['fresh_ref'],'operation'])
    context={k:c[k] for k in ('fresh_ref','terminal_next_ref','parent_decision_ref','portfolio_revision')}
    context['snapshot_ref']=_hash([cfg['purpose'],cfg['version'],*a[:2],c['fresh_ref'],'snapshot'])
    return context,operation


def read_promoted_snapshot(store,a,tx,snapshot,operation=None):
    cfg=promotion_config()
    row=_one(_rows(store,tx,'''SELECT * FROM care_sensitive.app_loop_terminal_promotion
        WHERE record_ref=:ref FOR SHARE''',{'ref':snapshot['ref']}))
    data,episode=read_retained_terminal_input(store,a,tx,row['terminal_next_ref'])
    context,op=promotion_context(a,data);candidate=data['snapshot']
    expected={'record_ref':context['snapshot_ref'],'input_record_ref':candidate['ref'],'fresh_ref':context['fresh_ref'],
        'terminal_next_ref':context['terminal_next_ref'],'parent_decision_ref':context['parent_decision_ref'],
        'previous_snapshot_ref':data['context']['previous_snapshot_ref'],'operation_ref':op}
    payload={**deepcopy(candidate['payload']),'source':cfg['snapshot_source']}
    if (row!=expected or snapshot['payload']!=payload or _time(snapshot['collected_at'])<_time(candidate['collected_at'])
            or (candidate['delete_after'] and (snapshot['delete_after'] is None or _time(snapshot['delete_after'])>_time(candidate['delete_after'])))):
        raise ValueError('promoted state cannot replace or extend its original input')
    if operation is not None and require_server_quota_operation_context(operation).operation_ref!=op:
        raise PermissionError('promoted original belongs to another operation')
    return {'context':context,'operation_ref':op,'full_inputs':data['full_inputs'],'episode':episode,'input':data}


class ReviewTerminalFreshPromotion:
    def __init__(self,input_reader):
        from .miray_closed_loop_terminal_fresh_review import ReviewTerminalNextFreshInput
        if type(input_reader) is not ReviewTerminalNextFreshInput:raise PermissionError('exact retained fresh input reader required')
        self.reader=input_reader;self.dispatcher=input_reader.dispatcher;self.config=deepcopy(promotion_config())
        self.dependencies={n:deepcopy(load(n)) for n in ('miray_closed_loop','miray_closed_loop_terminal_fresh_review',
            'miray_closed_loop_completion','miray_closed_loop_entry_selector','miray_closed_loop_next_review')}
        self._gate()

    def _gate(self):
        if promotion_config()!=self.config or any(load(n)!=v for n,v in self.dependencies.items()):
            raise PermissionError('terminal promotion review contract changed')
        self.reader._gate()

    def _gateway(self,auth):return self.reader._gateway(auth)

    def _selected(self,auth,terminal_next_ref,*,require_promotion=False):
        self._gate();gateway=self._gateway(auth)
        def work(a,tx):
            plan=gateway.selector._inspect(a,tx);data,episode=read_retained_terminal_input(self.dispatcher.completion.store,a,tx,terminal_next_ref)
            if {k:data['full_inputs'][k] for k in self.reader.review}!=self.reader.review:
                raise ValueError('current exact engine review differs from retained input')
            context,op=promotion_context(a,data)
            child=self.dispatcher.completion._decision_ref(a[0],_issue_server_quota_operation_context(op,'routine_review'))
            if plan['kind']!='episode' or plan['decision_ref'] not in (context['parent_decision_ref'],child):
                raise PermissionError('terminal promotion parent is no longer current')
            rows=_rows(self.dispatcher.completion.store,tx,'SELECT record_ref FROM care_sensitive.app_loop_terminal_promotion WHERE fresh_ref=:ref',{'ref':context['fresh_ref']})
            if len(rows)>1:raise ValueError('one promoted state required')
            if rows:
                snapshot=self.dispatcher.completion.store._read(context['snapshot_ref'],'snapshot',a,tx,{})
                read_promoted_snapshot(self.dispatcher.completion.store,a,tx,snapshot)
            elif require_promotion:raise PermissionError('explicit snapshot promotion required before dispatch')
            if any(plan['current'][k]!=data['snapshot']['payload'][k] for k in plan['current']):
                raise PermissionError('current portfolio differs from promoted original')
            self._gate();return plan,context,op,data,a,bool(rows)
        return gateway.selector._authorized(work)

    def _view(self,context,status,*,reason=None,decision_ref=None,result=None):
        value={'version':self.config['version'],'context':context,'status':status,'reason':reason,
            'decision_ref':decision_ref,'result':result,'evaluation_scope':self.config['evaluation_scope']}
        if len(_json(value))>self.config['max_response_bytes']:raise ValueError('bounded promotion delivery required')
        return value

    def _finish(self,auth,ref,value):
        plan,c,op,_,a,_=self._selected(auth,ref,require_promotion=value['status']!='input_ready')
        if c!=value['context']:raise PermissionError('promotion selection changed before delivery')
        if value['status']=='completed':
            workflow=_issue_server_quota_operation_context(op,'routine_review')
            current=self.dispatcher.completion.read(**auth,operation=workflow)
            if (plan['decision_ref']!=value['decision_ref'] or current['decision_ref']!=value['decision_ref']
                    or self._delivery(auth,op,current['result'])!=value['result']):
                raise PermissionError('promotion completion changed before delivery')
            a[5].add(self.dispatcher.completion.results._record_ref(a[0],workflow))
        self.dispatcher.completion._release(**auth,value=value,authority=a);self._gate();return value

    def _delivery(self,auth,op,result):
        def work(a,tx):
            quota=_one(_rows(self.dispatcher.completion.store,tx,
                'SELECT account_ref,feature,status,settled_at FROM service.app_quota_usage WHERE operation_ref=:op',{'op':op}))
            if quota['account_ref']!=a[0] or quota['feature']!='routine_review' or quota['status']!='completed':
                raise PermissionError('confirmed new operation completion required')
            return {'state':'available','completed_at':_db_time(quota['settled_at']).isoformat().replace('+00:00','Z'),'result':result}
        return self._gateway(auth).selector._authorized(work)

    def read(self,*,participant,sensitive_consent,terminal_next_ref):
        auth={'participant':participant,'sensitive_consent':sensitive_consent}
        _,c,op,_,a,promoted=self._selected(auth,terminal_next_ref)
        if not promoted:value=self._view(c,'input_ready')
        else:
            recovered=self.dispatcher._recover(auth,_issue_server_quota_operation_context(op,'routine_review'),a[:2])
            value=self._view(c,'ready' if recovered['status']=='not_started' else recovered['status'],
                decision_ref=recovered['result']['decision_ref'] if recovered['status']=='completed' else None,
                result=self._delivery(auth,op,recovered['result']['result']) if recovered['status']=='completed' else None)
        return self._finish(auth,terminal_next_ref,value)

    def promote(self,*,participant,sensitive_consent,terminal_next_ref):
        """Explicit input→snapshot/admission only; no quota reservation or calculation."""
        self._gate();auth={'participant':participant,'sensitive_consent':sensitive_consent};gateway=self._gateway(auth)
        def work(a,tx):
            plan=gateway.selector._inspect(a,tx);data,_=read_retained_terminal_input(self.dispatcher.completion.store,a,tx,terminal_next_ref)
            c,op=promotion_context(a,data);store=self.dispatcher.completion.store
            rows=_rows(store,tx,'SELECT record_ref FROM care_sensitive.app_loop_terminal_promotion WHERE fresh_ref=:ref',{'ref':c['fresh_ref']})
            if rows:return read_promoted_snapshot(store,a,tx,store._read(c['snapshot_ref'],'snapshot',a,tx,{}))['context']
            if (plan['kind']!='episode' or plan['decision_ref']!=c['parent_decision_ref']
                    or any(plan['current'][k]!=data['snapshot']['payload'][k] for k in plan['current'])
                    or {k:data['full_inputs'][k] for k in self.reader.review}!=self.reader.review):
                raise PermissionError('current original parent and exact review required for promotion')
            if _rows(store,tx,'SELECT operation_ref FROM service.app_quota_usage WHERE operation_ref=:op',{'op':op}):
                raise PermissionError('unadmitted operation cannot acquire replacement input')
            payload={**deepcopy(data['snapshot']['payload']),'source':self.config['snapshot_source']}
            store._append(a,tx,c['snapshot_ref'],'snapshot',payload,
                _time(data['snapshot']['delete_after']) if data['snapshot']['delete_after'] else None)
            row={'record_ref':c['snapshot_ref'],'input_record_ref':data['snapshot']['ref'],'fresh_ref':c['fresh_ref'],
                'terminal_next_ref':terminal_next_ref,'parent_decision_ref':c['parent_decision_ref'],
                'previous_snapshot_ref':data['context']['previous_snapshot_ref'],'operation_ref':op}
            sql='''INSERT INTO care_sensitive.app_loop_terminal_promotion(record_ref,input_record_ref,fresh_ref,
                terminal_next_ref,parent_decision_ref,previous_snapshot_ref,operation_ref)
                VALUES(:record_ref,:input_record_ref,:fresh_ref,:terminal_next_ref,:parent_decision_ref,:previous_snapshot_ref,:operation_ref)'''
            store._require_review_authority()
            ack=store.execute(sql,row,transaction_id=tx).get('numberOfRecordsUpdated')
            if type(ack) is not int or ack!=1:raise RuntimeError('promotion metadata acknowledgement missing')
            read_promoted_snapshot(store,a,tx,store._read(c['snapshot_ref'],'snapshot',a,tx,{}));self._gate();return c
        gateway.selector._authorized(work)
        return self.read(**auth,terminal_next_ref=terminal_next_ref)

    def resume(self,*,participant,sensitive_consent,terminal_next_ref):
        """Separate explicit final dispatch. Lost ACK reads never calculate again."""
        auth={'participant':participant,'sensitive_consent':sensitive_consent}
        _,c,op,data,a,_=self._selected(auth,terminal_next_ref,require_promotion=True)
        operation=_issue_server_quota_operation_context(op,'routine_review')
        if self.dispatcher._status(auth,operation,a[:2]) is not None:return self.read(**auth,terminal_next_ref=terminal_next_ref)
        self._finish(auth,terminal_next_ref,self._view(c,'ready'))
        response=self.dispatcher.run(**auth,operation=operation,snapshot_ref=c['snapshot_ref'],
            previous_decision_ref=c['parent_decision_ref'],**data['full_inputs'])
        if response['status']=='deferred':return self._finish(auth,terminal_next_ref,self._view(c,'deferred',reason=response['reason']))
        if response['status']=='not_dispatched':return self._finish(auth,terminal_next_ref,self._view(c,'blocked',reason='quota_unavailable'))
        return self.read(**auth,terminal_next_ref=terminal_next_ref)
