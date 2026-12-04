"""Original next-decision admission and explicit dispatch, isolated review only.

No runtime importer, automatic scheduling, new state answers or pending takeover.
Only separately prepared complete intake is retained, encrypted with temporary
synthetic AEAD. Server resolves account/consent/parent/operation; client next_ref
is correlation. Recovery never calls the input reader or calculates a result.
"""
from copy import deepcopy
from datetime import timezone
import hashlib
import json

from .app_history import _ref, _text
from .app_participant_context import require_server_participant_context
from .app_quota_operation import _issue_server_quota_operation_context
from .app_sensitive_retention import plan_sensitive_expiry
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_entry_selector_review import ReviewAccountLoopEntrySelector
from .miray_closed_loop_postgres import _db_time
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


def _hash(value):
    return 'sha256:' + hashlib.sha256(_json(value)).hexdigest()


class ReviewNextLoopSelector(ReviewAccountLoopEntrySelector):
    def __init__(self, *args, **kwargs):
        self.next_config = deepcopy(load('miray_closed_loop_next_review'))
        super().__init__(*args, **kwargs)

    def _review_only(self):
        super()._review_only()
        c = load('miray_closed_loop_next_review')
        if (c != self.next_config or c['deployment_context'] != 'synthetic_test'
                or any(c[k] is not False for k in ('enabled','registered','automatic_retry','automatic_poll','persistent_queue_enabled'))):
            raise PermissionError('next decision activation is not approved')

    def _context_for(self, a, episode):
        state = episode['next_state']
        if state is None: raise PermissionError('linked followup required')
        parent = episode['decision']['ref']
        operation = _hash([self.next_config['purpose'], self.next_config['version'], *a[:2], parent, state['ref']])
        context = {'next_ref':_hash([self.next_config['version'], *a[:2], operation, state['payload']['portfolio_revision']]),
                   'parent_decision_ref':parent, 'snapshot_ref':state['ref'],
                   'portfolio_revision':state['payload']['portfolio_revision']}
        return context, operation

    def _aad(self, row, a):
        return _json([self.next_config['version'], row['record_ref'], *a[:2], row['next_ref'],
                      row['operation_ref'], row['parent_decision_ref'], row['snapshot_ref'],
                      _text(_db_time(row['first_collected_at']))])

    def _load_next(self, a, tx, next_ref):
        self._review_only(); _ref(next_ref, 'next correlation')
        store = self.dispatcher.completion.store; cfg = self.next_config
        store._require_review_authority()
        rows = _returned_rows(store.execute('''SELECT d.record_ref,d.next_ref,d.operation_ref,
                d.parent_decision_ref,d.snapshot_ref,r.account_ref,r.consent_ref,r.category,
                r.first_collected_at,r.delete_after,r.encryption_key_ref,
                encode(r.payload_ciphertext,'hex') AS ciphertext
            FROM care_sensitive.app_loop_next_admission d
            JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE d.next_ref=:ref FOR SHARE OF d,r''', {'ref':next_ref}, transaction_id=tx, formatted=True))
        if not rows: return None
        if len(rows) != 1: raise RuntimeError('one exact next admission required')
        row = rows[0]
        if (row['account_ref'] != a[0] or row['consent_ref'] != a[1] or row['category'] != cfg['category']
                or row['encryption_key_ref'] != cfg['encryption_key_ref']
                or not a[3] <= _db_time(row['first_collected_at']) <= a[4]
                or (row['delete_after'] and _db_time(row['delete_after']) <= a[4])):
            raise PermissionError('live same-account same-consent original next input required')
        a[5].add(row['record_ref'])
        ciphertext = bytes.fromhex(row['ciphertext'])
        if not 0 < len(ciphertext) <= cfg['max_ciphertext_bytes']: raise ValueError('bounded next ciphertext required')
        plaintext = store._decrypt_for_review(ciphertext, self._aad(row,a))
        if not isinstance(plaintext,bytes) or len(plaintext)>cfg['max_plaintext_bytes']: raise ValueError('bounded next plaintext required')
        data = _exact(json.loads(plaintext), {'version','context','operation_ref','full_inputs','manifest_digest'})
        context = _exact(data['context'], {'next_ref','parent_decision_ref','snapshot_ref','portfolio_revision'})
        episode = store._episode(a,tx,row['parent_decision_ref'])
        expected, operation = self._context_for(a,episode)
        record = _hash([cfg['purpose'],cfg['version'],*a[:2],operation,'original'])
        if (type(context['portfolio_revision']) is not int or data['version'] != cfg['version'] or context != expected or row['next_ref'] != expected['next_ref']
                or row['operation_ref'] != operation or data['operation_ref'] != operation or row['record_ref'] != record
                or row['snapshot_ref'] != expected['snapshot_ref']):
            raise ValueError('encrypted next parent/correlation differs')
        for parent in (episode['decision'],episode['next_state']):
            if (_time(parent['collected_at'])>_db_time(row['first_collected_at'])
                    or (parent['delete_after'] and (row['delete_after'] is None or _db_time(row['delete_after'])>_time(parent['delete_after'])))):
                raise ValueError('next original cannot extend retained parents')
        full = _exact(data['full_inputs'], {'request','catalog','manifest','expected_manifest_digest'})
        _validate_care_request(full['request'])
        if (full['request']['deployment_context'] != 'synthetic_test'
                or full['request']['confirmed_current_product_ids'] != [p['id'] for p in episode['next_state']['payload']['portfolio']['products']]
                or full['expected_manifest_digest'] != data['manifest_digest']):
            raise ValueError('complete original next input differs from fresh snapshot')
        verify_review(full['manifest'],full['catalog'],expected_digest=data['manifest_digest'])
        return data

    def _additional_admissions(self, a, tx, events):
        store = self.dispatcher.completion.store; cfg = self.next_config
        params={'account':a[0],'consent':a[1],'key':cfg['encryption_key_ref'],'limit':self.config['max_metadata_rows']+1}
        rows = _returned_rows(store.execute('''SELECT r.record_ref,d.next_ref
            FROM care_sensitive.app_history_record r LEFT JOIN care_sensitive.app_loop_next_admission d USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent
            AND (d.record_ref IS NOT NULL OR r.encryption_key_ref=:key)
            ORDER BY r.record_ref LIMIT :limit''',params,transaction_id=tx,formatted=True))
        if len(rows)>self.config['max_metadata_rows'] or any(set(r)!={'record_ref','next_ref'} for r in rows):
            raise RuntimeError('bounded next metadata required')
        data={}
        for row in rows:
            if row['next_ref'] is None: raise PermissionError('next admission metadata missing')
            original=self._load_next(a,tx,row['next_ref'])
            if (original is None or original['context']['parent_decision_ref'] not in events
                    or original['context']['snapshot_ref'] not in events):
                raise PermissionError('intact next admission lineage required')
            data[row['next_ref']]=original
        return data


