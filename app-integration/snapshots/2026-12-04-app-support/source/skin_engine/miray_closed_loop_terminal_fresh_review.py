"""Immutable terminal-next fresh input, disabled isolated review only.

Retain new explicit state and complete intake before a future separately reviewed
dispatch. The original followup/admission/actual actions remain untouched. This
record is NOT a closed-loop event, new quota operation or completed decision.
There is deliberately no callable worker provider or automatic retry/handoff.
"""
from copy import deepcopy
import json
from pathlib import Path

from .app_history import _ref, _text
from .app_sensitive_retention import plan_sensitive_expiry
from .config_loader import load
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_dispatch_review import ReviewSingleDispatchLoopRoutine
from .miray_closed_loop_intake_review import ReviewPostgresNextIntakeReader
from .miray_closed_loop_next_precheck_review import assert_next_precheck_review_only, next_input_precheck
from .miray_closed_loop_next_review import ReviewNextLoopGateway, _hash
from .miray_closed_loop_postgres import _db_time
from .miray_skin_state import validate_skin_state
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


class ReviewTerminalNextFreshInput(ReviewPostgresNextIntakeReader):
    """Reuse only the strict eight-field validator and complete request mapping."""
    def __init__(self, dispatcher, *, catalog, manifest, expected_manifest_digest, deployment_context):
        if type(dispatcher) is not ReviewSingleDispatchLoopRoutine or deployment_context!='synthetic_test':
            raise PermissionError('explicit synthetic fresh-input composition required')
        self.dispatcher=dispatcher
        self.config=deepcopy(load('miray_closed_loop_terminal_fresh_review'))
        self.dependencies={n:deepcopy(load(n)) for n in (
            'miray_closed_loop_intake_review','miray_closed_loop_next_review',
            'miray_closed_loop_entry_selector','miray_closed_loop_entry_gateway',
            'miray_closed_loop_admission','miray_closed_loop_entry_ui','miray_closed_loop_ui',
            'miray_closed_loop_instances','miray_closed_loop_reentry','miray_closed_loop_portfolio',
            'miray_closed_loop_state_first_review','consumer_api','app_sensitive_retention')}
        self.review=json.loads(_json({'catalog':catalog,'manifest':manifest,
                                     'expected_manifest_digest':expected_manifest_digest}))
        self._review_bytes=_json(self.review)
        self._gate()

    def _gate(self):
        assert_next_precheck_review_only();self.dispatcher._review_only()
        c=load('miray_closed_loop_terminal_fresh_review')
        disk=json.loads((Path(__file__).parent/'config/miray_closed_loop_terminal_fresh_review.json').read_text())
        if (c!=self.config or disk!=self.config or c['deployment_context']!='synthetic_test'
                or any(c[k] is not False for k in ('enabled','registered','automatic_retry','automatic_poll',
                    'real_user_question_exposure_enabled','dispatch_enabled','state_record_is_loop_event',
                    'registration_confirms_actual_use','partial_input_storage_enabled'))
                or c['permitted_terminal_statuses']!=['failed','cancelled','cached']
                or any(load(n)!=v for n,v in self.dependencies.items())
                or _json(self.review)!=self._review_bytes):
            raise PermissionError('terminal fresh input activation is not approved')
        verify_review(self.review['manifest'],self.review['catalog'],expected_digest=self.review['expected_manifest_digest'])

    def _gateway(self, auth):
        return ReviewNextLoopGateway(self.dispatcher,**auth,deployment_context='synthetic_test')

    def _target(self, gateway, a, tx, terminal_next_ref):
        self._gate();_ref(terminal_next_ref,'terminal next correlation')
        plan=gateway.selector._inspect(a,tx)
        context,operation,original=gateway._selection(a,tx,plan,terminal_next_ref)
        if original is None or plan['decision_ref']!=context['parent_decision_ref']:
            raise PermissionError('current retained terminal next original required')
        q=[q for q in plan['quotas'] if q['operation_ref']==operation]
        if len(q)!=1 or q[0]['status'] not in self.config['permitted_terminal_statuses']:
            raise PermissionError('pending, unstarted or completed next work cannot acquire fresh input')
        store=self.dispatcher.completion.store
        episode=store._episode(a,tx,context['parent_decision_ref']);snapshot=episode['next_state']
        if snapshot is None or snapshot['ref']!=context['snapshot_ref']:
            raise PermissionError('original linked followup required')
        if any(plan['current'][k]!=snapshot['payload'][k] for k in plan['current']):
            raise PermissionError('portfolio changed; fresh input cannot infer bottles or actual use')
        # Validate the original optional intake through its existing exact
        # reader before using its retention metadata. Missing/corrupt metadata
        # must never hide an earlier parent deadline or invite a new draft.
        old_full=original['full_inputs']
        old_reader=ReviewPostgresNextIntakeReader(self.dispatcher,
            **{k:old_full[k] for k in ('catalog','manifest','expected_manifest_digest')},
            deployment_context='synthetic_test')
        old_input=old_reader._load(a,tx,context,episode,snapshot)
        if old_input is not None and old_input['full_inputs']!=old_full:
            raise ValueError('original retained intake differs from terminal admission')
        rows=_returned_rows(store.execute('''SELECT d.record_ref,r.first_collected_at,r.delete_after
            FROM care_sensitive.app_loop_next_admission d JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE d.next_ref=:ref FOR SHARE OF d,r''',{'ref':terminal_next_ref},transaction_id=tx,formatted=True))
        if len(rows)!=1 or set(rows[0])!={'record_ref','first_collected_at','delete_after'}:
            raise RuntimeError('exact original retention metadata required')
        row=rows[0]
        # Older saved full intake is not reused, but its earlier expiry still
        # constrains this extension if it was part of the original admission.
        intake=_returned_rows(store.execute('''SELECT r.record_ref,r.account_ref,r.consent_ref,r.first_collected_at,r.delete_after
            FROM care_sensitive.app_loop_next_intake d JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE d.next_ref=:ref FOR SHARE OF d,r''',{'ref':terminal_next_ref},transaction_id=tx,formatted=True))
        if len(intake)>1:raise RuntimeError('one original intake parent required')
        parents=[episode['decision'],snapshot,{'ref':row['record_ref'],
            'collected_at':_text(_db_time(row['first_collected_at'])),
            'delete_after':_text(_db_time(row['delete_after'])) if row['delete_after'] else None}]
        for p in intake:
            if (p['account_ref']!=a[0] or p['consent_ref']!=a[1]
                    or not a[3]<=_db_time(p['first_collected_at'])<=_db_time(row['first_collected_at'])):
                raise PermissionError('same-account original intake retention required')
            parents.append({'ref':p['record_ref'],'collected_at':_text(_db_time(p['first_collected_at'])),
                            'delete_after':_text(_db_time(p['delete_after'])) if p['delete_after'] else None})
        for p in parents:
            if p['delete_after'] and _time(p['delete_after'])<=a[4]:raise PermissionError('live retained parents required')
            a[5].add(p['ref'])
        c={'terminal_next_ref':terminal_next_ref,'fresh_ref':_hash([
            self.config['purpose'],self.config['version'],*a[:2],terminal_next_ref,context]),
           'parent_decision_ref':context['parent_decision_ref'],
           'previous_snapshot_ref':snapshot['ref'],'portfolio_revision':context['portfolio_revision']}
        return c,{'episode':episode,'snapshot':snapshot,'parents':parents,'original_record_ref':row['record_ref'],
                  'terminal_status':q[0]['status'],'terminal_at':q[0]['settled_at']}

    def _candidate(self, observation, target, ref, collected_at, expires_at=None):
        state=deepcopy(observation)
        validate_skin_state(state)
        # Browser ISO timestamps use milliseconds, Python commonly uses six
        # digits. Validate the UTC instant without rewriting the user's marker.
        if state['kind']!='checkin':raise ValueError('explicit new checkin required')
        if _time(state['observed_at'])<=_db_time(target['terminal_at']):
            raise ValueError('new observation must follow the terminal attempt')
        previous=target['snapshot'];lineage=load('miray_closed_loop')['reentry_snapshot_contract']
        payload={k:deepcopy(previous['payload'][k]) for k in lineage['preserved_fields']}
        payload.update(observation=state,source=load('miray_closed_loop_reentry')['snapshot_source'],
                       previous_snapshot_ref=previous['ref'])
        def parent(p,kind):
            if p!=previous['ref'] or kind!='snapshot':raise ValueError('exact previous snapshot required')
            return previous['payload']
        self.dispatcher.completion.store._validate('snapshot',payload,collected_at,parent,
                                                  lambda p:_time(previous['collected_at']))
        candidate={'ref':ref,'kind':'snapshot','collected_at':_text(collected_at),
                   'delete_after':_text(expires_at) if expires_at else None,'payload':payload}
        adapted=deepcopy(target['episode']);adapted['next_state']=candidate
        return candidate,next_input_precheck(adapted,candidate)

    def _aad(self, row, a):
        return _json([self.config['version'],row['record_ref'],*a[:2],row['fresh_ref'],
            row['terminal_next_ref'],row['original_record_ref'],row['parent_decision_ref'],
            row['previous_snapshot_ref'],row['terminal_status'],row['first_collected_at']])

    def _record_ref(self, a, c):
        return _hash([self.config['purpose'],self.config['version'],*a[:2],c['fresh_ref'],'retained-input'])

    def _load(self, a, tx, context, target):
        store=self.dispatcher.completion.store;cfg=self.config
        scan=_returned_rows(store.execute('''SELECT r.record_ref,d.fresh_ref
            FROM care_sensitive.app_history_record r LEFT JOIN care_sensitive.app_loop_terminal_fresh_input d USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent
              AND (d.record_ref IS NOT NULL OR r.encryption_key_ref=:key)
            ORDER BY r.record_ref LIMIT :limit''',{'account':a[0],'consent':a[1],
                'key':cfg['encryption_key_ref'],'limit':cfg['max_metadata_rows']+1},transaction_id=tx,formatted=True))
        if len(scan)>cfg['max_metadata_rows'] or any(r['fresh_ref'] is None for r in scan):
            raise PermissionError('bounded intact fresh input metadata required')
        store._require_review_authority()
        rows=_returned_rows(store.execute('''SELECT d.*,r.account_ref,r.consent_ref,r.category,r.encryption_key_ref,
            r.first_collected_at,r.delete_after,encode(r.payload_ciphertext,'hex') AS ciphertext
            FROM care_sensitive.app_loop_terminal_fresh_input d JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE d.terminal_next_ref=:ref FOR SHARE OF d,r''',{'ref':context['terminal_next_ref']},transaction_id=tx,formatted=True))
        if not rows:return None
        if len(rows)!=1:raise RuntimeError('one exact fresh input required')
        row=rows[0];row['first_collected_at']=_text(_db_time(row['first_collected_at']))
        expected={'record_ref':self._record_ref(a,context),
            **{k:context[k] for k in ('fresh_ref','terminal_next_ref','parent_decision_ref','previous_snapshot_ref')},
            'original_record_ref':target['original_record_ref'],'terminal_status':target['terminal_status'],
            'account_ref':a[0],'consent_ref':a[1],'category':cfg['category'],'encryption_key_ref':cfg['encryption_key_ref']}
        if (any(row[k]!=v for k,v in expected.items())
                or not max(a[3],_db_time(target['terminal_at']))<=_time(row['first_collected_at'])<=a[4]
                or (row['delete_after'] and _db_time(row['delete_after'])<=a[4])):
            raise PermissionError('live exact same-account same-consent fresh input required')
        for p in target['parents']:
            if (_time(p['collected_at'])>_time(row['first_collected_at'])
                    or (p['delete_after'] and (row['delete_after'] is None or _db_time(row['delete_after'])>_time(p['delete_after'])))):
                raise ValueError('fresh input cannot extend an earlier retained parent')
        a[5].add(row['record_ref']);ciphertext=bytes.fromhex(row['ciphertext'])
        if not 0<len(ciphertext)<=cfg['max_ciphertext_bytes']:raise ValueError('bounded fresh ciphertext required')
        plain=store._decrypt_for_review(ciphertext,self._aad(row,a))
        if not isinstance(plain,bytes) or len(plain)>cfg['max_plaintext_bytes']:raise ValueError('bounded fresh plaintext required')
        data=_exact(json.loads(plain),{'version','context','snapshot','answers','full_inputs'})
        candidate,plan=self._candidate(data['snapshot']['payload']['observation'],target,row['record_ref'],
                                      _time(row['first_collected_at']),_db_time(row['delete_after']) if row['delete_after'] else None)
        full=_exact(data['full_inputs'],{'request','catalog','manifest','expected_manifest_digest'})
        if (data['version']!=cfg['version'] or data['context']!=context or data['snapshot']!=candidate
                or plan['status']!='full_intake_required' or self._request(data['answers'],candidate)!=full['request']
                or {k:full[k] for k in self.review}!=self.review):
            raise ValueError('fresh explicit state/intake/engine provenance differs')
        self._gate();return data

    def _view(self, context, data=None, plan=None):
        return {'version':self.config['version'],'context':context,'stored':data is not None,
                'observation':deepcopy(data['snapshot']['payload']['observation']) if data else None,
                'answers':deepcopy(data['answers']) if data else None,'plan':plan,
                'dispatch_ready':False,'evaluation_scope':self.config['evaluation_scope']}

    def inspect(self, *, participant, sensitive_consent, terminal_next_ref):
        """Current original or its exactly qualified promoted child, read-only."""
        self._gate();auth={'participant':participant,'sensitive_consent':sensitive_consent}
        gateway=self._gateway(auth)
        def work(a,tx):
            c,t=self._target(gateway,a,tx,terminal_next_ref);data=self._load(a,tx,c,t)
            if self._target(gateway,a,tx,terminal_next_ref)!=(c,t):raise PermissionError('fresh target changed before delivery')
            self._gate();return self._view(c,data)
        try:return gateway.selector._authorized(work)
        except PermissionError:
            # Lost trusted review authority must not enter child recovery.
            self.dispatcher.completion.store._require_review_authority()
            # Completing the separate promoted operation moves the current
            # selector to its child. The old next admission cannot be retargeted.
            # Reuse its independent immutable qualification, never an empty
            # draft fallback, and allow only that exact current child.
            from .miray_closed_loop_terminal_promotion_review import ReviewTerminalFreshPromotion
            def eligible(a,tx):
                plan=gateway.selector._inspect(a,tx)
                if plan['kind']!='episode':raise PermissionError('current promoted child required')
                episode=self.dispatcher.completion.store._episode(a,tx,plan['decision_ref'])
                if episode['state']['payload']['source']!=load('miray_closed_loop_terminal_promotion_review')['snapshot_source']:
                    raise PermissionError('only a promoted child may recover the original terminal input')
                self._gate()
            gateway.selector._authorized(eligible)
            promotion=ReviewTerminalFreshPromotion(self)
            plan,c,_,data,_,_=promotion._selected(auth,terminal_next_ref,require_promotion=True)
            if plan['decision_ref']==c['parent_decision_ref']:
                raise PermissionError('only the qualified current promoted child may recover input')
            value=self._view(data['context'],data)
            final,fc,_,fd,a,_=promotion._selected(auth,terminal_next_ref,require_promotion=True)
            if final!=plan or fc!=c or self._view(fd['context'],fd)!=value:
                raise PermissionError('promoted original input changed before delivery')
            self.dispatcher.completion._release(**auth,value=value,authority=a)
            self._gate();return value

    def precheck(self, *, participant, sensitive_consent, terminal_next_ref, observation):
        """Read-only new-state gate before any further complete intake is asked."""
        self._gate();observation=json.loads(_json(observation))
        gateway=self._gateway({'participant':participant,'sensitive_consent':sensitive_consent})
        def work(a,tx):
            c,t=self._target(gateway,a,tx,terminal_next_ref)
            self._load(a,tx,c,t)  # corruption must never become a fresh empty draft
            _,plan=self._candidate(observation,t,self._record_ref(a,c),a[4])
            if self._target(gateway,a,tx,terminal_next_ref)!=(c,t):raise PermissionError('fresh precheck target changed')
            self._gate();return self._view(c,plan=plan)
        return gateway.selector._authorized(work)

    def save(self, *, participant, sensitive_consent, terminal_next_ref, observation, answers):
        """Atomic immutable input only. Exact replay preserves observed/collected time."""
        self._gate();observation=json.loads(_json(observation));answers,complete=self._answers(answers)
        gateway=self._gateway({'participant':participant,'sensitive_consent':sensitive_consent})
        def work(a,tx):
            c,t=self._target(gateway,a,tx,terminal_next_ref);prior=self._load(a,tx,c,t)
            if prior:
                if prior['snapshot']['payload']['observation']!=observation or prior['answers']!=answers:
                    raise ValueError('original fresh input cannot be replaced')
                return {'saved':True,'replayed':True,'fresh_ref':c['fresh_ref'],'dispatch_ready':False}
            record_ref=self._record_ref(a,c);candidate,plan=self._candidate(observation,t,record_ref,a[4])
            if plan['status']!='full_intake_required' or not complete:
                return {'saved':False,'replayed':False,'fresh_ref':c['fresh_ref'],'dispatch_ready':False,'plan':plan}
            expiry=min((_time(p['delete_after']) for p in t['parents'] if p['delete_after']),default=None)
            expiry=plan_sensitive_expiry(category=self.config['category'],first_collected_at=a[4],
                consent_policy=a[2],consent_granted_at=a[3],existing_expires_at=expiry)
            candidate,_=self._candidate(observation,t,record_ref,a[4],expiry)
            data={'version':self.config['version'],'context':c,'snapshot':candidate,'answers':answers,
                  'full_inputs':{'request':self._request(answers,candidate),**self.review}}
            plain=_json(data)
            if len(plain)>self.config['max_plaintext_bytes']:raise ValueError('bounded complete fresh input required')
            row={'record_ref':record_ref,**{k:c[k] for k in ('fresh_ref','terminal_next_ref','parent_decision_ref','previous_snapshot_ref')},
                 'original_record_ref':t['original_record_ref'],'terminal_status':t['terminal_status'],'first_collected_at':_text(a[4])}
            encrypted=self.dispatcher.completion.store._encrypt_for_review(plain,self._aad(row,a))
            if not isinstance(encrypted,bytes) or not 0<len(encrypted)<=self.config['max_ciphertext_bytes']:
                raise ValueError('bounded fresh AEAD required')
            def insert(sql,p):
                self.dispatcher.completion.store._require_review_authority()
                ack=self.dispatcher.completion.store.execute(sql,p,transaction_id=tx).get('numberOfRecordsUpdated')
                if type(ack) is not int or ack!=1:raise RuntimeError('fresh insert acknowledgement missing')
            insert('''INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,category,
                payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
                VALUES(:ref,:account,:consent,:category,decode(:ciphertext,'hex'),:key,:now,:expiry,:state)''',
                {'ref':record_ref,'account':a[0],'consent':a[1],'category':self.config['category'],
                 'ciphertext':encrypted.hex(),'key':self.config['encryption_key_ref'],'now':row['first_collected_at'],
                 'expiry':_text(expiry) if expiry else None,'state':'PENDING_DELETE' if expiry else 'ACTIVE'})
            insert('''INSERT INTO care_sensitive.app_loop_terminal_fresh_input(record_ref,fresh_ref,terminal_next_ref,
                original_record_ref,parent_decision_ref,previous_snapshot_ref,terminal_status)
                VALUES(:record_ref,:fresh_ref,:terminal_next_ref,:original_record_ref,:parent_decision_ref,:previous_snapshot_ref,:terminal_status)''',
                {k:v for k,v in row.items() if k!='first_collected_at'})
            if self._load(a,tx,c,t)!=data:raise RuntimeError('fresh input readback differs')
            if self._target(gateway,a,tx,terminal_next_ref)!=(c,t):raise PermissionError('fresh target changed before commit')
            self._gate();return {'saved':True,'replayed':False,'fresh_ref':c['fresh_ref'],'dispatch_ready':False}
        value=gateway.selector._authorized(work)
        # A committed write is not sufficient to release an acknowledgement
        # after withdrawal, session loss, parent expiry or review activation.
        final=self.inspect(participant=participant,sensitive_consent=sensitive_consent,terminal_next_ref=terminal_next_ref)
        if final['context']['fresh_ref']!=value['fresh_ref'] or (value['saved'] and not final['stored']):
            raise PermissionError('fresh acknowledgement target changed')
        return value

    def read_dispatch_candidate(self, *, participant, sensitive_consent, terminal_next_ref):
        """Trusted local inspection seam; never a dispatcher/HTTP result provider.

        Tests may run the existing whole engine against these retained bytes.
        Actual snapshot promotion/decision-chain settlement still need review.
        """
        self._gate();gateway=self._gateway({'participant':participant,'sensitive_consent':sensitive_consent})
        def work(a,tx):
            c,t=self._target(gateway,a,tx,terminal_next_ref);data=self._load(a,tx,c,t)
            if data is None:raise PermissionError('retained complete fresh input required')
            if self._target(gateway,a,tx,terminal_next_ref)!=(c,t):raise PermissionError('fresh candidate target changed')
            self._gate();return deepcopy({'snapshot':data['snapshot'],'full_inputs':data['full_inputs'],
                'previous_decision_ref':c['parent_decision_ref'],'original_next_ref':c['terminal_next_ref'],
                'dispatch_ready':False})
        return gateway.selector._authorized(work)

    def __call__(self, **kwargs):
        raise PermissionError('terminal fresh input is not an admitted worker provider')
