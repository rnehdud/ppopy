"""Durable original entry + snapshot, synthetic isolated PostgreSQL only.

No authenticated HTTP factory or runtime importer. Explicit resume reads the
original ciphertext; it cannot accept today's answers, take over reserved work,
refund quota or poll. The metadata schema grants no operational role access.
"""
from copy import deepcopy
import json

from .app_history import _ref, _text
from .app_sensitive_retention import plan_sensitive_expiry
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_entry_gateway_review import ReviewPreparedLoopEntryGateway
from .miray_closed_loop_instances_review import new_registration_instance
from .miray_closed_loop_portfolio_review import _read_locked_portfolio
from .miray_closed_loop_postgres import _db_time
from .miray_skin_state import validate_skin_state
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


class ReviewDurableLoopEntryGateway(ReviewPreparedLoopEntryGateway):
    def __init__(self, dispatcher, **kwargs):
        self.admission_config = deepcopy(load('miray_closed_loop_admission'))
        super().__init__(dispatcher, **kwargs)

    def _review_only(self):
        super()._review_only()
        config = load('miray_closed_loop_admission')
        if (config != self.admission_config or config['enabled'] is not False
                or config['deployment_context'] != 'synthetic_test'
                or any(config[k] is not False for k in ('automatic_retry', 'automatic_poll', 'persistent_queue_enabled'))):
            raise PermissionError('durable admission activation is not approved')

    def _aad(self, row, a):
        return _json([self.admission_config['version'], row['record_ref'], *a[:2],
                      row['entry_ref'], row['operation_ref'], row['snapshot_ref'],
                      row['previous_snapshot_ref'], _text(_db_time(row['first_collected_at']))])

    def _load(self, a, tx, *, entry_ref=None, operation_ref=None):
        """Exact global identity first; missing/stale/malformed never recreates it."""
        self._review_only()
        store = self.dispatcher.completion.store
        if (entry_ref is None) == (operation_ref is None):
            raise ValueError('one exact admission identity required')
        value = entry_ref or operation_ref
        _ref(value, 'admission identity')
        field = 'entry_ref' if entry_ref is not None else 'operation_ref'
        store._require_review_authority()
        rows = _returned_rows(store.execute('''SELECT d.record_ref,d.entry_ref,d.operation_ref,
                d.snapshot_ref,d.previous_snapshot_ref,r.account_ref,r.consent_ref,r.category,
                r.first_collected_at,r.delete_after,r.encryption_key_ref,
                encode(r.payload_ciphertext,'hex') AS ciphertext
            FROM care_sensitive.app_loop_entry_admission d
            JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE d.''' + field + '''=:identity FOR SHARE OF d,r''',
            {'identity': value}, transaction_id=tx, formatted=True))
        if not rows:
            # Metadata loss cannot be interpreted as a fresh initial intake.
            if operation_ref is not None:
                record_ref = self._hash([self.admission_config['purpose'], self.admission_config['version'], *a[:2], operation_ref])
                prior = _returned_rows(store.execute('SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:ref',
                    {'ref': record_ref}, transaction_id=tx, formatted=True))
                if prior:
                    raise PermissionError('admission metadata missing; recovery withheld')
            return None
        if len(rows) != 1:
            raise RuntimeError('one exact admission required')
        row = rows[0]
        cfg = self.admission_config
        if (row['account_ref'] != a[0] or row['consent_ref'] != a[1]
                or row['category'] != cfg['category'] or row['encryption_key_ref'] != cfg['encryption_key_ref']
                or not a[3] <= _db_time(row['first_collected_at']) <= a[4]
                or (row['delete_after'] and _db_time(row['delete_after']) <= a[4])):
            raise PermissionError('live same-account same-consent admission required')
        a[5].add(row['record_ref'])
        ciphertext = bytes.fromhex(row['ciphertext'])
        if not 0 < len(ciphertext) <= cfg['max_ciphertext_bytes']:
            raise ValueError('bounded admission ciphertext required')
        plaintext = store._decrypt_for_review(ciphertext, self._aad(row, a))
        if not isinstance(plaintext, bytes) or len(plaintext) > cfg['max_plaintext_bytes']:
            raise ValueError('bounded admission plaintext required')
        data = _exact(json.loads(plaintext), {'version','context','operation_ref','snapshot_ref',
                                            'full_inputs','manifest_digest','submission'})
        context = _exact(data['context'], {'entry_ref','mode','previous_snapshot_ref','portfolio_revision'})
        mode, parent, revision = context['mode'], context['previous_snapshot_ref'], context['portfolio_revision']
        if (data['version'] != cfg['version'] or mode not in ('initial','fresh')
                or type(revision) is not int or not 0 <= revision <= 9007199254740991
                or (mode == 'initial' and parent is not None) or (mode == 'fresh' and parent is None)):
            raise ValueError('exact reviewed admission context required')
        if parent is not None:
            _ref(parent, 'admission parent')
        operation = self._hash([self.config['purpose'], self.config['version'], *a[:2], mode, parent])
        entry = self._hash([self.ui['version'], *a[:2], operation, mode, parent, revision])
        record = self._hash([cfg['purpose'], cfg['version'], *a[:2], operation])
        snapshot = (self._hash([load('miray_closed_loop_instances')['version'], 'first-registration', *a[:2]])
                    if mode == 'initial' else self._hash([load('miray_closed_loop_reentry')['purpose'],
                        load('miray_closed_loop_reentry')['version'], *a[:2], operation]))
        if (row['record_ref'] != record or row['operation_ref'] != operation or data['operation_ref'] != operation
                or row['entry_ref'] != entry or context['entry_ref'] != entry
                or row['snapshot_ref'] != snapshot or data['snapshot_ref'] != snapshot
                or row['previous_snapshot_ref'] != parent):
            raise ValueError('encrypted admission metadata binding differs')
        submission = _exact(data['submission'], {'version','entry_ref','previous_snapshot_ref','expected_portfolio_revision','observation'})
        if (submission['version'] != self.ui['version'] or submission['entry_ref'] != entry
                or submission['previous_snapshot_ref'] != parent
                or type(submission['expected_portfolio_revision']) is not int
                or submission['expected_portfolio_revision'] != revision
                or len(_json(submission)) > self.ui['max_request_bytes']):
            raise ValueError('original submitted context differs')
        observation = submission['observation']
        validate_skin_state(observation)
        if (observation['kind'] != ('baseline' if mode == 'initial' else 'checkin')
                or any(observation[k] == 'not_asked' for k in ('concern_presence','discomfort_presence'))
                or not a[3] <= _time(observation['observed_at']) <= _db_time(row['first_collected_at'])):
            raise ValueError('original explicit observation required')
        if type(data['full_inputs']) is not list or len(data['full_inputs']) != 3:
            raise ValueError('complete original full intake required')
        request, catalog, manifest = data['full_inputs']
        _validate_care_request(request)
        if request['deployment_context'] != 'synthetic_test':
            raise PermissionError('synthetic original intake required')
        verify_review(manifest, catalog, expected_digest=data['manifest_digest'])
        saved = store._read(snapshot, 'snapshot', a, tx, {})
        if (saved['payload']['observation'] != observation or saved['payload']['portfolio_revision'] != revision
                or saved['payload'].get('previous_snapshot_ref') != parent
                or request['confirmed_current_product_ids'] != [p['id'] for p in saved['payload']['portfolio']['products']]
                or _time(saved['collected_at']) < _db_time(row['first_collected_at'])
                or (row['delete_after'] and (saved['delete_after'] is None or _time(saved['delete_after']) > _db_time(row['delete_after'])))):
            raise ValueError('original admission snapshot differs')
        if parent:
            old = store._read(parent, 'snapshot', a, tx, {})
            if old['delete_after'] and (row['delete_after'] is None or _db_time(row['delete_after']) > _time(old['delete_after'])):
                raise ValueError('admission cannot extend parent expiry')
        return data

    def _selected(self, a, tx):
        data = self._load(a, tx, operation_ref=self.selection.operation.operation_ref)
        if data and (data['context'] != self._context() or _json(data['full_inputs']) != self.selection.inputs
                     or data['manifest_digest'] != self.selection.manifest_digest):
            raise ValueError('entry cannot replace original prepared intake')
        return data

    def _input_expiry(self, a, tx):
        """A separately reviewed stored-intake gateway may bind an earlier limit.

        Prepared synthetic inputs have no separate retained source by default.
        This hook cannot grant authority or create an input record.
        """
        return None

    @classmethod
    def restore(cls, dispatcher, *, participant, sensitive_consent, entry_ref, deployment_context):
        """Rebuild only a retained server selection, never issue from client claims."""
        # Reuse constructor dependency validation before any plaintext read.
        from .miray_closed_loop_dispatch_review import ReviewSingleDispatchLoopRoutine
        if type(dispatcher) is not ReviewSingleDispatchLoopRoutine or deployment_context != 'synthetic_test':
            raise PermissionError('exact synthetic reviewed dispatcher required')
        probe = cls.__new__(cls)
        probe.dispatcher = dispatcher
        probe.config = deepcopy(load('miray_closed_loop_entry_gateway'))
        probe.ui = deepcopy(load('miray_closed_loop_entry_ui'))
        probe.admission_config = deepcopy(load('miray_closed_loop_admission'))
        probe.auth = {'participant':participant, 'sensitive_consent':sensitive_consent}
        data = dispatcher._authorized(probe.auth, lambda a, tx:probe._load(a, tx, entry_ref=entry_ref))
        if data is None:
            raise PermissionError('retained original admission required')
        request, catalog, manifest = data['full_inputs']
        service = cls(dispatcher, **probe.auth, mode=data['context']['mode'],
            previous_snapshot_ref=data['context']['previous_snapshot_ref'],
            expected_portfolio_revision=data['context']['portfolio_revision'],
            request=request, catalog=catalog, manifest=manifest,
            expected_manifest_digest=data['manifest_digest'], deployment_context=deployment_context)
        if service._context() != data['context'] or service._guard(service._selected) != data:
            raise PermissionError('restore authority changed from original admission')
        return service

    def _prepare(self, value):
        store = self.dispatcher.completion.store
        context = self._context()
        data = {'version':self.admission_config['version'], 'context':context,
                'operation_ref':self.selection.operation.operation_ref, 'snapshot_ref':self._snapshot_ref(),
                'full_inputs':json.loads(self.selection.inputs), 'manifest_digest':self.selection.manifest_digest,
                'submission':value}
        plaintext = _json(data)
        if len(plaintext) > self.admission_config['max_plaintext_bytes']:
            raise ValueError('bounded full admission required')
        def work(a, tx):
            prior = self._selected(a, tx)
            if prior:
                if prior != data:
                    raise ValueError('original submitted answers cannot be replaced')
                return prior
            reason = self._admission_work(a, tx)
            if reason:
                raise PermissionError('entry admission blocked: '+reason)
            # The existing history-consent lock serializes both intake and state.
            cfg = self.admission_config
            parent = context['previous_snapshot_ref']
            old = store._read(parent, 'snapshot', a, tx, {}) if parent else None
            limits = [v for v in (self._input_expiry(a, tx),
                _time(old['delete_after']) if old and old['delete_after'] else None) if v is not None]
            expiry = plan_sensitive_expiry(category=cfg['category'], first_collected_at=a[4],
                consent_policy=a[2], consent_granted_at=a[3],
                existing_expires_at=min(limits, default=None))
            if expiry is not None and expiry <= a[4]:
                raise PermissionError('expired original entry cannot be recollected')
            row = {'record_ref':self._hash([cfg['purpose'], cfg['version'], *a[:2], data['operation_ref']]),
                   'entry_ref':context['entry_ref'], 'operation_ref':data['operation_ref'],
                   'snapshot_ref':data['snapshot_ref'], 'previous_snapshot_ref':parent,
                   'first_collected_at':_text(a[4])}
            ciphertext = store._encrypt_for_review(plaintext, self._aad(row, a))
            if not isinstance(ciphertext, bytes) or not 0 < len(ciphertext) <= cfg['max_ciphertext_bytes']:
                raise ValueError('bounded encrypted original admission required')
            def insert(sql, params):
                store._require_review_authority()
                ack = store.execute(sql, params, transaction_id=tx).get('numberOfRecordsUpdated')
                if type(ack) is not int or ack != 1:
                    raise RuntimeError('admission insert acknowledgement missing')
            insert('''INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,
                category,payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
                VALUES(:ref,:account,:consent,:category,decode(:ciphertext,'hex'),:key,:now,:expiry,:state)''',
                {'ref':row['record_ref'], 'account':a[0], 'consent':a[1], 'category':cfg['category'],
                 'ciphertext':ciphertext.hex(), 'key':cfg['encryption_key_ref'], 'now':row['first_collected_at'],
                 'expiry':_text(expiry) if expiry else None, 'state':'PENDING_DELETE' if expiry else 'ACTIVE'})
            a[5].add(row['record_ref'])
            if old:
                rcfg = load('miray_closed_loop_reentry')
                payload = {k:deepcopy(old['payload'][k]) for k in rcfg['snapshot_parent_contract']['preserved_fields']}
                payload.update(observation=value['observation'],source=rcfg['snapshot_source'],previous_snapshot_ref=parent)
            else:
                from .app_routine_portfolio import CONTRACT_VERSION
                current = _read_locked_portfolio(store, a, tx, {'portfolio_revision':0,
                    'portfolio':{'version':CONTRACT_VERSION,'products':[],'periods':{'am':[],'pm':[]}}})
                icfg = load('miray_closed_loop_instances')
                payload = {**current,'observation':value['observation'],'source':icfg['snapshot_source'],
                           'usage_instances':{p['id']:new_registration_instance(icfg) for p in current['portfolio']['products']}}
            store._append(a, tx, row['snapshot_ref'], 'snapshot', payload, existing_expires_at=expiry)
            insert('''INSERT INTO care_sensitive.app_loop_entry_admission
                (record_ref,entry_ref,operation_ref,snapshot_ref,previous_snapshot_ref)
                VALUES(:record_ref,:entry_ref,:operation_ref,:snapshot_ref,:previous_snapshot_ref)''',
                {k:row[k] for k in ('record_ref','entry_ref','operation_ref','snapshot_ref','previous_snapshot_ref')})
            saved = self._selected(a, tx)
            if saved != data:
                raise RuntimeError('exact admission readback differs')
            return saved
        return self._guard(work)

    def _deliver_original(self, value):
        def work(a, tx):
            if self._selected(a, tx) is None:
                raise PermissionError('original admission no longer retained')
            return a
        authority = self._guard(work)
        self.dispatcher.completion._release(**self.auth, value=value, authority=authority)
        self._review_only()
        return value

    def read(self):
        data = self._guard(self._selected)
        if data is None and self.dispatcher._status(self.auth, self.selection.operation, self.selection.binding) is not None:
            # A completed legacy/missing admission must not become permission to
            # deliver a durable-entry result. No result decrypt/recompute here.
            value = self._view('blocked', reason='saved_input_requires_recovery')
            authority = self._guard(lambda a, tx:a)
            self.dispatcher.completion._release(**self.auth, value=value, authority=authority)
            self._review_only()
            return value
        value = super().read()
        return self._deliver_original(value) if data else value

    def resume(self, entry_ref):
        """Explicit server-port action, using no new answers or client operation."""
        _ref(entry_ref, 'entry correlation')
        if entry_ref != self._context()['entry_ref']:
            raise PermissionError('resume differs from original server entry')
        data = self._guard(self._selected)
        if data is None:
            raise PermissionError('retained original admission required')
        response = self.dispatcher._recover(self.auth, self.selection.operation, self.selection.binding)
        if response['status'] == 'not_started':
            request, catalog, manifest = data['full_inputs']
            response = self.dispatcher.run(**self.auth, operation=self.selection.operation,
                snapshot_ref=data['snapshot_ref'], request=request, catalog=catalog, manifest=manifest,
                expected_manifest_digest=data['manifest_digest'])
        return self._deliver_original(self._project(response))

    def submit(self, value):
        value = self._validate_submission(value)
        self._prepare(value)
        return self.resume(value['entry_ref'])