class ReviewNextLoopGateway:
    def __init__(self, dispatcher, *, participant, sensitive_consent, deployment_context):
        self.selector=ReviewNextLoopSelector(dispatcher,participant=participant,sensitive_consent=sensitive_consent,
                                            deployment_context=deployment_context)
        self.dispatcher=dispatcher; self.auth=self.selector.auth; self.config=self.selector.next_config

    def _capture(self): return self.selector._capture()

    def _selection(self, a, tx, plan, next_ref=None):
        if plan['kind']!='episode': raise PermissionError('intact current account episode required')
        store=self.dispatcher.completion.store
        current=store._episode(a,tx,plan['decision_ref'])
        if next_ref is None:
            if current['next_state'] is None: return None,None,None
            c,op=self.selector._context_for(a,current)
            return c,op,plan.get('additional_admissions',{}).get(c['next_ref'])
        _ref(next_ref,'next correlation')
        data=plan.get('additional_admissions',{}).get(next_ref)
        if data:
            c=data['context'];op=data['operation_ref']
            child=self.dispatcher.completion._decision_ref(a[0],_issue_server_quota_operation_context(op,'routine_review'))
            if plan['decision_ref'] not in (c['parent_decision_ref'],child):
                raise PermissionError('next admission ancestor is no longer current')
            return c,op,data
        if current['next_state'] is not None:
            c,op=self.selector._context_for(a,current)
            if c['next_ref']==next_ref:return c,op,None
        raise PermissionError('next correlation differs from current server selection')

    def _selected(self, next_ref=None):
        def work(a,tx):
            plan=self.selector._inspect(a,tx)
            return plan,self._selection(a,tx,plan,next_ref),a
        return self.selector._authorized(work)

    def _view(self, c, status, *, reason=None, decision_ref=None, result=None):
        value={'version':self.config['version'],'context':c,'status':status,'decision_ref':decision_ref,
               'result':result,'reason':reason,'evaluation_scope':self.config['evaluation_scope']}
        if (status not in self.config['statuses'] or (status=='blocked' and reason not in self.config['blocked_reasons'])
                or len(_json(value))>self.config['max_response_bytes']):raise ValueError('bounded reviewed next delivery required')
        return value

    def _finish(self, next_ref, value, before=None):
        plan,(c,op,data),authority=self._selected(next_ref)
        if before is not None and plan!=before:raise PermissionError('next selection changed before delivery')
        if value['context']!=c:raise PermissionError('next context changed before delivery')
        if value['status']=='completed':
            expected=self.dispatcher.completion._decision_ref(authority[0],_issue_server_quota_operation_context(op,'routine_review'))
            if plan['decision_ref']!=expected or value['decision_ref']!=expected or data is None:
                raise PermissionError('next completion is no longer current')
        self.dispatcher.completion._release(**self.auth,value=value,authority=authority)
        self.selector._review_only();return value

    def _require_result_projection_authority(self):
        self.selector._review_only()
        self.dispatcher.completion._require_result_authority()

    def read(self, next_ref=None):
        plan,(c,op,data),_=self._selected(next_ref)
        if c is None:return self._finish(None,self._view(None,'blocked',reason='followup_required'),plan)
        if data is None:
            value=self._view(c,'blocked',reason='full_intake_required')
        else:
            response=self.dispatcher._recover(self.auth,_issue_server_quota_operation_context(op,'routine_review'),self.selector.binding)
            status=response['status']
            if status=='completed':
                # Completion reads are account/consent-bound. The retained next
                # operation is also correlated to the current child before ACK.
                def delivery_work(a,tx):
                    rows=_returned_rows(self.dispatcher.completion.store.execute(
                        'SELECT settled_at FROM service.app_quota_usage WHERE operation_ref=:op AND account_ref=:account AND status=\'completed\'',
                        {'op':op,'account':a[0]},transaction_id=tx,formatted=True))
                    if len(rows)!=1 or set(rows[0])!={'settled_at'}:raise RuntimeError('exact completed next time required')
                    result=self.dispatcher.completion.results._read_in_transaction(tx,
                        require_server_participant_context(self.auth['participant']),
                        a[0],_issue_server_quota_operation_context(op,'routine_review'),a[1],
                        self._require_result_projection_authority)
                    a[5].add(self.dispatcher.completion.results._record_ref(a[0],_issue_server_quota_operation_context(op,'routine_review')))
                    return {'state':'available','completed_at':_db_time(rows[0]['settled_at']).astimezone(timezone.utc).isoformat().replace('+00:00','Z'),'result':result}
                delivery=self.selector._authorized(delivery_work)
                value=self._view(c,'completed',decision_ref=response['result']['decision_ref'],result=delivery)
            else:value=self._view(c,'ready' if status=='not_started' else status)
        return self._finish(c['next_ref'],value,plan)

    def admit(self, next_ref, prepared_inputs):
        # Freeze before authorization hooks and retain the first original only.
        full=deepcopy(_exact(prepared_inputs,{'request','catalog','manifest','expected_manifest_digest'}))
        encoded=_json(full)
        if len(encoded)>self.dispatcher.config['max_input_bytes']:raise ValueError('bounded next full intake required')
        full=json.loads(encoded);_validate_care_request(full['request'])
        if full['request']['deployment_context']!='synthetic_test':raise PermissionError('synthetic next intake required')
        verify_review(full['manifest'],full['catalog'],expected_digest=full['expected_manifest_digest'])
        def work(a,tx):
            store=self.dispatcher.completion.store;cfg=self.config;plan=self.selector._inspect(a,tx)
            c,op,prior=self._selection(a,tx,plan,next_ref)
            if prior:
                if _json(prior['full_inputs'])!=encoded:raise ValueError('original next input cannot be replaced')
                return prior
            if plan['decision_ref']!=c['parent_decision_ref']:raise PermissionError('fresh current parent required')
            episode=store._episode(a,tx,c['parent_decision_ref']);snapshot=episode['next_state']
            if any(plan['current'][k]!=snapshot['payload'][k] for k in plan['current']):
                raise PermissionError('portfolio changed since linked followup')
            if full['request']['confirmed_current_product_ids']!=[p['id'] for p in snapshot['payload']['portfolio']['products']]:
                raise ValueError('current complete intake product binding required')
            quotas=_returned_rows(store.execute('SELECT operation_ref FROM service.app_quota_usage WHERE operation_ref=:op',{'op':op},transaction_id=tx,formatted=True))
            if quotas:raise PermissionError('existing operation cannot acquire replacement input')
            expiry=None
            for parent in (episode['decision'],snapshot):
                limit=_time(parent['delete_after']) if parent['delete_after'] else None
                if limit is not None:expiry=limit if expiry is None else min(expiry,limit)
            expiry=plan_sensitive_expiry(category=cfg['category'],first_collected_at=a[4],consent_policy=a[2],
                consent_granted_at=a[3],existing_expires_at=expiry)
            if expiry is not None and expiry<=a[4]:raise PermissionError('live retained parents required')
            row={'record_ref':_hash([cfg['purpose'],cfg['version'],*a[:2],op,'original']),
                 'next_ref':c['next_ref'],'operation_ref':op,'parent_decision_ref':c['parent_decision_ref'],
                 'snapshot_ref':c['snapshot_ref'],'first_collected_at':_text(a[4])}
            data={'version':cfg['version'],'context':c,'operation_ref':op,'full_inputs':full,'manifest_digest':full['expected_manifest_digest']}
            plaintext=_json(data)
            if len(plaintext)>cfg['max_plaintext_bytes']:raise ValueError('bounded next original required')
            ciphertext=store._encrypt_for_review(plaintext,self.selector._aad(row,a))
            if not isinstance(ciphertext,bytes) or not 0<len(ciphertext)<=cfg['max_ciphertext_bytes']:raise ValueError('bounded next AEAD required')
            def insert(sql,params):
                store._require_review_authority()
                n=store.execute(sql,params,transaction_id=tx).get('numberOfRecordsUpdated')
                if type(n) is not int or n!=1:raise RuntimeError('next insert acknowledgement missing')
            insert('''INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,category,
                payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
                VALUES(:ref,:account,:consent,:category,decode(:ciphertext,'hex'),:key,:now,:expiry,:state)''',
                {'ref':row['record_ref'],'account':a[0],'consent':a[1],'category':cfg['category'],'ciphertext':ciphertext.hex(),
                 'key':cfg['encryption_key_ref'],'now':row['first_collected_at'],'expiry':_text(expiry) if expiry else None,
                 'state':'PENDING_DELETE' if expiry else 'ACTIVE'})
            a[5].add(row['record_ref'])
            insert('''INSERT INTO care_sensitive.app_loop_next_admission(record_ref,next_ref,operation_ref,parent_decision_ref,snapshot_ref)
                VALUES(:record_ref,:next_ref,:operation_ref,:parent_decision_ref,:snapshot_ref)''',
                {k:row[k] for k in ('record_ref','next_ref','operation_ref','parent_decision_ref','snapshot_ref')})
            if self.selector._load_next(a,tx,next_ref)!=data:raise RuntimeError('next original readback differs')
            self.selector._review_only();return data
        self.selector._authorized(work)
        return self.read(next_ref)

    def resume(self, next_ref):
        plan,(c,op,data),_=self._selected(next_ref)
        if data is None:raise PermissionError('retained next original required for resume')
        operation=_issue_server_quota_operation_context(op,'routine_review')
        if self.dispatcher._status(self.auth,operation,self.selector.binding) is not None:return self.read(next_ref)
        snapshot=plan['events'][c['snapshot_ref']]['payload']
        if any(plan['current'][k]!=snapshot[k] for k in plan['current']):
            raise PermissionError('portfolio changed since original next input')
        # Only an explicit caller can claim this original operation. The single
        # dispatcher owns the durable reservation, compute and atomic receipt.
        self._finish(next_ref,self._view(c,'ready'),plan)
        response=self.dispatcher.run(**self.auth,operation=operation,snapshot_ref=c['snapshot_ref'],
                                    previous_decision_ref=c['parent_decision_ref'],**data['full_inputs'])
        if response['status']=='deferred':
            return self._finish(next_ref,self._view(c,'deferred',reason=response['reason']))
        if response['status']=='not_dispatched':
            return self._finish(next_ref,self._view(c,'blocked',reason='quota_unavailable'))
        return self.read(next_ref)
