"""Authorized encrypted next-intake storage reader, disabled local review only.

This is an explicit composition seam, never a runtime route or consent issuer.
Synthetic full answers must be supplied separately; state answers, a portfolio
edit and an older intake cannot manufacture boolean safety answers. No new
question schedule or default answer is introduced. Only complete explicit
answers are retained; missing states return a block without saving/replacing
anything. The caller's unmodified incomplete draft remains its responsibility.
"""
from copy import deepcopy
import json

from .app_history import _ref, _text
from .app_sensitive_retention import plan_sensitive_expiry
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop_intake_decision_review import (
    assert_intake_decision_review_only, parse_review_intake_answers)
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_dispatch_review import ReviewSingleDispatchLoopRoutine
from .miray_closed_loop_next_review import ReviewNextLoopGateway, _hash
from .miray_closed_loop_next_precheck_review import (
    assert_next_precheck_review_only, next_input_precheck)
from .miray_closed_loop_postgres import _db_time
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


class ReviewPostgresNextIntakeReader:
    def __init__(self, dispatcher, *, catalog, manifest, expected_manifest_digest,
                 deployment_context):
        if type(dispatcher) is not ReviewSingleDispatchLoopRoutine or deployment_context!='synthetic_test':
            raise PermissionError('explicit synthetic intake composition required')
        self.dispatcher=dispatcher
        self.config=deepcopy(load('miray_closed_loop_intake_review'))
        self.dependencies={n:deepcopy(load(n)) for n in (
            'miray_closed_loop_next_review','miray_closed_loop_entry_selector',
            'miray_closed_loop_admission','miray_closed_loop_entry_gateway',
            'miray_closed_loop_entry_ui','miray_closed_loop_ui',
            'miray_closed_loop_instances','miray_closed_loop_reentry',
            'miray_closed_loop_portfolio','consumer_api','app_sensitive_retention')}
        self.review=json.loads(_json({'catalog':catalog,'manifest':manifest,
                                     'expected_manifest_digest':expected_manifest_digest}))
        self._review_bytes=_json(self.review)
        self._gate()

    def _gate(self):
        assert_intake_decision_review_only()
        assert_next_precheck_review_only()
        self.dispatcher._review_only()
        c=load('miray_closed_loop_intake_review')
        if (c!=self.config or c['deployment_context']!='synthetic_test'
                or any(c[k] is not False for k in ('enabled','registered','automatic_retry','automatic_poll'))
                or any(load(n)!=v for n,v in self.dependencies.items())
                or _json(self.review)!=self._review_bytes):
            raise PermissionError('intake review activation is not approved')
        verify_review(self.review['manifest'],self.review['catalog'],
                      expected_digest=self.review['expected_manifest_digest'])

    def _answers(self, value):
        return parse_review_intake_answers(value)

    def _request(self, answers, snapshot):
        answers,complete=self._answers(answers)
        if not complete:return None
        values={k:v['value'] for k,v in answers.items()}
        consumer=self.dependencies['consumer_api']
        request={'schema_version':consumer['request_schema_version'],'deployment_context':'synthetic_test',
                 'confirmed_current_product_ids':[p['id'] for p in snapshot['payload']['portfolio']['products']],
                 **{k:values[k] for k in ('product_context_status','care_priorities','aggravating_answers')},
                 'survey':{k:values[k] for k in consumer['allowed_survey_fields']}}
        _validate_care_request(request)
        return request

    def _selected(self, gateway, a, tx, next_ref=None):
        plan=gateway.selector._inspect(a,tx)
        context,_,original=gateway._selection(a,tx,plan,next_ref)
        if context is None:raise PermissionError('current linked followup required')
        if plan['decision_ref']!=context['parent_decision_ref']:
            raise PermissionError('intake reader cannot select an older decision')
        episode=self.dispatcher.completion.store._episode(a,tx,context['parent_decision_ref'])
        snapshot=episode['next_state']
        if any(plan['current'][k]!=snapshot['payload'][k] for k in plan['current']):
            raise PermissionError('intake must match current declared portfolio')
        return context,episode,snapshot,original

    def _aad(self, row, a):
        return _json([self.config['version'],row['record_ref'],*a[:2],row['next_ref'],
                      row['parent_decision_ref'],row['snapshot_ref'],row['first_collected_at']])

    def _load(self, a, tx, context, episode, snapshot):
        store=self.dispatcher.completion.store;cfg=self.config
        # An orphan cannot become "no answers" and invite replacement input.
        metadata=_returned_rows(store.execute('''SELECT r.record_ref,d.next_ref
            FROM care_sensitive.app_history_record r LEFT JOIN care_sensitive.app_loop_next_intake d USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent
              AND (d.record_ref IS NOT NULL OR r.encryption_key_ref=:key)
            ORDER BY r.record_ref LIMIT :limit''',
            {'account':a[0],'consent':a[1],'key':cfg['encryption_key_ref'],'limit':cfg['max_metadata_rows']+1},
            transaction_id=tx,formatted=True))
        if len(metadata)>cfg['max_metadata_rows'] or any(r['next_ref'] is None for r in metadata):
            raise PermissionError('bounded intact intake metadata required')
        store._require_review_authority()
        rows=_returned_rows(store.execute('''SELECT d.record_ref,d.next_ref,d.parent_decision_ref,d.snapshot_ref,
            r.account_ref,r.consent_ref,r.category,r.encryption_key_ref,r.first_collected_at,r.delete_after,
            encode(r.payload_ciphertext,'hex') AS ciphertext
            FROM care_sensitive.app_loop_next_intake d JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE d.next_ref=:ref FOR SHARE OF d,r''',{'ref':context['next_ref']},transaction_id=tx,formatted=True))
        if not rows:return None
        if len(rows)!=1:raise ValueError('one exact intake required')
        row=rows[0];row['first_collected_at']=_text(_db_time(row['first_collected_at']))
        if (row['account_ref']!=a[0] or row['consent_ref']!=a[1] or row['category']!=cfg['category']
                or row['encryption_key_ref']!=cfg['encryption_key_ref']
                or row['parent_decision_ref']!=context['parent_decision_ref'] or row['snapshot_ref']!=context['snapshot_ref']
                or row['record_ref']!=_hash([cfg['purpose'],cfg['version'],*a[:2],context['next_ref']])
                or not max(a[3],_time(snapshot['collected_at']))<=_time(row['first_collected_at'])<=a[4]
                or (row['delete_after'] and _db_time(row['delete_after'])<=a[4])):
            raise PermissionError('live same-account same-consent current intake required')
        for parent in (episode['decision'],snapshot):
            if parent['delete_after'] and (row['delete_after'] is None or _db_time(row['delete_after'])>_time(parent['delete_after'])):
                raise ValueError('intake cannot extend retained parents')
        a[5].add(row['record_ref'])
        ciphertext=bytes.fromhex(row['ciphertext'])
        if not 0<len(ciphertext)<=cfg['max_ciphertext_bytes']:raise ValueError('bounded intake ciphertext required')
        plaintext=store._decrypt_for_review(ciphertext,self._aad(row,a))
        if not isinstance(plaintext,bytes) or len(plaintext)>cfg['max_plaintext_bytes']:
            raise ValueError('bounded intake plaintext required')
        data=_exact(json.loads(plaintext),{'version','context','answers','full_inputs'})
        full=_exact(data['full_inputs'],{'request','catalog','manifest','expected_manifest_digest'})
        if (data['version']!=cfg['version'] or data['context']!=context
                or self._request(data['answers'],snapshot)!=full['request']
                or {k:full[k] for k in self.review}!=self.review):
            raise ValueError('explicit intake and exact engine/catalog provenance differ')
        self._gate()
        return data

    def save(self, *, participant, sensitive_consent, next_ref, answers):
        """Explicit completed questionnaire only, no auto-save/retry or use event.

        next_ref is correlation, resolved again under current server authority.
        A missing field remains missing. It cannot become False/0/[]/none.
        """
        self._gate();_ref(next_ref,'next correlation')
        answers,complete=self._answers(answers)  # Freeze before authority hooks.
        auth={'participant':participant,'sensitive_consent':sensitive_consent}
        gateway=ReviewNextLoopGateway(self.dispatcher,**auth,deployment_context='synthetic_test')
        def work(a,tx):
            context,episode,snapshot,original=self._selected(gateway,a,tx,next_ref)
            prior=self._load(a,tx,context,episode,snapshot)
            if prior:
                if prior['answers']!=answers:raise ValueError('original explicit intake cannot be replaced')
                return {'saved':True,'replayed':True,'next_ref':next_ref}
            if original is not None:raise PermissionError('admitted operation cannot acquire new intake provenance')
            if next_input_precheck(episode,snapshot)['status']!='full_intake_required':
                raise PermissionError('saved followup requires abstention before new intake')
            if not complete:return {'saved':False,'replayed':False,'next_ref':next_ref,'reason':'full_intake_required'}
            request=self._request(answers,snapshot)
            data={'version':self.config['version'],'context':context,'answers':answers,
                  'full_inputs':{'request':request,**self.review}}
            plain=_json(data)
            if len(plain)>self.config['max_plaintext_bytes']:raise ValueError('bounded intake required')
            expiry=min((_time(p['delete_after']) for p in (episode['decision'],snapshot) if p['delete_after']),default=None)
            expiry=plan_sensitive_expiry(category=self.config['category'],first_collected_at=a[4],
                consent_policy=a[2],consent_granted_at=a[3],existing_expires_at=expiry)
            row={'record_ref':_hash([self.config['purpose'],self.config['version'],*a[:2],next_ref]),
                 **{k:context[k] for k in ('next_ref','parent_decision_ref','snapshot_ref')},'first_collected_at':_text(a[4])}
            encrypted=self.dispatcher.completion.store._encrypt_for_review(plain,self._aad(row,a))
            if not isinstance(encrypted,bytes) or not 0<len(encrypted)<=self.config['max_ciphertext_bytes']:
                raise ValueError('bounded intake AEAD required')
            def insert(sql,params):
                self.dispatcher.completion.store._require_review_authority()
                ack=self.dispatcher.completion.store.execute(sql,params,transaction_id=tx).get('numberOfRecordsUpdated')
                if type(ack) is not int or ack!=1:raise RuntimeError('exact intake insert acknowledgement required')
            insert('''INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,category,
                payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
                VALUES(:ref,:account,:consent,:category,decode(:ciphertext,'hex'),:key,:now,:expiry,:state)''',
                {'ref':row['record_ref'],'account':a[0],'consent':a[1],'category':self.config['category'],
                 'ciphertext':encrypted.hex(),'key':self.config['encryption_key_ref'],'now':row['first_collected_at'],
                 'expiry':_text(expiry) if expiry else None,'state':'PENDING_DELETE' if expiry else 'ACTIVE'})
            insert('''INSERT INTO care_sensitive.app_loop_next_intake(record_ref,next_ref,parent_decision_ref,snapshot_ref)
                VALUES(:record_ref,:next_ref,:parent_decision_ref,:snapshot_ref)''',
                {k:row[k] for k in ('record_ref','next_ref','parent_decision_ref','snapshot_ref')})
            if self._load(a,tx,context,episode,snapshot)!=data:raise RuntimeError('intake readback differs')
            if self._selected(gateway,a,tx,next_ref)[0]!=context:raise PermissionError('intake selection changed')
            self._gate()
            return {'saved':True,'replayed':False,'next_ref':next_ref}
        return gateway.selector._authorized(work)

    def inspect_precheck(self, *, participant, sensitive_consent, next_ref=None):
        """Authorize twice in the same transaction; no answers/state disclosure."""
        self._gate()
        gateway=ReviewNextLoopGateway(self.dispatcher,participant=participant,
            sensitive_consent=sensitive_consent,deployment_context='synthetic_test')
        def work(a,tx):
            context,episode,snapshot,_=self._selected(gateway,a,tx,next_ref)
            plan=next_input_precheck(episode,snapshot)
            final,final_episode,final_snapshot,_=self._selected(gateway,a,tx,next_ref)
            if final!=context or next_input_precheck(final_episode,final_snapshot)!=plan:
                raise PermissionError('precheck target changed before delivery')
            self._gate()
            return {'context':context,'plan':plan}
        return gateway.selector._authorized(work)

    def inspect(self, *, participant, sensitive_consent, next_ref=None):
        """Same-target explicit answers only; never expose catalog or auth fields.

        An empty draft means not_asked, not a default answer. This method never
        writes, computes, reuses an older intake or reveals an incomplete draft.
        """
        self._gate()
        gateway=ReviewNextLoopGateway(self.dispatcher,participant=participant,sensitive_consent=sensitive_consent,
                                     deployment_context='synthetic_test')
        def work(a,tx):
            context,episode,snapshot,_=self._selected(gateway,a,tx,next_ref)
            data=self._load(a,tx,context,episode,snapshot)
            if self._selected(gateway,a,tx,next_ref)[0]!=context:raise PermissionError('intake selection changed')
            self._gate()
            return {'context':context,'stored':data is not None,
                    'answers':deepcopy(data['answers']) if data else {
                        k:{'state':'not_asked','value':None} for k in self.config['fields']}}
        return gateway.selector._authorized(work)

    def __call__(self, *, participant, sensitive_consent):
        """Storage-backed provider for existing next HTTP route; never computes."""
        self._gate()
        gateway=ReviewNextLoopGateway(self.dispatcher,participant=participant,sensitive_consent=sensitive_consent,
                                     deployment_context='synthetic_test')
        def work(a,tx):
            context,episode,snapshot,_=self._selected(gateway,a,tx)
            data=self._load(a,tx,context,episode,snapshot)
            if self._selected(gateway,a,tx)[0]!=context:raise PermissionError('intake selection changed')
            self._gate()
            return deepcopy(data['full_inputs']) if data else None
        return gateway.selector._authorized(work)
